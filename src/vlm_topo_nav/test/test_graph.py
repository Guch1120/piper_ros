import math

import pytest

from vlm_topo_nav import labeling, scanfeat
from vlm_topo_nav.graph import (Landmark, Pose2D, StillDetector, TopoGraph, angle_diff,
                                capture_decision, capture_trigger, odom_position, yaw_from_quat)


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
    place, desc, names, signs = labeling.parse_label(reply, 6)
    assert place == 'Hallway' and desc == 'A long corridor.'
    assert names == ['door', 'fire extinguisher', 'shelf'] and signs == []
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


def test_parse_signs():
    reply = ('{"place": "lab entrance", "objects": ["door"], '
             '"signs": ["ロボット工学研究室", "none", "EXIT", "EXIT", " 3F "]}')
    assert labeling.parse_label(reply, 6)[3] == ['ロボット工学研究室', 'EXIT', '3F']
    assert labeling.parse_signs('Unreadable.') == []
    assert labeling.parse_signs([{'text': 'B101'}]) == ['B101']
    assert 'signs' in labeling.build_label_prompt(6)


def test_record_visit_counts_and_roundtrip(tmp_path):
    g = _line_graph()
    n = g.nodes[2]
    n.landmarks = [Landmark(name='door'), Landmark(name='shelf')]
    n.signs = ['EXIT']
    n.scan = {'free': {'front': 1.2}, 'openings': [], 'ranges': {'values': [1.0, None]}}
    g.record_visit(2, Pose2D(2.1, 0.0, 0.1), ['door'], ['shelf'], {'free': {}, 'openings': []})
    g.record_visit(2, Pose2D(2.0, 0.1, 0.0), ['door', 'shelf'], [])
    assert [(lm.seen, lm.missed) for lm in n.landmarks] == [(3, 0), (2, 1)]
    assert len(n.visits) == 2 and n.visits[0]['missed'] == ['shelf']
    assert g.record_visit(99, Pose2D(), [], []) is None
    path = str(tmp_path / 'graph.json')
    g.save(path)
    h = TopoGraph.load(path)
    assert h.to_dict() == g.to_dict() and h.find_by_name('exit') == [2]


def test_load_version1_graph():
    old = {'version': 1, 'frame': 'odom', 'nodes': [
        {'id': 0, 'pose': {'x': 0, 'y': 0, 'yaw': 0}, 'place': 'hall',
         'landmarks': [{'name': 'door', 'score': 0.5}]}], 'edges': []}
    g = TopoGraph.from_dict(old)
    assert g.nodes[0].signs == [] and g.nodes[0].scan is None and g.nodes[0].landmarks[0].seen == 1


def _corridor_scan():
    """前方 240° (-120..120°、1° 刻み) の URG。左右 1 m に壁の廊下で、左 90° に幅 1 m の開口部。"""
    angles = [math.radians(a) for a in range(-120, 121)]
    rs = []
    for a in angles:
        s = abs(math.sin(a))
        r = 1.0 / s if s > 1e-3 else float('inf')
        r = min(r, 8.0 / max(abs(math.cos(a)), 1e-3))     # 前は 8 m 先で行き止まり
        deg = math.degrees(a)
        if 63 <= deg <= 117:                                # 左の開口部 (奥は 4 m)
            r = 4.0
        rs.append(r)
    return rs


def test_scan_summary_corridor():
    rs = _corridor_scan()
    s = scanfeat.scan_summary(rs, math.radians(-120), math.radians(1), 0.02, 30.0)
    f = s['free']
    assert f['left'] is not None and f['right'] == pytest.approx(1.0, abs=0.05)
    assert f['front'] > 5.0 and f['back'] is None          # 後ろは視野外
    lefts = [o for o in s['openings'] if 60 < o['bearing_deg'] < 120]
    assert len(lefts) == 1 and lefts[0]['width_m'] == pytest.approx(1.0, abs=0.15)
    assert any(abs(o['bearing_deg']) < 30 for o in s['openings'])   # 前方も抜けている
    assert len(s['ranges']['values']) == 121 and s['ranges']['step_deg'] == pytest.approx(2.0)
    # LiDAR を逆向きに付けたとき: 左右が入れ替わる
    s2 = scanfeat.scan_summary(rs, math.radians(-120), math.radians(1), 0.02, 30.0,
                               yaw_offset=math.pi)
    assert s2['free']['back'] is not None and s2['free']['front'] is None


