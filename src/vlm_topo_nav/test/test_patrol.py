import math

import pytest

from vlm_topo_nav.graph import Landmark, Pose2D, TopoGraph
from vlm_topo_nav import patrol_core as pc


def _scan(front_dist=None, n=241, fov=240.0, yaw_offset=0.0, side=None):
    """URG の模擬: 0° が前 (または後ろ)、視野 240°、2.5 m 先は壁。front_dist に物を置く。"""
    amin = -math.radians(fov) / 2
    inc = math.radians(fov) / (n - 1)
    rs = []
    for i in range(n):
        a = amin + i * inc + yaw_offset                   # ロボット基準
        r = 4.0
        if front_dist is not None and abs(math.degrees(pc.norm_angle(a))) < 20:
            r = front_dist / max(math.cos(pc.norm_angle(a)), 0.1)
        rs.append(r)
    return rs, amin, inc


def test_guard_front_mount():
    g = pc.ForwardGuard(stop_dist=0.45, slow_dist=1.0, half_width=0.25)
    rs, amin, inc = _scan(None)
    r = g.evaluate(rs, amin, inc, 0.02, 5.6)
    assert r.covered and not r.blocked and r.speed_factor == 1.0 and r.min_dist is None
    rs, amin, inc = _scan(0.4)
    r = g.evaluate(rs, amin, inc, 0.02, 5.6)
    assert r.blocked and r.min_dist == pytest.approx(0.4, abs=0.02)
    rs, amin, inc = _scan(0.95)
    r = g.evaluate(rs, amin, inc, 0.02, 5.6)
    assert not r.blocked and r.speed_factor == pytest.approx(0.5, abs=0.05)
    assert pc.guarded_speed(0.5, r, 0.15) == pytest.approx(0.25, abs=0.03)
    assert pc.guarded_speed(0.5, pc.GuardResult(blocked=True), 0.15) == 0.0
    assert pc.guarded_speed(0.2, r, 0.15) <= 0.2


def test_guard_side_obstacle_ignored():
    g = pc.ForwardGuard(half_width=0.25)
    rs, amin, inc = _scan(None)
    # 真横 (90° 付近) の近い物は進行方向の帯に入らない
    for i in range(len(rs)):
        a = math.degrees(amin + i * inc)
        if 70 < a < 110:
            rs[i] = 0.3
    assert not g.evaluate(rs, amin, inc, 0.02, 5.6).blocked


def test_guard_rear_mount_yaw_offset():
    # URG が後ろ向き (視野 240°): 0° がロボットの後ろ。前方 ±60° は視野の外 -> covered=False
    g = pc.ForwardGuard(yaw_offset=math.pi)
    rs, amin, inc = _scan(None, yaw_offset=math.pi)
    assert not g.evaluate(rs, amin, inc, 0.02, 5.6).covered
    # 視野 270° でも、後ろ向きだと前方 ±45° が死角 (走ってはいけない)
    rs, amin, inc = _scan(None, n=271, fov=270.0, yaw_offset=math.pi)
    assert not g.evaluate(rs, amin, inc, 0.02, 5.6).covered
    # 全周 (360°) なら前方も見える
    rs, amin, inc = _scan(None, n=361, fov=360.0, yaw_offset=math.pi)
    assert g.evaluate(rs, amin, inc, 0.02, 5.6).covered
    # 前向きに付けているのに yaw_offset=π のままだと、前方が見えていない
    g2 = pc.ForwardGuard(yaw_offset=math.pi)
    rs, amin, inc = _scan(None)
    assert not g2.evaluate(rs, amin, inc, 0.02, 5.6).covered


def test_follow_cmd():
    p = Pose2D(0, 0, 0)
    v, w, d, e = pc.follow_cmd(p, (5, 0), 0.5, False)
    assert v == pytest.approx(0.5) and w == pytest.approx(0) and d == pytest.approx(5)
    v, w, d, e = pc.follow_cmd(p, (0, 3), 0.5, False)      # 真横: その場で左回り
    assert v == 0 and w > 0
    v, w, d, e = pc.follow_cmd(Pose2D(0, 0, math.pi), (1, 0), 0.5, False)   # 逆向き
    assert v == 0 and abs(w) >= 0.25
    v, w, d, e = pc.follow_cmd(p, (0.3, 0), 0.5, True)      # 手前で減速
    assert v == pytest.approx(0.24) and v < 0.5
    v, w, d, e = pc.follow_cmd(p, (0.05, 0), 0.5, True)
    assert v == pytest.approx(0.1)                           # 最低速度
    v, w, d, e = pc.follow_cmd(p, (5, 1), 0.5, False)        # 少し左: 左へ曲がりながら
    assert v > 0 and w > 0


def test_passed_node():
    prev, node = (0.0, 0.0), (1.0, 0.0)
    assert pc.passed_node(Pose2D(1.2, 0.6, 0), node, prev)
    assert not pc.passed_node(Pose2D(0.5, 0.6, 0), node, prev)
    assert not pc.passed_node(Pose2D(2.5, 0.0, 0), node, prev)   # 遠い


