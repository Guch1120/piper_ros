"""ROS 非依存: 終点の目印 (ガラス扉など) が見えたら止まる。

odom の距離は滑りで 2〜3 割縮む。距離で止まると終点の手前で止まるので、終点では「見えたもの」で止まる。
ガラスは LiDAR にも深度にも映りにくいので、SAM3 の検出の見かけの大きさ (画像に占める面積の割合) と、
続けて見えた回数で決める。大きさは地図ごと・扉ごとに違うので、パラメータにして、走行のログに実測を残す。
"""
import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from vlm_topo_nav import labeling


@dataclass
class GoalState:
    frac: float = 0.0          # 直近のフレームの、目印の面積の割合 (見えなければ 0)
    hits: int = 0              # 続けて閾値以上で見えたフレーム数
    near: bool = False         # 閾値の半分を超えた (減速する)
    reached: bool = False      # 止まってよい


class GoalSeek:
    def __init__(self, name: str, area_frac: float = 0.14, hits: int = 3, min_progress: float = 0.6,
                 min_score: float = 0.3, near_ratio: float = 0.5, miss_tolerance: int = 2):
        self.name = labeling.normalize_name(name)
        self.area_frac, self.need_hits, self.min_progress = area_frac, hits, min_progress
        self.min_score, self.near_ratio, self.miss_tolerance = min_score, near_ratio, miss_tolerance
        self.state = GoalState()
        self._miss = 0

    def reset(self) -> None:
        self.state, self._miss = GoalState(), 0

    def observe(self, objs: List[dict], img_area: float, progress: float) -> GoalState:
        """1 フレーム分。progress は経路の odom 上の進み具合 (0〜1)。早すぎる進み具合の検出は数えない。"""
        s = self.state
        if s.reached:
            return s
        best = 0.0
        for o in objs:
            if labeling.normalize_name(o.get('prompt', '')) != self.name:
                continue
            if float(o.get('score', 0.0)) < self.min_score:
                continue
            best = max(best, float(o.get('area', 0) or 0) / max(img_area, 1.0))
        if progress < self.min_progress:
            s.frac, s.hits, s.near = best, 0, False       # 早い段階の似た物は数えない
            return s
        s.frac = best
        if best >= self.area_frac:
            s.hits += 1
            self._miss = 0
        else:
            self._miss += 1
            if self._miss > self.miss_tolerance:    # 取りこぼしは数フレームまで許す
                s.hits = 0
        s.near = best >= self.area_frac * self.near_ratio or s.hits > 0
        s.reached = s.hits >= self.need_hits
        return s


def extended_target(prevs: List[Tuple[float, float]], node: Tuple[float, float], yaw: float,
                    extra: float, min_seg: float = 0.3) -> Tuple[float, float]:
    """最後のノードを通り過ぎても、同じ向きに extra [m] 先まで目標を延ばす (見えるまで進み続ける)。

    向きは、ノードから min_seg 以上離れた直前のノード (prevs の新しい順) への向き。同じ位置のノードしか無ければ、
    ノードの向き (yaw) を使う。
    """
    for pv in prevs:
        dx, dy = node[0] - pv[0], node[1] - pv[1]
        n = math.hypot(dx, dy)
        if n >= min_seg:
            return node[0] + dx / n * extra, node[1] + dy / n * extra
    return node[0] + math.cos(yaw) * extra, node[1] + math.sin(yaw) * extra