def test_clean_ranges():
    assert scanfeat.clean_ranges([float('nan'), float('inf'), 0.01, 1.5, 40.0], 0.02, 30.0) == \
        [None, 30.0, None, 1.5, 30.0]
    # min_valid_range で機体支柱などの極近距離点を除外
    assert scanfeat.clean_ranges([0.10, 0.24, 0.25, 1.0], 0.02, 30.0, min_valid_range=0.25) == \
        [None, None, 0.25, 1.0]


def test_capture_trigger_yaw_and_structure():
    g = _line_graph()  # N0..N3 はすべて yaw=0.0
    last = Pose2D(3.0, 0.0, 0.0)
    # 同じ場所 (N1) に逆向き (180°) で戻ってきた場合: revisit_yaw_rad 指定なら別視点 ('new')
    assert capture_trigger(g, Pose2D(1.1, 0.0, math.pi), last, 1.0, 0.6,
                           revisit_yaw_rad=math.radians(60.0)) == ('new', None, 'distance')
    # 同じ向き (20° 差) なら revisit
    assert capture_trigger(g, Pose2D(1.1, 0.0, math.radians(20.0)), last, 1.0, 0.6,
                           revisit_yaw_rad=math.radians(60.0)) == ('revisit', 1, 'distance')
    # 距離未満でも 45° 以上曲がって min_yaw_move_dist 以上動けば 'turn' (直前ノード N3 は誤再訪除外)
    assert capture_trigger(g, Pose2D(3.4, 0.0, math.radians(50.0)), last, 2.0, 0.6,
                           revisit_yaw_rad=math.radians(60.0),
                           yaw_spacing_rad=math.radians(45.0),
                           min_yaw_move_dist=0.3, current_id=3) == ('new', None, 'turn')
    # 移動距離が min_yaw_move_dist 未満ならその場旋回として発火しない
    assert capture_trigger(g, Pose2D(3.1, 0.0, math.radians(50.0)), last, 2.0, 0.6,
                           yaw_spacing_rad=math.radians(45.0),
                           min_yaw_move_dist=0.3) == ('none', None, '')
    # LiDAR 構造変化トリガ
    assert capture_trigger(g, Pose2D(4.2, 0.0, 0.0), last, 5.0, 0.6,
                           scan_changed=True, min_scan_move_dist=1.0) == ('new', None, 'structure')


def test_edge_motion_and_undo(tmp_path):
    g = TopoGraph()
    g.add_node(Pose2D(0.0, 0.0, 0.0), place='start')
    g.add_node(Pose2D(2.0, 1.0, math.pi / 2), place='corner')
    e = g.connect(0, 1, path_length=2.85, delta_yaw=1.57)
    assert e.path_length == pytest.approx(2.85) and e.delta_yaw == pytest.approx(1.57)
    assert angle_diff(math.radians(-170), math.radians(170)) == pytest.approx(math.radians(20))
    path = str(tmp_path / 'v3.json')
    g.save(path)
    h = TopoGraph.load(path)
    assert h.edges[0].path_length == pytest.approx(2.85)
    removed, fallback = h.remove_last_node()
    assert removed.id == 1 and fallback == 0 and len(h.nodes) == 1 and len(h.edges) == 0


