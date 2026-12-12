"""ROS 非依存: 地図のノードの上での自己位置の推定 (離散ベイズ)。

「今どのノードにいるか」の確率 (belief) を持つ。
  - 事前確率: odom の位置からの距離 (ガウス)。出発点・最後に確信できた地点から走った距離が長いほど、
    odom を信用しない (sigma が広がる)。
  - 観測: 着いたノードで目印が見えた / 見えなかった (patrol_core.evaluate_landmarks の結果)。
    目印ごとの「見える確率」は、地図に数えてある seen / missed から決める。1 つの目印では決めず、
    目印の組み合わせ (並び) で重み付けする。
  - 確信できたら、見えた目印の位置のずれ (deltas) の中央値から、odom の補正量を出す。

自己位置が外れても危なくないように、patrol の安全の層・局所の動きの層は、この推定を使わない。
使うのは経路の層だけ (今いるノードの判定)。
"""
import math
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from vlm_topo_nav import labeling
from vlm_topo_nav.graph import Pose2D, TopoGraph


@dataclass
class LocalizerParams:
    sigma0: float = 0.6            # [m] 出発直後の odom の信用範囲
    evidence_decay_m: float = 5.0  # 観測の重みが 1/e になるまでに走る距離 [m]
    drift_rate: float = 0.10       # 走った距離 1 m あたりに広がる sigma [m]
    sigma_max: float = 15.0
    p_see_min: float = 0.1         # 目印の「見える確率」の下限・上限 (1 回で確率 0 / 1 にしない)
    p_see_max: float = 0.9
    p_false: float = 0.05          # そのノードの目印でない名前が見えてしまう確率 (取り違えの目安)
    uniform_mix: float = 0.02      # 見失ったときに全体から探し直せるように、一様な確率を混ぜる割合
    confident: float = 0.7         # この確率を超えたら「確信できた」(odom の信用範囲を戻す)
    lost: float = 0.3              # 一番高い確率がこれ未満なら「見失った」
    scan_weight: float = 0.5       # LiDAR の形の尤度の指数 (1 = 全面的に信じる。人や動く物があるので弱める)
    scan_sigma0: float = 0.4       # [m] 空きの比較の許容 (距離が遠いほど広げる)
    scan_sigma_rel: float = 0.2
    scan_cap: float = 6.0          # [m] これより遠い空きは同じとみなす
    scan_floor: float = 0.1        # 1 方向の尤度の下限 (人が立っていても、そのノードを 0 にしない)
    open_match_deg: float = 25.0   # 開口部の向きがこれ以内なら同じとみなす
    open_miss: float = 0.7         # 開口部が 1 つ合わないごとの係数


@dataclass
class Estimate:
    node: Optional[int]
    prob: float
    runner_up: Optional[int]
    runner_prob: float
    confident: bool
    lost: bool
    correction: Optional[Tuple[float, float]] = None   # odom に足す補正 (x, y) [m]。確信できたとき、目印のずれから
    belief: Dict[int, float] = field(default_factory=dict)


def name_weights(graph: TopoGraph) -> Dict[str, float]:
    """目印の名前ごとの重み (0〜1)。多くのノードにある名前 (building、steps など) は、場所を区別する力が弱いので小さくする。

    重み = log((N+1)/(df+1)) / log(N+1)。N = ノード数、df = その名前を持つノードの数。
    """
    n = max(1, len(graph.nodes))
    df: Dict[str, int] = {}
    for node in graph.nodes.values():
        for name in {labeling.normalize_name(lm.name) for lm in node.landmarks}:
            df[name] = df.get(name, 0) + 1
    return {k: math.log((n + 1) / (v + 1)) / math.log(n + 1) for k, v in df.items()}


def landmark_p_see(lm, p: LocalizerParams) -> float:
    n = lm.seen + lm.missed
    r = (lm.seen / n) if n > 0 else 0.7
    return min(p.p_see_max, max(p.p_see_min, r))


def node_likelihood(node, seen: Sequence[str], not_seen: Sequence[str], p: LocalizerParams,
                    weights: Optional[Dict[str, float]] = None) -> float:
    """このノードにいたとして、目印の見え方 (seen / not_seen) が出る確からしさ。

    weights (name_weights) を渡すと、区別する力の弱い名前の影響を小さくする (確率を weight 乗する)。
    """
    w = (lambda n: max(0.15, weights.get(n, 1.0))) if weights else (lambda n: 1.0)
    seen_s, not_seen_s = set(seen), set(not_seen)
    like = 1.0
    known = set()
    for lm in node.landmarks:
        name = labeling.normalize_name(lm.name)
        known.add(name)
        ps = landmark_p_see(lm, p)
        if name in seen_s:
            like *= ps ** w(name)
        elif name in not_seen_s:
            like *= (1.0 - ps) ** w(name)
    for name in seen_s - known:
        like *= p.p_false ** w(name)      # 見えたのに、このノードの目印にない
    return like


