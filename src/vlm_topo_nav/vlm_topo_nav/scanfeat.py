"""ROS 非依存: LiDAR (URG の LaserScan) から、地点の「形」の特徴を取り出す。

自己位置推定で、見た目 (VLM / SAM3) とは別の手がかりに使うためのもの。
  free      方向ごとの空き [m]
            前・左・右・後: ロボット幅 (strip_width) の帯の中で一番近い点までの距離
            左前・右前: 扇形の中の距離の低い方の分位点
  openings  開口部 (廊下の分かれ道・ドアの開いた所など): 遠くまで抜けている角度の範囲
  ranges    間引いた生の距離 (後で照合方法を変えられるように残す)
角度はロボット基準 (前 0°、左が +)。LiDAR の取り付けの向きは yaw_offset で直す。
"""
import math
from typing import Dict, List, Optional, Sequence

# 帯 (その方向へまっすぐ進んだら何 m でぶつかるか): 方向 [deg] (ロボット基準、左が +)
STRIPS = {'front': 0.0, 'left': 90.0, 'right': -90.0, 'back': 180.0}
# 扇形 [deg]
SECTORS = {
    'front_left': (15.0, 60.0),
    'front_right': (-60.0, -15.0),
}


def _norm_deg(a: float) -> float:
    """[-180, 180) に正規化。"""
    return (a + 180.0) % 360.0 - 180.0


def _in_sector(a: float, lo: float, hi: float) -> bool:
    a, lo, hi = _norm_deg(a), _norm_deg(lo), _norm_deg(hi)
    if lo <= hi:
        return lo <= a <= hi
    return a >= lo or a <= hi          # 180° をまたぐ扇形 (back)


def clean_ranges(ranges: Sequence[float], range_min: float, range_max: float,
                 min_valid_range: float = 0.0) -> List[Optional[float]]:
    """無効値の扱いを揃える。

    戻り値の各要素: 有効な距離 / range_max (反射が返らない = 遠くまで空いている: inf や range_max 超)
    / None (NaN や range_min / min_valid_range 未満: 分からない・機体の自己遮蔽)。
    """
    lo = max(float(range_min), float(min_valid_range))
    out: List[Optional[float]] = []
    for r in ranges:
        if r is None or (isinstance(r, float) and math.isnan(r)):
            out.append(None)
        elif math.isinf(r) or r >= range_max:
            out.append(float(range_max))
        elif r < lo:
            out.append(None)
        else:
            out.append(float(r))
    return out


def _percentile(values: List[float], q: float) -> float:
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def scan_summary(ranges: Sequence[float], angle_min: float, angle_increment: float,
                 range_min: float, range_max: float, yaw_offset: float = 0.0,
                 step_deg: float = 2.0, open_depth: float = 2.0,
                 open_min_width: float = 0.6, free_quantile: float = 0.1,
                 strip_width: float = 0.4, min_valid_range: float = 0.0,
                 ignore_sectors: Sequence[Sequence[float]] = (),
                 open_max_gap: int = 2) -> Dict:
    """LaserScan の中身 -> 特徴 (JSON にそのまま入る dict)。

    yaw_offset [rad]: LiDAR の 0° がロボットの前から何度回っているか (左が +)。
    min_valid_range [m]: これ未満の点は機体自身の映り込み (自己遮蔽) として無視する。
    ignore_sectors: 機体の支柱などが常に映る角度範囲 [(lo_deg, hi_deg), ...] (ロボット基準)。
    open_max_gap: 開口部の途中で許容する連続 None (欠損・マスク) の最大本数。
    """
    rs = clean_ranges(ranges, range_min, range_max, min_valid_range=min_valid_range)
    angles = [math.degrees(angle_min + i * angle_increment + yaw_offset) for i in range(len(rs))]
    if ignore_sectors:
        rs = [None if any(_in_sector(a, sec[0], sec[1]) for sec in ignore_sectors) else r
              for a, r in zip(angles, rs)]

    free: Dict[str, Optional[float]] = {}
    for name, direction in STRIPS.items():
        free[name] = _strip_free(angles, rs, direction, strip_width, range_max)
    for name, (lo, hi) in SECTORS.items():
        vals = [r for a, r in zip(angles, rs) if r is not None and _in_sector(a, lo, hi)]
        free[name] = round(_percentile(vals, free_quantile), 2) if len(vals) >= 3 else None

    openings = find_openings(angles, rs, open_depth, open_min_width, max_gap=open_max_gap)

    # 間引いた生の距離 (step_deg ごとの最小値。None は分からない)
    n_per = max(1, int(round(step_deg / max(1e-6, abs(math.degrees(angle_increment))))))
    coarse: List[Optional[float]] = []
    for i in range(0, len(rs), n_per):
        chunk = [r for r in rs[i:i + n_per] if r is not None]
        coarse.append(round(min(chunk), 2) if chunk else None)
    return {
        'free': free,
        'openings': openings,
        'ranges': {'angle_min_deg': round(angles[0], 2) if angles else 0.0,
                   'step_deg': round(n_per * math.degrees(angle_increment), 3),
                   'range_max': round(float(range_max), 2), 'values': coarse},
    }


