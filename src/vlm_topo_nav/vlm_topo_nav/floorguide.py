"""ROS 非依存: SAM3 の床 (floor) の領域から、進める方向と幅を出す。

遅れのある (0.5 秒) 画像から出すので、直接の速度指令には使わず、針路を少し補正する手がかりにする。
カメラの光学軸まわりの角度 (左 +) で返す。ロボットの前との関係 (アームの姿勢) は呼ぶ側で足す。

考え方: 画像の下端から上へ、列ごとに「床が続く高さ」を測る。遠くまで床が続く列が多い方向へ進める。
  reach_frac  下端から画像の高さのこの割合まで床が続く列を「先まで進める列」とする
  最大の連続した「進める列」の塊の中心を、進める方向とする (中央に近い塊を優先)
"""
import math
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass
class FloorGuide:
    ok: bool                      # 床が十分見えて、進める塊があるか
    bearing: float = 0.0          # 進める方向 [rad]、左 +。ok でなければ 0
    width_frac: float = 0.0       # 進める塊の幅 / 画像の幅
    floor_frac: float = 0.0       # 画像に占める床の割合
    ahead_frac: float = 0.0       # 正面 (中央 1/3) の列のうち、先まで床が続く割合 (小さい = 行き止まり・段差)
    reach: Optional[np.ndarray] = None   # 列ごとに「先まで床が続く」か (window_offset で使う)
    fx: float = 1.0
    cx: float = 0.0


def floor_guide(floor: np.ndarray, fx: float, cx: Optional[float] = None, reach_frac: float = 0.35,
                min_floor_frac: float = 0.05, min_width_frac: float = 0.12,
                gap_cols: int = 3, skip_bottom_frac: float = 0.0) -> FloorGuide:
    """floor: 真偽 (H, W) の床の領域 (画像の上が上)。fx: 横の焦点距離 [px]。"""
    f = np.asarray(floor, dtype=bool)
    if f.ndim != 2 or f.size == 0:
        return FloorGuide(False)
    h, w = f.shape
    cx = (w - 1) / 2.0 if cx is None else cx
    frac = float(f.mean())
    # 画像の下端は、ロボット自身 (ハンドの部品など) が写って床にならないことがある。下の skip_bottom_frac は数えない
    top = int(h * (1.0 - skip_bottom_frac))
    f = f[:max(top, 1)]
    h = f.shape[0]
    # 列ごとに、下端から続く床の高さ (行数)
    run = np.zeros(w, dtype=int)
    alive = np.ones(w, dtype=bool)
    for r in range(h - 1, -1, -1):
        alive &= f[r]
        if not alive.any():
            break
        run += alive
    reach = run >= int(reach_frac * h)
    mid = reach[w // 3: w - w // 3]
    ahead = float(mid.mean()) if mid.size else 0.0
    if frac < min_floor_frac or not reach.any():
        return FloorGuide(False, 0.0, 0.0, frac, ahead, reach, fx, cx)
    # 連続した塊 (gap_cols 以下の穴はつなぐ)
    blobs, start, miss = [], None, 0
    for i in range(w):
        if reach[i]:
            if start is None:
                start = i
            last, miss = i, 0
        elif start is not None:
            miss += 1
            if miss > gap_cols:
                blobs.append((start, last))
                start, miss = None, 0
    if start is not None:
        blobs.append((start, last))
    best = None
    for a, b in blobs:
        width = (b - a + 1) / w
        if width < min_width_frac:
            continue
        centre = (a + b) / 2.0
        score = width - 0.5 * abs(centre - cx) / w        # 広くて、中央に近いほどよい
        if best is None or score > best[0]:
            best = (score, centre, width)
    if best is None:
        return FloorGuide(False, 0.0, 0.0, frac, ahead, reach, fx, cx)
    _, centre, width = best
    return FloorGuide(True, math.atan2(cx - centre, fx), width, frac, ahead, reach, fx, cx)


def steer_correction(guide: FloorGuide, gain: float = 0.3, max_w: float = 0.15,
                     deadband: float = 0.05, camera_yaw: float = 0.0) -> float:
    """床の進める方向から、角速度の補正 [rad/s] (左 +)。小さな上限つき。

    camera_yaw: カメラの光学軸がロボットの前から回っている角度 [rad] (左 +)。
    床が見えなかったり進める塊が無いときは 0 (補正しない)。
    """
    if not guide.ok:
        return 0.0
    b = guide.bearing + camera_yaw
    if abs(b) < deadband:
        return 0.0
    return max(-max_w, min(max_w, gain * b))


def window_offset(g: FloorGuide, desired: float, window: float = math.radians(30),
                  margin: float = math.radians(4)) -> Optional[float]:
    """走行予定の向き (カメラの光学軸まわり、左 +) に床が続いていなければ、近い床の方向へ曲げる量 [rad]。

    予定の向きとその左右 margin に先まで床が続いていれば 0 (補正しない。広い広場や分岐では、床の「一番広い方向」ではなく
    予定の向きを優先する)。続いていなければ、予定から ±window 以内で一番近い「先まで続く列」の方向 + margin 分の余裕。
    window 以内に無ければ None (床の情報では決められない。呼ぶ側は補正しない)。
    """
    if g.reach is None or not g.reach.any():
        return None
    cols = np.arange(len(g.reach))
    bear = np.arctan2(g.cx - cols, g.fx)           # 列ごとの方向 (左 +)
    if desired < bear.min() + margin or desired > bear.max() - margin:
        return None                                 # 予定の向きがカメラの画角の外: 床の情報では決められない
    near = np.abs(bear - desired) <= margin
    if near.any() and g.reach[near].all():
        return 0.0
    ok = g.reach & (np.abs(bear - desired) <= window)
    if not ok.any():
        return None
    k = int(np.argmin(np.where(ok, np.abs(bear - desired), np.inf)))
    off = float(bear[k] - desired)
    return off + math.copysign(margin, off) if off != 0.0 else 0.0


def optical_axis_yaw(qx: float, qy: float, qz: float, qw: float, min_horizontal: float = 0.3) -> Optional[float]:
    """カメラの姿勢 (親フレーム基準のクォータニオン) から、光学軸 (カメラの z) の水平面での向き [rad] (左 +)。

    光学軸がほぼ真上・真下を向いていて、水平の成分が min_horizontal 未満なら None (向きが定まらない)。
    """
    ax = 2.0 * (qx * qz + qw * qy)
    ay = 2.0 * (qy * qz - qw * qx)
    if math.hypot(ax, ay) < min_horizontal:
        return None
    return math.atan2(ay, ax)