def scan_likelihood(node_scan: Optional[dict], obs_scan: Optional[dict], p: LocalizerParams) -> float:
    """止まって取った LiDAR の形 (scanfeat.scan_summary) が、そのノードの記録と合う度合い。

    比べるのは、前後左右などの空き (free) と開口部 (openings) だけ。どちらかが無ければ 1 (影響なし)。
    人が立っていても 1 方向で全体が 0 にならないよう、方向ごとに下限を置き、全体は weight 乗で弱める。
    """
    if not node_scan or not obs_scan:
        return 1.0
    like = 1.0
    nf, of = node_scan.get('free') or {}, obs_scan.get('free') or {}
    for k, a in nf.items():
        b = of.get(k)
        if a is None or b is None:
            continue
        a, b = min(a, p.scan_cap), min(b, p.scan_cap)
        sigma = p.scan_sigma0 + p.scan_sigma_rel * min(a, b)
        like *= max(p.scan_floor, math.exp(-((a - b) ** 2) / (2 * sigma * sigma)))
    nop, oop = node_scan.get('openings') or [], obs_scan.get('openings') or []
    for o in oop:
        if not any(abs(_ang(o['bearing_deg'] - q['bearing_deg'])) <= p.open_match_deg for q in nop):
            like *= p.open_miss
    for q in nop:
        if not any(abs(_ang(o['bearing_deg'] - q['bearing_deg'])) <= p.open_match_deg for o in oop):
            like *= p.open_miss
    return like ** p.scan_weight


def _ang(d: float) -> float:
    return (d + 180.0) % 360.0 - 180.0


class Localizer:
    def __init__(self, graph: TopoGraph, params: Optional[LocalizerParams] = None):
        self.g = graph
        self.p = params or LocalizerParams()
        self.belief: Dict[int, float] = {}
        self.evidence: Dict[int, float] = {}   # 観測の尤度の積。走るほど薄める (古い観測を信じ続けない)
        self.travelled = 0.0          # 最後に確信できた地点 (または出発点) から走った距離 [m]
        self.last_pose: Optional[Pose2D] = None
        self.offset = (0.0, 0.0)      # odom に足す補正の累積 (x, y)

    # ------------------------------------------------------------ 動き
    def reset(self, pose: Pose2D) -> None:
        self.travelled, self.last_pose, self.offset = 0.0, pose, (0.0, 0.0)
        self.evidence = {i: 1.0 for i in self.g.nodes}
        self._update_belief(pose)

    def corrected(self, pose: Pose2D) -> Pose2D:
        return Pose2D(pose.x + self.offset[0], pose.y + self.offset[1], pose.yaw)

    def move(self, pose: Pose2D) -> None:
        """odom が進んだ分だけ、信用範囲を広げて、事前確率を作り直す。"""
        step = pose.distance_to(self.last_pose) if self.last_pose is not None else 0.0
        self.travelled += step
        self.last_pose = pose
        k = math.exp(-step / max(self.p.evidence_decay_m, 1e-6))
        self.evidence = {i: max(v, 1e-12) ** k for i, v in self.evidence.items()}
        self._update_belief(pose)

    def _update_belief(self, pose: Pose2D) -> None:
        prior = self._prior(pose)
        self.belief = self._normalize({i: prior[i] * self.evidence.get(i, 1.0) for i in prior})

    def _sigma(self) -> float:
        return min(self.p.sigma_max, self.p.sigma0 + self.p.drift_rate * self.travelled)

    def _prior(self, pose: Pose2D) -> Dict[int, float]:
        cp = self.corrected(pose)
        s = self._sigma()
        w = {i: math.exp(-(n.pose.distance_to(cp) ** 2) / (2 * s * s)) for i, n in self.g.nodes.items()}
        return self._normalize(w)

    def _normalize(self, w: Dict[int, float]) -> Dict[int, float]:
        tot = sum(w.values())
        n = len(w)
        if n == 0:
            return {}
        if tot <= 1e-12:
            return {i: 1.0 / n for i in w}
        u = self.p.uniform_mix
        return {i: (1 - u) * v / tot + u / n for i, v in w.items()}

    # ------------------------------------------------------------ 観測
    def observe(self, seen: Sequence[str], not_seen: Sequence[str],
                deltas: Optional[Dict[str, Sequence[float]]] = None,
                scan: Optional[dict] = None) -> Estimate:
        """目印の見え方 (と、止まって取った LiDAR の形) で、確率を更新する。

        seen / not_seen は evaluate_landmarks の結果の名前。scan は scanfeat.scan_summary の結果。"""
        if not self.belief:
            self.evidence = {i: 1.0 for i in self.g.nodes}
            self.belief = self._normalize({i: 1.0 for i in self.g.nodes})
        for i, n in self.g.nodes.items():
            self.evidence[i] = self.evidence.get(i, 1.0) * node_likelihood(n, seen, not_seen, self.p) \
                * scan_likelihood(n.scan, scan, self.p)
        m = max(self.evidence.values()) or 1.0
        self.evidence = {i: v / m for i, v in self.evidence.items()}
        if self.last_pose is not None:
            self._update_belief(self.last_pose)
        else:
            self.belief = self._normalize(dict(self.evidence))
        est = self.estimate()
        if est.confident and deltas:
            est.correction = self._correction(est.node, deltas)
        if est.confident:
            self.travelled = 0.0
        return est

    def _correction(self, nid, deltas) -> Optional[Tuple[float, float]]:
        """見えた目印の位置のずれの中央値。ずれが 0.15 m 未満なら補正しない。"""
        vals = [d for d in deltas.values() if d is not None and len(d) >= 2]
        if not vals:
            return None
        dx = statistics.median(-d[0] for d in vals)
        dy = statistics.median(-d[1] for d in vals)
        if math.hypot(dx, dy) < 0.15:
            return None
        return (round(dx, 3), round(dy, 3))

    def clear_evidence(self) -> None:
        """これまでの観測を捨てる (観察し直して、全体で推定し直すとき)。"""
        self.evidence = {i: 1.0 for i in self.g.nodes}

    def apply_correction(self, corr: Optional[Tuple[float, float]]) -> None:
        if corr:
            self.offset = (self.offset[0] + corr[0], self.offset[1] + corr[1])

    def estimate(self) -> Estimate:
        if not self.belief:
            return Estimate(None, 0.0, None, 0.0, False, True)
        ranked = sorted(self.belief.items(), key=lambda kv: -kv[1])
        (b, pb) = ranked[0]
        (r, pr) = ranked[1] if len(ranked) > 1 else (None, 0.0)
        return Estimate(b, pb, r, pr, pb >= self.p.confident, pb < self.p.lost,
                        belief={i: round(v, 4) for i, v in ranked[:5]})


