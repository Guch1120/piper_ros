"""ROS 非依存: 人力 odom で作った地図の事後の修正。

人力 odom の入力 (距離 d・回転 t) を間違えたり、入れ忘れたりしたときに、ノードごとの動きを指定し直して、
全ノードの姿勢とつながりの距離を作り直す。

  python3 -m vlm_topo_nav.maptools show <地図のフォルダ>          ノードごとの動き (回転 → 距離) を表示
  python3 -m vlm_topo_nav.maptools fix  <地図のフォルダ> <修正.json>  修正を適用 (元は graph.json.orig に残す)

修正.json: {"edits": {"<ノード番号>": {"t": 回転 [度、左 +], "d": 距離 [m]}, ...}}
  ノード k の動きは「ノード k-1 からの、回転してから進む」。書いたキー (t / d) だけを置き換え、書かなかったものは
  今の地図から割り出した値のまま。最初のノード (最小の番号) の姿勢は動かさない。
"""
import json
import math
import os
import shutil
import sys
from typing import Dict, List, Tuple

from vlm_topo_nav.graph import Pose2D, TopoGraph, odom_position
from vlm_topo_nav.handodom import apply_ops


def _wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def derive_moves(graph: TopoGraph) -> Dict[int, Dict[str, float]]:
    """番号の順に、ノード k-1 から k への動き {t: 度, d: m} を今の姿勢から割り出す。"""
    ids = sorted(graph.nodes)
    moves: Dict[int, Dict[str, float]] = {}
    for a, b in zip(ids, ids[1:]):
        pa, pb = graph.nodes[a].pose, graph.nodes[b].pose
        d = math.hypot(pb.x - pa.x, pb.y - pa.y)
        # 回転してから進む形なので、進んだ向き = 回転後の向き = ノード b の向き
        moves[b] = {'t': round(_wrap_deg(math.degrees(pb.yaw - pa.yaw)), 3), 'd': round(d, 3)}
    return moves


def apply_edits(graph: TopoGraph, edits: Dict[int, Dict[str, float]], offset: Tuple[float, float, float] = (0, 0, 0)
                ) -> List[str]:
    """edits で動きを置き換え、全ノードの姿勢・連続するノードのつながりの距離・目印の位置を作り直す。戻り値: 変更の一覧。"""
    unknown = [k for k in edits if k not in graph.nodes]
    if unknown:
        raise ValueError('ノード %s はありません' % unknown)
    moves = derive_moves(graph)
    for k, e in edits.items():
        if k not in moves:
            raise ValueError('ノード %d は最初のノードなので、動きを指定できません' % k)
        bad = set(e) - {'t', 'd'}
        if bad:
            raise ValueError('ノード %d: 使えるキーは t と d だけです (%s)' % (k, sorted(bad)))
    ids = sorted(graph.nodes)
    log: List[str] = []
    pose = graph.nodes[ids[0]].pose
    for b in ids[1:]:
        m = dict(moves[b])
        m.update({k: float(v) for k, v in edits.get(b, {}).items()})
        ops = [('t', m['t']), ('d', m['d'])]
        old = graph.nodes[b].pose
        pose = apply_ops(pose, ops)
        node = graph.nodes[b]
        node.pose = Pose2D(pose.x, pose.y, pose.yaw)
        node.hand_ops = [[k, round(v, 3)] for k, v in ops]
        if b in edits:
            log.append('node %d: t=%+.1f° d=%.2f m  (%.2f, %.2f) -> (%.2f, %.2f)'
                       % (b, m['t'], m['d'], old.x, old.y, pose.x, pose.y))
        for lm in node.landmarks:       # 目印の odom 上の位置は、ノードの姿勢から作り直す
            if lm.pos_robot is not None:
                lm.pos_odom = odom_position(node.pose, lm.pos_robot, offset)
    for e in graph.edges:               # つながりの距離は、今の姿勢から作り直す
        e.distance = round(graph.nodes[e.a].pose.distance_to(graph.nodes[e.b].pose), 3)
    return log


def fix_map(map_dir: str, spec_path: str) -> List[str]:
    path = os.path.join(map_dir, 'graph.json')
    orig = path + '.orig'
    if not os.path.exists(orig):        # 一番最初の元だけ残す (何度直しても元に戻せる)
        shutil.copy2(path, orig)
    g = TopoGraph.load(orig)            # 常に元から作り直す: 修正.json を直して何度でもやり直せる
    with open(spec_path, encoding='utf-8') as f:
        spec = json.load(f)
    edits = {int(k): v for k, v in spec.get('edits', {}).items()}
    log = apply_edits(g, edits)
    g.save(path)
    shutil.copy2(spec_path, os.path.join(map_dir, 'fix_spec.json'))
    return log


def show(map_dir: str) -> None:
    g = TopoGraph.load(os.path.join(map_dir, 'graph.json'))
    mv = derive_moves(g)
    print('ノード   x      y     向き°   前のノードから: 回転° 距離m   場所')
    for i in sorted(g.nodes):
        n = g.nodes[i]
        m = mv.get(i)
        print('%4d %7.2f %7.2f %6.0f   %s   %s' % (
            i, n.pose.x, n.pose.y, math.degrees(n.pose.yaw),
            ('%+7.1f %6.2f' % (m['t'], m['d'])) if m else '      -      -', n.place))


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if len(a) == 2 and a[0] == 'show':
        return show(a[1])
    if len(a) == 3 and a[0] == 'fix':
        for line in fix_map(a[1], a[2]):
            print(line)
        return show(a[1])
    print(__doc__)
    sys.exit(2)


if __name__ == '__main__':
    main()
