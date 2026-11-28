import math

import pytest

from vlm_topo_nav import labeling
from vlm_topo_nav.graph import (Landmark, Pose2D, StillDetector, TopoGraph, capture_decision,
                                odom_position, yaw_from_quat)


def _line_graph():
    g = TopoGraph()
    for i in range(4):
        g.add_node(Pose2D(float(i), 0.0, 0.0), place='p%d' % i)
    for i in range(3):
        g.connect(i, i + 1)
    return g


def test_connect_dedups_and_counts():
    g = _line_graph()
    assert len(g.edges) == 3
    e = g.connect(1, 0)
    assert len(g.edges) == 3 and e.count == 2 and e.distance == pytest.approx(1.0)
    assert g.connect(2, 2) is None
    assert g.neighbors(1) == [0, 2]


def test_shortest_path_prefers_short_edges():
    g = _line_graph()
    far = g.add_node(Pose2D(1.5, 5.0, 0.0))
    g.connect(0, far.id)
    g.connect(far.id, 3)
    assert g.shortest_path(0, 3) == [0, 1, 2, 3]
    lone = g.add_node(Pose2D(9.0, 9.0, 0.0))
    assert g.shortest_path(0, lone.id) is None
    assert g.shortest_path(2, 2) == [2]


def test_save_load_roundtrip(tmp_path):
    g = _line_graph()
    g.nodes[1].landmarks.append(Landmark(name='door', score=0.9, pos_robot=[1.0, 0.0, 0.2],
                                         pos_odom=[2.0, 0.0]))
    g.nodes[1].floor_ratio = 0.3
    path = str(tmp_path / 'm' / 'graph.json')
    g.save(path)
    h = TopoGraph.load(path)
    assert h.to_dict() == g.to_dict()
    assert h.nodes[1].landmarks[0].name == 'door'
    assert h.find_by_name('DOOR') == [1]


def test_capture_decision():
    g = _line_graph()
    last = Pose2D(3.0, 0.0, 0.0)
    assert capture_decision(g, Pose2D(3.5, 0.0, 0.0), last, 1.0, 0.6) == ('none', None)
    assert capture_decision(g, Pose2D(4.2, 0.0, 0.0), last, 1.0, 0.6) == ('new', None)
    # 1 m 以上動いたが、既存ノード 1 の近く -> 新しく作らない
    assert capture_decision(g, Pose2D(1.2, 0.1, 0.0), last, 1.0, 0.6) == ('revisit', 1)
    # 最初の 1 つ
    assert capture_decision(TopoGraph(), Pose2D(), None, 1.0, 0.6) == ('new', None)


def test_still_detector():
    s = StillDetector(0.02, 0.05, 0.5)
    assert not s.update(0.0, 0.0, 10.0)
    assert not s.update(0.01, 0.0, 10.3)
    assert s.update(0.0, 0.01, 10.6)
    assert not s.update(0.2, 0.0, 10.7)      # 動いたらやり直し
    assert not s.update(0.0, 0.0, 10.8)


def test_odom_position_and_yaw():
    pose = Pose2D(1.0, 2.0, math.pi / 2)     # 左 (+y) を向いている
    assert odom_position(pose, [1.0, 0.0, 0.3]) == pytest.approx([1.0, 3.0])
    assert odom_position(pose, [1.0, 0.0, 0.3], (0.1, 0.0, 0.0)) == pytest.approx([1.0, 3.1])
    assert odom_position(pose, None) is None
    q = (0.0, 0.0, math.sin(0.3), math.cos(0.3))
    assert yaw_from_quat(*q) == pytest.approx(0.6)


def test_parse_label():
    reply = ('Sure!\n```json\n{"place": "Hallway", "description": "A long corridor.", '
             '"objects": ["a door", "Person", "fire extinguisher", "door", "floor", "shelf"]}\n```')
    place, desc, names = labeling.parse_label(reply, 6)
    assert place == 'Hallway' and desc == 'A long corridor.'
    assert names == ['door', 'fire extinguisher', 'shelf']
    assert labeling.parse_label('{"place": "lab", "objects": "desk, chair"}', 1)[2] == ['desk']
    with pytest.raises(labeling.LabelError):
        labeling.parse_label('I cannot see anything', 6)
    with pytest.raises(labeling.LabelError):
        labeling.parse_label('{"foo": 1}', 6)


def test_aggregate_and_floor():
    frames = [
        [{'prompt': 'door', 'score': 0.5, 'pos': None, 'centroid': [10, 20], 'area': 100},
         {'prompt': 'floor', 'score': 0.9, 'pos': [1, 0, 0], 'area': 3000}],
        [{'prompt': 'door', 'score': 0.4, 'pos': [2.0, 0.1, 0.5], 'centroid': [11, 20],
          'area': 120},
         {'prompt': 'door', 'score': 0.35, 'pos': None, 'area': 50},
         {'prompt': 'desk', 'score': 0.1, 'pos': None, 'area': 50},
         {'prompt': 'floor', 'score': 0.9, 'pos': None, 'area': 4000}],
    ]
    agg = labeling.aggregate_detections(frames, ['door', 'desk', 'floor'], min_score=0.3)
    assert agg['door']['pos'] == [2.0, 0.1, 0.5]     # 3D 付きを優先
    assert agg['door']['count'] == 2
    assert 'desk' not in agg                          # スコアが低い
    assert labeling.floor_ratio(frames, 'floor', 100, 100) == pytest.approx(0.4)
    assert labeling.floor_ratio(frames, 'floor', 0, 0) is None