def test_own_cmd_tracker():
    t = pc.OwnCmdTracker(window=0.5)
    t.sent_cmd(0.5, 0.1, 10.0)
    assert t.is_own(0.5, 0.1, 10.05)
    assert not t.is_own(0.0, 0.0, 10.1)           # keyop のスペース (0 を 1 回)
    assert not t.is_own(0.05, 0.0, 10.1)
    t.sent_cmd(0.0, 0.0, 10.2)
    assert t.is_own(0.0, 0.0, 10.25)
    assert not t.is_own(0.5, 0.1, 11.0)           # 古い記録は捨てる


def _line_graph(n=6, step=1.0):
    g = TopoGraph()
    for i in range(n):
        g.add_node(Pose2D(i * step, 0.0, 0.0), place='p%d' % i)
    for i in range(n - 1):
        g.connect(i, i + 1)
    g.nodes[2].landmarks.append(Landmark(name='door', pos_odom=[2.0, 1.0]))
    g.nodes[4].place = 'kitchen'
    return g


def test_resolve_subgoals():
    g = _line_graph()
    assert pc.resolve_subgoals(g, ['2', '5'], 0) == ([2, 5], '')
    assert pc.resolve_subgoals(g, ['kitchen', 'door'], 0) == ([4, 2], '')
    assert pc.resolve_subgoals(g, ['9'], 0)[1]
    assert pc.resolve_subgoals(g, ['nothing'], 0)[1]
    assert pc.parse_tokens('3, 10 22') == ['3', '10', '22']


def test_build_route():
    g = _line_graph()
    route, err = pc.build_route(g, Pose2D(-0.2, 0.0, 0), [3, 1])
    assert not err
    assert route == [(0, False), (1, False), (2, False), (3, True), (2, False), (1, True)]
    # 0 と 1 の間にいて、1 に近い -> 0 は省く
    route, err = pc.build_route(g, Pose2D(0.7, 0.0, 0), [3])
    assert [r[0] for r in route] == [1, 2, 3] and route[-1][1]
    # 遠すぎる (odom の原点が違う)
    route, err = pc.build_route(g, Pose2D(50.0, 0.0, 0), [3], max_start_dist=2.0)
    assert not route and 'odom' in err
    # つながっていない
    g.add_node(Pose2D(30.0, 30.0, 0))
    assert pc.build_route(g, Pose2D(0, 0, 0), [6])[1]
    # 既にそのノードにいる
    route, err = pc.build_route(g, Pose2D(2.0, 0.0, 0), [2])
    assert route == [(2, True)]


def test_evaluate_landmarks():
    g = _line_graph()
    node = g.nodes[2]
    node.landmarks.append(Landmark(name='fire extinguisher'))
    pose = Pose2D(2.0, 0.0, math.pi / 2)    # 左 (+y) を向いている
    frames = [(pose, [{'prompt': 'door', 'score': 0.8, 'pos': [1.0, 0.0, 0.4]}])]
    r = pc.evaluate_landmarks(node, frames)
    assert r['seen'] == ['door'] and r['not_seen'] == ['fire extinguisher']
    assert r['deltas']['door'] == [0.0, 0.0, 0.0]           # (2, 0) + 前 1 m = (2, 1)
    r = pc.evaluate_landmarks(node, [(pose, [{'prompt': 'door', 'score': 0.1, 'pos': None}])])
    assert r['seen'] == [] and set(r['not_seen']) == {'door', 'fire extinguisher'}
    r = pc.evaluate_landmarks(node, [])
    assert r['unknown'] == ['door', 'fire extinguisher'] and r['not_seen'] == []


def test_pose_buffer_interpolates_capture_time():
    b = pc.PoseBuffer(horizon=5.0, max_gap=1.0)
    for i in range(11):                               # 0.5 m/s で 1 秒、10 Hz
        b.add(100.0 + 0.1 * i, Pose2D(0.05 * i, 0.0, 0.0))
    p = b.at(100.55)                                  # 撮影は 0.45 秒前
    assert p.x == pytest.approx(0.275, abs=1e-6)
    assert b.at(99.5) is not None and b.at(99.5).x == 0.0     # 範囲の外でも max_gap 以内なら端の値
    assert b.at(98.0) is None and b.at(105.0) is None         # 離れすぎなら使わない


def test_pose_buffer_yaw_wraps_and_drops_old():
    b = pc.PoseBuffer(horizon=1.0)
    b.add(0.0, Pose2D(0, 0, math.radians(170)))
    b.add(1.0, Pose2D(0, 0, math.radians(-170)))
    assert abs(math.degrees(abs(b.at(0.5).yaw))) == pytest.approx(180.0, abs=1e-6)
    b.add(5.0, Pose2D(1, 0, 0))
    assert len(b.buf) == 1
