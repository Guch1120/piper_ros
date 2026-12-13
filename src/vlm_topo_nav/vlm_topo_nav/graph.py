"""ROS 非依存の中核: 場所のつながりの地図 (トポロジカルグラフ) と、その計算。

地図は「ノード = 地点」「エッジ = 地点どうしのつながり」のグラフ。
ノードは odom 上の姿勢と、そこで見えた物 (VLM が名前を付け、SAM3 で位置を測ったもの) を持つ。
rclpy を import しないので、ホストの python3 + pytest だけでテストできる。
"""
import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

GRAPH_VERSION = 2   # 2: signs / scan / visits / Landmark.seen・missed を追加 (1 も読める)


@dataclass
class Pose2D:
    x: float = 0.0
    y: float = 0.0
    yaw: float = 0.0          # [rad]

    def distance_to(self, other: 'Pose2D') -> float:
        return math.hypot(other.x - self.x, other.y - self.y)

    def transform(self, local: Tuple[float, float]) -> Tuple[float, float]:
        """この姿勢から見た相対位置 (前 x, 左 y) を、姿勢と同じ座標系 (odom) の位置にする。"""
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return (self.x + c * local[0] - s * local[1], self.y + s * local[0] + c * local[1])


@dataclass
class Landmark:
    """ノードで見えた物 1 つ。"""
    name: str                                      # SAM3 に渡したプロンプト (VLM が付けた名前)
    score: float = 0.0
    pos_robot: Optional[List[float]] = None        # ロボット基準 [x 前, y 左, z 上] (m)。深度が無ければ None
    pos_odom: Optional[List[float]] = None         # odom 基準 [x, y] (m)
    centroid_px: Optional[List[float]] = None      # 画像上の重心 [u, v]
    area_frac: Optional[float] = None              # 検出の面積が画像に占める割合 (0〜1)。近づいた度合いの目安になる
    count: int = 1                                 # 同じ名前で検出された個数
    seen: int = 1                                  # このノードで見えた回数 (記録時を含む)
    missed: int = 0                                # 再訪して探したが見えなかった回数


@dataclass
class PlaceNode:
    id: int
    pose: Pose2D
    stamp: float = 0.0                             # 記録した時刻 (UNIX 秒)
    trigger: str = 'manual'                        # manual | distance
    place: str = ''                                # VLM が付けた場所の名前 (例: hallway)
    description: str = ''                          # VLM による一文の説明
    landmarks: List[Landmark] = field(default_factory=list)
    not_found: List[str] = field(default_factory=list)   # VLM が挙げたが SAM3 で見つからなかった名前
    floor_ratio: Optional[float] = None            # 画像に占める床 (SAM3 の floor) の割合
    image: str = ''                                # 地図フォルダからの相対パス
    vlm_reply: str = ''
    signs: List[str] = field(default_factory=list)       # VLM が読んだ表示の文字 (そのまま)
    scan: Optional[dict] = None                    # LiDAR の特徴 (scanfeat.scan_summary)
    visits: List[dict] = field(default_factory=list)     # 再訪して見直した記録 (record_visit)
    hand_ops: List[list] = field(default_factory=list)   # 人力 odom の入力 [['t', 度], ['d', m]]。前のノードからの動き


@dataclass
class Edge:
    a: int
    b: int
    distance: float = 0.0                          # odom 上の直線距離 (m)
    count: int = 1                                 # このつながりを通った回数