# ---------------------------------------------------------------- 経路上の推定 (屋外の似た景色向け)
@dataclass
class RouteParams:
    bin_m: float = 0.5
    rates: Tuple[float, ...] = (0.7, 0.8, 0.9, 1.0, 1.1)   # 実際に進んだ距離 / odom の進み (滑りの率)
    rate_prior_sigma: float = 0.2      # 1.0 を中心にした事前分布の広がり
    step_sigma: float = 0.04           # 進みの誤差 (進んだ距離に対する割合)
    rate_mix: float = 0.02             # 1 回の更新ごとに、率の分布を一様に近づける割合 (路面が変わる)
    like_floor: float = 0.02           # 観測の尤度の下限 (1 回の観測違いで、本当の位置を消さない)
    confident: float = 0.7             # 推定ノードの周りにこれだけの確率があれば確信
    max_spread_nodes: float = 0.8      # 位置の広がり (標準偏差) がノード間隔のこの割合以下
    scan_floor: float = 0.3


@dataclass
class RouteEstimate:
    node: Optional[int]
    prob: float                 # 推定ノードのまわり (ノード間隔の半分以内) の確率
    s: float                    # 経路上の推定位置 [m] (最初のノードから)
    spread: float               # 位置の標準偏差 [m]
    rate: float                 # 滑りの率の推定 (実際に進んだ距離 / odom の進み)
    confident: bool
    ambiguous: bool             # 確率が 2 か所以上に割れている
    second: Optional[int] = None
    second_prob: float = 0.0


