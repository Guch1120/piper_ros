import math

import pytest

from vlm_topo_nav.graph import Landmark, Pose2D, TopoGraph
from vlm_topo_nav.handodom import apply_ops
from vlm_topo_nav.maptools import apply_edits, derive_moves


def _g():
    """0 -(0)- 1 -(5)- 2, 2 から左 45° で 4 m -> 3。node 1 は距離の入れ忘れで 0 のまま。"""
    g = TopoGraph()
    pose = Pose2D(0, 0, 0)
    for ops in ([], [('d', 0.0)], [('d', 5.0)], [('t', 45.0), ('d', 4.0)]):
        pose = apply_ops(pose, ops)
        g.add_node(Pose2D(pose.x, pose.y, pose.yaw))
    for i in range(3):
        g.connect(i, i + 1)
    return g


def test_derive_moves():
    mv = derive_moves(_g())
    assert mv[1] == {'t': 0.0, 'd': 0.0} and mv[2]['d'] == 5.0
    assert mv[3]['t'] == pytest.approx(45.0) and mv[3]['d'] == pytest.approx(4.0)


def test_fix_forgotten_distance_shifts_following_nodes():
    g = _g()
    apply_edits(g, {1: {'d': 5.0}})
    assert g.nodes[1].pose.x == pytest.approx(5.0)
    assert g.nodes[2].pose.x == pytest.approx(10.0)             # 後ろのノードもずれる
    assert g.edge(0, 1).distance == pytest.approx(5.0)
    assert g.nodes[3].pose.x == pytest.approx(10 + 4 * math.cos(math.radians(45)))


def test_fix_reversed_turn():
    g = _g()
    apply_edits(g, {3: {'t': -45.0}})
    assert g.nodes[3].pose.y == pytest.approx(-4 * math.sin(math.radians(45)))
    assert g.nodes[3].pose.yaw == pytest.approx(-math.radians(45))
    assert g.nodes[3].hand_ops == [['t', -45.0], ['d', 4.0]]


def test_turn_then_straight_changes_later_heading():
    g = _g()
    g.add_node(Pose2D(g.nodes[3].pose.x + 3 * math.cos(g.nodes[3].pose.yaw),
                      g.nodes[3].pose.y + 3 * math.sin(g.nodes[3].pose.yaw), g.nodes[3].pose.yaw))
    g.connect(3, 4)
    apply_edits(g, {3: {'t': -45.0}})
    assert g.nodes[4].pose.yaw == pytest.approx(-math.radians(45))   # 後ろの直進も、新しい向きで進む


def test_landmark_position_follows_node():
    g = _g()
    g.nodes[2].landmarks = [Landmark(name='door', pos_robot=[2.0, 0.0, 0.5], pos_odom=[7.0, 0.0])]
    apply_edits(g, {1: {'d': 5.0}})
    assert g.nodes[2].landmarks[0].pos_odom == pytest.approx([12.0, 0.0])


def test_bad_edits_rejected():
    with pytest.raises(ValueError):
        apply_edits(_g(), {9: {'d': 1}})
    with pytest.raises(ValueError):
        apply_edits(_g(), {0: {'d': 1}})
    with pytest.raises(ValueError):
        apply_edits(_g(), {1: {'x': 1}})