class TopoGraph:
    def __init__(self, frame: str = 'odom'):
        self.frame = frame
        self.nodes: Dict[int, PlaceNode] = {}
        self.edges: List[Edge] = []
        self.created = time.time()

    # ------------------------------------------------------------ 編集
    def add_node(self, pose: Pose2D, **kw) -> PlaceNode:
        nid = max(self.nodes) + 1 if self.nodes else 0
        node = PlaceNode(id=nid, pose=pose, stamp=kw.pop('stamp', time.time()), **kw)
        self.nodes[nid] = node
        return node

    def connect(self, a: int, b: int) -> Optional[Edge]:
        """a と b をつなぐ (向きなし)。既にあれば通った回数を増やす。a == b なら何もしない。"""
        if a == b or a not in self.nodes or b not in self.nodes:
            return None
        e = self.edge(a, b)
        if e is not None:
            e.count += 1
            return e
        e = Edge(a=min(a, b), b=max(a, b),
                 distance=round(self.nodes[a].pose.distance_to(self.nodes[b].pose), 3))
        self.edges.append(e)
        return e

    def record_visit(self, nid: int, pose: Pose2D, seen: List[str], missed: List[str],
                     scan: Optional[dict] = None, stamp: Optional[float] = None) -> Optional[dict]:
        """再訪して目印を探し直した結果を残し、目印ごとの見えた/見えなかった回数を数える。"""
        node = self.nodes.get(nid)
        if node is None:
            return None
        for lm in node.landmarks:
            if lm.name in seen:
                lm.seen += 1
            elif lm.name in missed:
                lm.missed += 1
        visit = {'stamp': stamp if stamp is not None else time.time(),
                 'pose': [round(pose.x, 3), round(pose.y, 3), round(pose.yaw, 3)],
                 'seen': list(seen), 'missed': list(missed), 'scan': scan}
        node.visits.append(visit)
        return visit

    def edge(self, a: int, b: int) -> Optional[Edge]:
        lo, hi = min(a, b), max(a, b)
        return next((e for e in self.edges if e.a == lo and e.b == hi), None)

    def neighbors(self, nid: int) -> List[int]:
        return sorted({e.b if e.a == nid else e.a for e in self.edges if nid in (e.a, e.b)})

    def nearest(self, pose: Pose2D) -> Tuple[Optional[int], float]:
        best, dist = None, float('inf')
        for n in self.nodes.values():
            d = n.pose.distance_to(pose)
            if d < dist:
                best, dist = n.id, d
        return best, dist

    # ------------------------------------------------------------ 経路
    def shortest_path(self, start: int, goal: int) -> Optional[List[int]]:
        """エッジの距離で最短のノード列 (ダイクストラ)。つながっていなければ None。"""
        if start not in self.nodes or goal not in self.nodes:
            return None
        dist, prev, todo = {start: 0.0}, {}, {start}
        done = set()
        while todo:
            u = min(todo, key=lambda n: dist[n])
            todo.discard(u)
            if u == goal:
                break
            done.add(u)
            for v in self.neighbors(u):
                if v in done:
                    continue
                nd = dist[u] + max(self.edge(u, v).distance, 1e-3)
                if nd < dist.get(v, float('inf')):
                    dist[v], prev[v] = nd, u
                    todo.add(v)
        if goal not in dist:
            return None
        path = [goal]
        while path[-1] != start:
            path.append(prev[path[-1]])
        return path[::-1]

    def find_by_name(self, name: str) -> List[int]:
        """場所の名前・説明・見えた物の名前に name を含むノード (大文字小文字は無視)。"""
        q = name.strip().lower()
        hits = []
        for n in self.nodes.values():
            words = [n.place, n.description] + [lm.name for lm in n.landmarks] + list(n.signs)
            if any(q and q in w.lower() for w in words):
                hits.append(n.id)
        return hits

    # ------------------------------------------------------------ 保存
    def to_dict(self) -> dict:
        return {'version': GRAPH_VERSION, 'frame': self.frame, 'created': self.created,
                'nodes': [asdict(n) for n in sorted(self.nodes.values(), key=lambda n: n.id)],
                'edges': [asdict(e) for e in self.edges]}

    @classmethod
    def from_dict(cls, d: dict) -> 'TopoGraph':
        g = cls(frame=d.get('frame', 'odom'))
        g.created = d.get('created', time.time())
        for nd in d.get('nodes', []):
            nd = dict(nd)
            nd['pose'] = Pose2D(**nd['pose'])
            nd['landmarks'] = [Landmark(**lm) for lm in nd.get('landmarks', [])]
            node = PlaceNode(**nd)
            g.nodes[node.id] = node
        g.edges = [Edge(**e) for e in d.get('edges', [])]
        return g

    def save(self, path: str) -> None:
        """一時ファイルに書いてから置き換える (書き込み中に落ちても前の地図が残る)。"""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> 'TopoGraph':
        with open(path, encoding='utf-8') as f:
            return cls.from_dict(json.load(f))


# ---------------------------------------------------------------- 記録の判断
def yaw_from_quat(x: float, y: float, z: float, w: float) -> float:
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


class StillDetector:
    """odom の速度が小さい状態が hold_sec 続いたら「止まっている」とする。"""

    def __init__(self, max_linear: float = 0.02, max_angular: float = 0.05,
                 hold_sec: float = 0.5):
        self.max_linear, self.max_angular, self.hold_sec = max_linear, max_angular, hold_sec
        self.since: Optional[float] = None

    def update(self, linear: float, angular: float, now: float) -> bool:
        if abs(linear) <= self.max_linear and abs(angular) <= self.max_angular:
            if self.since is None:
                self.since = now
        else:
            self.since = None
        return self.is_still(now)

    def is_still(self, now: float) -> bool:
        return self.since is not None and now - self.since >= self.hold_sec


def capture_decision(graph: TopoGraph, pose: Pose2D, last_pose: Optional[Pose2D],
                     spacing: float, revisit_radius: float) -> Tuple[str, Optional[int]]:
    """距離による自動記録の判断。

    戻り値:
      ('none', None)       まだ記録しない (最後の記録から spacing 未満)
      ('revisit', id)      既存ノード id の近く (revisit_radius 以内) に来た -> 新しく作らずつなぐだけ
      ('new', None)        新しいノードを作る
    """
    if last_pose is not None and last_pose.distance_to(pose) < spacing:
        return 'none', None
    nid, d = graph.nearest(pose)
    if nid is not None and d <= revisit_radius:
        return 'revisit', nid
    return 'new', None


def odom_position(pose: Pose2D, pos_robot: Optional[List[float]],
                  offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Optional[List[float]]:
    """ロボット基準の位置を odom 基準 [x, y] にする。

    offset は odom の子 (base_footprint) から見た、位置の基準フレーム (アームの base_link) の
    [x, y, yaw]。tf が無いので、パラメータで与える。
    """
    if pos_robot is None:
        return None
    ox, oy, oyaw = offset
    c, s = math.cos(oyaw), math.sin(oyaw)
    lx = ox + c * pos_robot[0] - s * pos_robot[1]
    ly = oy + s * pos_robot[0] + c * pos_robot[1]
    x, y = pose.transform((lx, ly))
    return [round(x, 3), round(y, 3)]