def _strip_free(angles_deg, rs, direction_deg, width, range_max) -> Optional[float]:
    """direction の向きに幅 width の帯を伸ばしたとき、帯の中で一番近い点までの距離。

    帯の中を 1 点も測れていない (視野の外) なら None。測れた点が全部遠ければ range_max。
    """
    d = math.radians(direction_deg)
    c, s = math.cos(d), math.sin(d)
    best, covered = None, False
    for a, r in zip(angles_deg, rs):
        if r is None:
            continue
        ar = math.radians(a)
        x, y = r * math.cos(ar), r * math.sin(ar)
        along, across = x * c + y * s, -x * s + y * c     # 帯の向きに回した座標
        if along <= 0.0:
            continue
        # 帯の中心線から width/2 以内を通る方向を測れていれば、その方向は「見えている」
        if abs(math.atan2(across, along)) < math.radians(10.0):
            covered = True
        if abs(across) <= width / 2.0 and r < range_max:
            best = along if best is None else min(best, along)
    if best is not None:
        return round(best, 2)
    return round(float(range_max), 2) if covered else None


def find_openings(angles_deg: List[float], rs: List[Optional[float]], open_depth: float,
                  min_width: float, max_gap: int = 2) -> List[Dict]:
    """遠く (open_depth 以上) まで抜けている、隣り合った角度の範囲を開口部とする。

    幅は、範囲の両端のすぐ外側 (近い側の壁) の 2 点の間の距離で見積もる。
    両端の外側が無い (視野の端まで抜けている) ときは、open_depth の円弧の長さで見積もる。
    max_gap 個までの連続 None (欠損点・マスクされた支柱) は跨いで 1 つの開口部とみなす。
    戻り値: [{'bearing_deg', 'span_deg', 'width_m', 'depth_m'}] (幅が min_width 以上のもの、中心角の順)
    """
    out: List[Dict] = []
    n = len(rs)
    i = 0
    while i < n:
        if rs[i] is None or rs[i] < open_depth:
            i += 1
            continue
        j = i
        while j + 1 < n:
            if rs[j + 1] is not None:
                if rs[j + 1] >= open_depth:
                    j += 1
                    continue
                break
            # None の連続が max_gap 以下で、その先がまた open_depth 以上なら繋ぐ
            k = j + 1
            while k < n and rs[k] is None and (k - j) <= max_gap:
                k += 1
            if k < n and rs[k] is not None and rs[k] >= open_depth:
                j = k
                continue
            break
        a0, a1 = angles_deg[i], angles_deg[j]
        left = _edge_point(angles_deg, rs, i - 1, -1, open_depth)
        right = _edge_point(angles_deg, rs, j + 1, +1, open_depth)
        if left is not None and right is not None:
            width = math.hypot(left[0] - right[0], left[1] - right[1])
        else:
            width = math.radians(abs(a1 - a0)) * open_depth
        if width >= min_width:
            out.append({'bearing_deg': round(_norm_deg((a0 + a1) / 2.0), 1),
                        'span_deg': round(abs(a1 - a0), 1), 'width_m': round(width, 2),
                        'depth_m': round(min(r for r in rs[i:j + 1] if r is not None), 2)})
        i = j + 1
    return out


def _edge_point(angles_deg, rs, k, step, open_depth):
    """開口部の外側で最初に見つかる、近い (open_depth 未満の) 点の xy。無ければ None。"""
    n = len(rs)
    while 0 <= k < n:
        if rs[k] is not None and rs[k] < open_depth:
            a = math.radians(angles_deg[k])
            return (rs[k] * math.cos(a), rs[k] * math.sin(a))
        if rs[k] is not None:      # まだ遠い (隙間の続き) ことはない: 呼び出し側で除外済み
            return None
        k += step                  # 分からない点は飛ばす
    return None


def compact(summary: Optional[Dict]) -> Optional[Dict]:
    """訪問記録用に、生の距離を除いた小さい形にする。"""
    if not summary:
        return None
    return {'free': summary.get('free'), 'openings': summary.get('openings')}


def scan_structure_changed(prev: Optional[Dict], curr: Optional[Dict],
                           free_ratio_thresh: float = 2.0,
                           free_min_diff: float = 1.5,
                           free_cap: float = 8.0) -> bool:
    """直前ノードと現在の LiDAR 特徴を比べ、空間の構造が大きく変わったか判定する。

    廊下から分岐・広場に出た、ドア前に近づいた・通過した、などをノード記録トリガに使う。
    """
    if not prev or not curr:
        return False
    p_ops = prev.get('openings') or []
    c_ops = curr.get('openings') or []
    if len(p_ops) != len(c_ops):
        return True
    pf, cf = prev.get('free') or {}, curr.get('free') or {}
    for key in ('front', 'left', 'right'):
        a, b = pf.get(key), cf.get(key)
        if a is None or b is None:
            continue
        ca, cb = min(float(a), free_cap), min(float(b), free_cap)
        lo, hi = min(ca, cb), max(ca, cb)
        if hi - lo >= free_min_diff and (lo < 0.1 or hi / lo >= free_ratio_thresh):
            return True
    return False