class RouteFilter:
    """経路 (ノード列) 上の連続位置 s と、滑りの率 r を同時に推定するグリッドフィルタ。

    状態: (位置 s, 率 r)。odom が d 進むと、実体は r*d 進む (誤差つき)。観測 (目印・LiDAR の形) は、
    その位置に一番近いノードの記録との一致度で重み付けする。
    odom の絶対位置は使わず、進んだ距離 (相対) だけを使う。観測を薄めずに積み上げるので、
    1 か所では区別がつかない景色でも、目印の並び (どこに何があるか) で位置が絞れる。
    確信できないとき (割れている・広がっている) は、確信できないと返す: 呼ぶ側は補正に使わない。
    """

    def __init__(self, graph: TopoGraph, route: Sequence[int], params: Optional[RouteParams] = None,
                 p: Optional[LocalizerParams] = None):
        import numpy as np
        self.np = np
        self.g, self.route = graph, list(route)
        self.rp = params or RouteParams()
        self.lp = p or LocalizerParams()
        self.w = name_weights(graph)
        self.arc = [0.0]
        for a, b in zip(self.route, self.route[1:]):
            e = graph.edge(a, b)
            self.arc.append(self.arc[-1] + (e.distance if e else graph.nodes[a].pose.distance_to(graph.nodes[b].pose)))
        self.length = max(self.arc[-1], self.rp.bin_m)
        self.nbin = int(math.ceil(self.length / self.rp.bin_m)) + 1
        self.grid = np.arange(self.nbin) * self.rp.bin_m
        self.near = np.array([self._nearest_idx(s) for s in self.grid])   # 各ビンに一番近いノードの route の添字
        self.rates = np.array(self.rp.rates)
        self.b = np.zeros((len(self.rates), self.nbin))
        self.reset(0.0)

    def _nearest_idx(self, s: float) -> int:
        return min(range(len(self.arc)), key=lambda k: abs(self.arc[k] - s))

    def reset(self, s0: float = 0.0, sigma: float = 1.0) -> None:
        np = self.np
        pr = np.exp(-0.5 * ((self.rates - 1.0) / self.rp.rate_prior_sigma) ** 2)
        pos = np.exp(-0.5 * ((self.grid - s0) / sigma) ** 2)
        self.b = pr[:, None] * pos[None, :]
        self._norm()

    def _norm(self) -> None:
        t = self.b.sum()
        self.b = self.b / t if t > 1e-300 else self.np.ones_like(self.b) / self.b.size

    def move(self, odom_step: float) -> None:
        """odom が odom_step [m] 進んだ。率ごとに、実体の進み r*d (誤差 step_sigma) だけ位置をずらす。"""
        if odom_step <= 1e-6:
            return
        out = self.np.zeros_like(self.b)
        for k, r in enumerate(self.rates):
            out[k] = self._shift(self.b[k], r * odom_step, max(0.15, self.rp.step_sigma * odom_step))
        self.b = out
        if self.rp.rate_mix > 0:           # 路面が変われば率も変わる: 率の分布を少し一様に近づける
            m = self.rp.rate_mix
            self.b = (1 - m) * self.b + m * self.b.sum(axis=0, keepdims=True) / len(self.rates)
        self._norm()

    def _shift(self, row, mu: float, sd: float):
        """位置の分布 row を、平均 mu・標準偏差 sd だけ前へ動かす。経路の端を越えた分は端のビンに溜める。"""
        np = self.np
        half = int(math.ceil((abs(mu) + 4 * sd) / self.rp.bin_m)) + 1
        res = np.zeros(self.nbin)
        offs = np.arange(-half, half + 1)
        w = np.exp(-0.5 * ((offs * self.rp.bin_m - mu) / sd) ** 2)
        w /= w.sum()
        for d, wt in zip(offs, w):
            if wt < 1e-6:
                continue
            src = np.arange(self.nbin)
            dst = np.clip(src + d, 0, self.nbin - 1)
            np.add.at(res, dst, wt * row)
        return res

    def observe(self, seen: Sequence[str], not_seen: Sequence[str], scan: Optional[dict] = None,
                weight: float = 1.0) -> RouteEstimate:
        np = self.np
        like_node = []
        for nid in self.route:
            node = self.g.nodes[nid]
            lk = node_likelihood(node, seen, not_seen, self.lp, self.w)
            if scan:
                lk *= max(self.rp.scan_floor, scan_likelihood(node.scan, scan, self.lp))
            like_node.append(lk)
        mx = max(like_node) or 1.0
        like_node = np.array([max(self.rp.like_floor, v / mx) for v in like_node]) ** weight   # weight<1: 走りながら何度も観測するとき、同じ証拠を重ねすぎない
        self.b = self.b * like_node[self.near][None, :]
        self._norm()
        return self.estimate()

    def estimate(self) -> RouteEstimate:
        np = self.np
        pos = self.b.sum(axis=0)
        mean = float((pos * self.grid).sum())
        sd = float(math.sqrt(max(0.0, (pos * (self.grid - mean) ** 2).sum())))
        # 各ノードの「担当の範囲」(隣との中間まで) の確率
        mass = np.zeros(len(self.route))
        np.add.at(mass, self.near, pos)
        order = np.argsort(-mass)
        k = int(order[0])
        spacing = (self.arc[-1] / max(1, len(self.arc) - 1)) if len(self.arc) > 1 else 1.0
        rate = float((self.b.sum(axis=1) * self.rates).sum())
        ambiguous = bool(len(order) > 1 and mass[order[1]] > 0.25)
        conf = bool(mass[k] >= self.rp.confident and sd <= self.rp.max_spread_nodes * spacing and not ambiguous)
        sec = int(order[1]) if len(order) > 1 else None
        return RouteEstimate(self.route[k], float(mass[k]), mean, sd, rate, conf, ambiguous,
                             self.route[sec] if sec is not None else None,
                             float(mass[sec]) if sec is not None else 0.0)
