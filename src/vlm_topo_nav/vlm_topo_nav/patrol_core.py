"""ROS 非依存: 巡回走行 (patrol) の中核。

  ForwardGuard       URG の前方を見て「止まる / 減速する」を決める (安全の層。自己位置を使わない)
  follow_cmd         odom 上の目標点へ向かう速度指令 (局所の動きの層)
  OwnCmdTracker      /commands/velocity に流れた指令のうち、自分が出していないもの (= keyop) を見分ける
  resolve_subgoals / build_route   サブゴール (ノード番号か名前) からノード列を作る (経路の層)
  evaluate_landmarks ノードに着いたとき、記録してあった目印が見えたかを調べる

rclpy を import しないので、ホストの python3 + pytest だけでテストできる。
"""
import math
import re
from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from vlm_topo_nav import labeling, scanfeat
from vlm_topo_nav.graph import Pose2D, TopoGraph, odom_position


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def norm_angle(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


# ---------------------------------------------------------------- 前方の安全
@dataclass
class GuardResult:
    covered: bool = True          # 進行方向が URG の視野に入っているか (False なら走ってはいけない)
    min_dist: Optional[float] = None   # 進行方向の帯の中で一番近い点までの前方距離 [m] (無ければ None)
    blocked: bool = False         # stop_dist 以内に何かある
    speed_factor: float = 1.0     # 0〜1。1 = 減速なし


class ForwardGuard:
    """進行方向 (ロボットの前) の幅 2*half_width の帯を見て、近い物があれば止める・減速する。

    距離は URG から測る (stop_dist = URG から止まる距離)。角度はロボット基準 (前 0°、左 +) で、
    URG の 0° がロボットの前から回っている角度を yaw_offset で与える (後ろ向きなら 3.1416)。
    """

    def __init__(self, stop_dist: float = 0.45, slow_dist: float = 1.0, half_width: float = 0.25,
                 yaw_offset: float = 0.0, cover_deg: float = 30.0, min_beams: int = 8):
        self.stop_dist, self.slow_dist, self.half_width = stop_dist, slow_dist, half_width
        self.yaw_offset, self.cover_deg, self.min_beams = yaw_offset, cover_deg, min_beams

    def evaluate(self, ranges: Sequence[float], angle_min: float, angle_increment: float,
                 range_min: float, range_max: float) -> GuardResult:
        rs = scanfeat.clean_ranges(list(ranges), range_min, range_max)
        reach = self.stop_dist + self.slow_dist
        covered_beams = 0
        best: Optional[float] = None
        for i, r in enumerate(rs):
            a = norm_angle(angle_min + i * angle_increment + self.yaw_offset)   # ロボット基準
            if abs(math.degrees(a)) <= self.cover_deg:
                covered_beams += 1
            if r is None or abs(a) >= math.pi / 2:
                continue
            x, y = r * math.cos(a), r * math.sin(a)
            if 0.0 < x <= reach and abs(y) <= self.half_width:
                best = x if best is None else min(best, x)
        res = GuardResult(covered=covered_beams >= self.min_beams, min_dist=best)
        if best is not None:
            res.blocked = best <= self.stop_dist
            if not res.blocked:
                res.speed_factor = clamp((best - self.stop_dist) / max(self.slow_dist, 1e-6), 0.0, 1.0)
        return res


def guarded_speed(speed: float, guard: GuardResult, min_creep: float) -> float:
    """減速の度合いを反映した前進速度の上限。止める距離の手前までは min_creep 以上で進む。"""
    if guard.blocked:
        return 0.0
    if guard.speed_factor >= 1.0:
        return speed
    return min(speed, max(min_creep, speed * guard.speed_factor))


# ---------------------------------------------------------------- 目標点への追従
@dataclass
class FollowParams:
    max_angular: float = 0.8        # [rad/s]
    turn_thresh: float = 0.5        # [rad] これより向きがずれていたら、その場で回る
    k_heading: float = 1.5
    min_turn_rate: float = 0.25     # [rad/s] その場旋回の最低速度 (小さすぎると回らない)
    min_speed: float = 0.1          # [m/s] 止まる点の手前の最低速度
    decel_gain: float = 0.8         # 止まる点の手前では v <= decel_gain * 距離


def follow_cmd(pose: Pose2D, target: Tuple[float, float], speed: float, final: bool,
               p: FollowParams = FollowParams()) -> Tuple[float, float, float, float]:
    """戻り値: (v, w, 目標までの距離, 向きのずれ)。final=True ならそこで止まる (手前で減速)。"""
    dx, dy = target[0] - pose.x, target[1] - pose.y
    dist = math.hypot(dx, dy)
    err = norm_angle(math.atan2(dy, dx) - pose.yaw) if dist > 1e-3 else 0.0
    if abs(err) > p.turn_thresh:
        rate = clamp(abs(p.k_heading * err), p.min_turn_rate, p.max_angular)
        return 0.0, math.copysign(rate, err), dist, err
    v = speed * max(0.3, math.cos(err) ** 2)
    if final:
        v = min(v, max(p.min_speed, p.decel_gain * dist))
    w = clamp(p.k_heading * err, -p.max_angular, p.max_angular)
    return v, w, dist, err


def passed_node(pose: Pose2D, node: Tuple[float, float], prev: Optional[Tuple[float, float]],
                near: float = 1.0) -> bool:
    """ノードのそばを、横にずれたまま通り過ぎたか (前のノードから見て、ノードより先に出た)。"""
    if prev is None:
        return False
    if math.hypot(node[0] - pose.x, node[1] - pose.y) > near:
        return False
    sx, sy = node[0] - prev[0], node[1] - prev[1]
    return (pose.x - node[0]) * sx + (pose.y - node[1]) * sy > 0.0


# ---------------------------------------------------------------- 時刻付きの姿勢
class PoseBuffer:
    """odom の姿勢を時刻付きで数秒分持ち、画像の撮影時刻の姿勢を補間して返す。

    SAM3 は結果が 0.5 秒ほど遅れて届く。届いた時刻の姿勢を使うと、走行中は 25 cm ほど古い画像に
    新しい姿勢を掛けることになる。odom は短時間の相対移動なら信用できるので、撮影時刻の姿勢を引く。
    """

    def __init__(self, horizon: float = 5.0, max_gap: float = 1.0):
        self.horizon, self.max_gap = horizon, max_gap
        self.buf: deque = deque()          # (t, Pose2D)。t は昇順

    def add(self, t: float, pose: Pose2D) -> None:
        if self.buf and t < self.buf[-1][0]:
            return                          # 時刻が戻った (古いメッセージ) ものは捨てる
        self.buf.append((t, pose))
        while self.buf and t - self.buf[0][0] > self.horizon:
            self.buf.popleft()

    def at(self, t: float) -> Optional[Pose2D]:
        """時刻 t の姿勢。範囲外で、一番近い記録が max_gap 秒より離れていれば None。"""
        if not self.buf:
            return None
        first, last = self.buf[0], self.buf[-1]
        if t <= first[0]:
            return first[1] if first[0] - t <= self.max_gap else None
        if t >= last[0]:
            return last[1] if t - last[0] <= self.max_gap else None
        prev = first
        for cur in self.buf:
            if cur[0] >= t:
                span = cur[0] - prev[0]
                k = 0.0 if span <= 1e-9 else (t - prev[0]) / span
                a, b = prev[1], cur[1]
                return Pose2D(a.x + k * (b.x - a.x), a.y + k * (b.y - a.y),
                              norm_angle(a.yaw + k * norm_angle(b.yaw - a.yaw)))
            prev = cur
        return last[1]


# ---------------------------------------------------------------- keyop の割り込み
class OwnCmdTracker:
    """自分が出した速度指令を覚えておき、同じトピックに流れた他の指令 (keyop) を見分ける。

    kobuki_keyop は、速度が 0 でないあいだだけ 10 Hz で指令を出し、スペースで 0 を 1 回出す。
    自分の指令と値が一致しないものは「他者」とみなす。
    """

    def __init__(self, window: float = 0.5, eps: float = 1e-9):
        self.window, self.eps = window, eps
        self.sent: deque = deque()

    def sent_cmd(self, v: float, w: float, t: float) -> None:
        self.sent.append((t, v, w))

    def is_own(self, v: float, w: float, t: float) -> bool:
        while self.sent and t - self.sent[0][0] > self.window:
            self.sent.popleft()
        return any(abs(v - sv) <= self.eps and abs(w - sw) <= self.eps for _, sv, sw in self.sent)


# ---------------------------------------------------------------- 経路
def parse_tokens(text: str) -> List[str]:
    """'3 10 22' / '3,10,22' / 'kitchen door' -> ['3','10','22'] ..."""
    return [t for t in re.split(r'[\s,]+', text.strip()) if t]


def resolve_subgoals(graph: TopoGraph, tokens: Sequence[str],
                     start: Optional[int]) -> Tuple[List[int], str]:
    """トークン (ノード番号、または場所・目印の名前) をノード番号にする。戻り値: (番号の列, エラー文)。

    名前が複数のノードに当たるときは、直前のノードから経路が一番短いものを選ぶ。
    """
    out: List[int] = []
    cur = start
    for tok in tokens:
        if tok.lstrip('-').isdigit():
            nid = int(tok)
            if nid not in graph.nodes:
                return [], 'ノード %s はありません' % tok
        else:
            hits = graph.find_by_name(tok)
            if not hits:
                return [], '「%s」に当たるノードがありません' % tok
            best, best_len = None, float('inf')
            for h in hits:
                path = graph.shortest_path(cur, h) if cur is not None else [h]
                length = _path_length(graph, path) if path else float('inf')
                if length < best_len:
                    best, best_len = h, length
            if best is None:
                return [], '「%s」へ行く経路がありません (ノード %s から)' % (tok, cur)
            nid = best
        out.append(nid)
        cur = nid
    return out, ''


def _path_length(graph: TopoGraph, path: Sequence[int]) -> float:
    return sum(graph.edge(a, b).distance for a, b in zip(path, path[1:]))


def build_route(graph: TopoGraph, pose: Pose2D, subgoals: Sequence[int],
                max_start_dist: float = 2.0) -> Tuple[List[Tuple[int, bool]], str]:
    """今の位置から、サブゴールを順にたどるノード列を作る。

    戻り値: ([(ノード番号, サブゴールか)], エラー文)。
    今いる位置に一番近いノードから始める。そのノードが、次のノードへ向かう途中で既に後ろになっていれば省く。
    """
    if not graph.nodes:
        return [], '地図にノードがありません'
    start, d = graph.nearest(pose)
    if d > max_start_dist:
        return [], ('今の位置から一番近いノード %s まで %.1f m あります (上限 %.1f m)。地図を取ったときと odom の'
                    '原点が違う (Kobuki を再起動した) 可能性があります' % (start, d, max_start_dist))
    route: List[Tuple[int, bool]] = []
    cur = start
    for k, g in enumerate(subgoals):
        path = graph.shortest_path(cur, g)
        if path is None:
            return [], 'ノード %s から %s へ行く経路がありません (地図がつながっていません)' % (cur, g)
        if len(path) > 1 and k == 0:
            p0, p1 = graph.nodes[path[0]].pose, graph.nodes[path[1]].pose
            if math.hypot(p1.x - pose.x, p1.y - pose.y) < p0.distance_to(p1):
                path = path[1:]            # 既に最初のノードと次のノードの間にいる
        elif k > 0:
            path = path[1:]                # 前のサブゴール (= cur) には着いている
        for i, n in enumerate(path):
            route.append((n, i == len(path) - 1))
        if not path:                       # 既にサブゴールにいる: 最後の項目をサブゴールにする
            if route:
                route[-1] = (route[-1][0], True)
            else:
                route.append((g, True))
        cur = g
    return route, ''


# ---------------------------------------------------------------- 目印の確認
def evaluate_landmarks(node, frames: Sequence[Tuple[Pose2D, List[dict]]],
                       offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
                       min_score: float = 0.3) -> Dict:
    """ノードに記録してあった目印が、集めたフレームで見えたか。

    frames: [(そのときの odom 姿勢, /sam3/objects の配列)]。
    戻り値: {expected, seen, not_seen, deltas: {名前: [dx, dy, 距離]}, frames}
      not_seen はフレームがあったのに見えなかったもの。フレームが無いときは unknown にする。
    deltas は、見えた位置 (odom) - 記録してあった位置 (odom)。odom のずれの目安になる。
    """
    names = [labeling.normalize_name(lm.name) for lm in node.landmarks]
    res: Dict = {'expected': names, 'seen': [], 'not_seen': [], 'unknown': [], 'deltas': {},
                 'frames': len(frames)}
    if not frames:
        res['unknown'] = list(names)
        return res
    for lm, name in zip(node.landmarks, names):
        best = None
        for pose, objs in frames:
            for o in objs:
                if labeling.normalize_name(o.get('prompt', '')) != name:
                    continue
                if float(o.get('score', 0.0)) < min_score:
                    continue
                key = (o.get('pos') is not None, float(o.get('score', 0.0)))
                if best is None or key > best[0]:
                    best = (key, pose, o)
        if best is None:
            res['not_seen'].append(name)
            continue
        res['seen'].append(name)
        _, pose, o = best
        obs = odom_position(pose, o.get('pos'), offset)
        if obs is not None and lm.pos_odom:
            dx, dy = obs[0] - lm.pos_odom[0], obs[1] - lm.pos_odom[1]
            res['deltas'][name] = [round(dx, 3), round(dy, 3), round(math.hypot(dx, dy), 3)]
    return res