def test_scan_self_occlusion_gap_and_structure_change():
    rs = _corridor_scan()
    # 左の開口部 (+90° 付近) に機体支柱 (0.10 m) が 2 本映り込んだケース
    rs_occ = list(rs)
    rs_occ[120 + 90] = 0.10
    rs_occ[120 + 91] = 0.11
    # min_valid_range なしだと左が 0.10 m になり開口部も分裂する
    s_bad = scanfeat.scan_summary(rs_occ, math.radians(-120), math.radians(1), 0.02, 30.0,
                                  min_valid_range=0.0, open_max_gap=0)
    assert s_bad['free']['left'] == pytest.approx(0.10, abs=0.02)
    # min_valid_range=0.25 と max_gap=2 で支柱を除去して開口部を復元
    s_ok = scanfeat.scan_summary(rs_occ, math.radians(-120), math.radians(1), 0.02, 30.0,
                                 min_valid_range=0.25, open_max_gap=2)
    assert s_ok['free']['left'] > 3.5
    lefts = [o for o in s_ok['openings'] if 60 < o['bearing_deg'] < 120]
    assert len(lefts) == 1 and lefts[0]['width_m'] == pytest.approx(1.0, abs=0.15)
    # 構造変化の検出 (開口部の数や空きが大きく変化)
    s_closed = {'free': {'front': 6.0, 'left': 1.0, 'right': 1.0}, 'openings': [{'bearing_deg': 0.0}]}
    assert scanfeat.scan_structure_changed(s_closed, s_ok)
    assert not scanfeat.scan_structure_changed(s_ok, s_ok)


def test_labeling_outdoor_ignore_and_multi_floor():
    reply = '{"place": "outdoor plaza", "objects": ["building", "pavement", "bench", "stairs", "sky"]}'
    _, _, names, _ = labeling.parse_label(reply, 6)
    assert names == ['bench', 'stairs']
    # YAML 側から custom ignore を渡した場合
    _, _, custom_names, _ = labeling.parse_label(reply, 6, ignore=('sky',))
    assert 'building' in custom_names and 'sky' not in custom_names
    frames = [[{'prompt': 'pavement', 'score': 0.8, 'area': 5000}]]
    assert labeling.floor_ratio(frames, ['floor', 'pavement'], 100, 100) == pytest.approx(0.5)


def test_dynamic_gate_prompt_area_ratio():
    objs = [
        {'prompt': 'person', 'score': 0.8, 'area': 1000, 'pos': [2.0, 0.0, 0.5]},
        {'prompt': 'person', 'score': 0.6, 'area': 500, 'pos': [1.2, 0.5, 0.5]},
        {'prompt': 'person', 'score': 0.1, 'area': 4000, 'pos': [0.5, 0.0, 0.5]},  # スコア不足で除外
        {'prompt': 'door', 'score': 0.9, 'area': 3000, 'pos': [0.8, 0.0, 0.5]},    # 対象外プロンプト
    ]
    assert labeling.prompt_area_ratio(objs, ['person'], 100, 100, min_score=0.3) == pytest.approx(0.15)
    assert labeling.prompt_area_ratio(objs, ['cart'], 100, 100, min_score=0.3) == 0.0
    assert labeling.prompt_area_ratio(objs, ['person'], 0, 0, min_score=0.3) == 0.0
    # 3D 水平距離の最小値 (1.2, 0.5 -> 1.3m)
    assert labeling.min_prompt_distance(objs, ['person'], min_score=0.3) == pytest.approx(1.3)
    assert labeling.min_prompt_distance(objs, ['cart'], min_score=0.3) is None


def test_aggregate_prefers_confirmed():
    frames = [
        [{'prompt': 'door', 'score': 0.95, 'pos': [1.0, 0.0, 0.5], 'confirmed': False}],
        [{'prompt': 'door', 'score': 0.70, 'pos': [1.5, 0.1, 0.5], 'confirmed': True}],
    ]
    agg = labeling.aggregate_detections(frames, ['door'], min_score=0.3)
    assert agg['door']['confirmed'] is True
    assert agg['door']['pos'] == [1.5, 0.1, 0.5]
