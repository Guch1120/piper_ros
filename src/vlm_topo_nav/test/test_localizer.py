import pytest

from vlm_topo_nav.graph import Landmark, Pose2D, TopoGraph
from vlm_topo_nav.localizer import Localizer


def _graph():
    """0 -- 1 -- 2 -- 3 を 3 m おきに一直線。ノードごとに違う目印、1 と 3 には同じ名前 (door) もある。"""
    g = TopoGraph()
    names = [['desk'], ['door', 'plant'], ['shelf'], ['door', 'sofa']]
    for i, ns in enumerate(names):
        n = g.add_node(Pose2D(3.0 * i, 0.0, 0.0))
        n.landmarks = [Landmark(name=x, pos_odom=[3.0 * i + 1, 0.0]) for x in ns]
    for i in range(3):
        g.connect(i, i + 1)
    return g


def test_odom_prior_picks_nearest():
    loc = Localizer(_graph())
    loc.reset(Pose2D(0.1, 0.0, 0.0))
    assert loc.estimate().node == 0


def test_landmarks_disambiguate_same_name():
    loc = Localizer(_graph())
    loc.reset(Pose2D(4.5, 0.0, 0.0))         # odom では 1 と 2 の中間 (どちらとも言えない)
    est = loc.observe(['shelf'], ['door'])
    assert est.node == 2 and est.confident
    loc2 = Localizer(_graph())
    loc2.reset(Pose2D(4.5, 0.0, 0.0))
    assert loc2.observe(['door', 'plant'], ['shelf']).node == 1


def test_odom_drift_is_recovered_by_landmarks():
    """滑って odom が 3 m 手前を指している。目印は 3 に着いたと言う → 3 を選び、遠いのに離れた odom を信用しすぎない。"""
    loc = Localizer(_graph())
    loc.reset(Pose2D(0.0, 0.0, 0.0))
    loc.travelled = 100.0                     # 長く走って、odom を信用できない
    loc.move(Pose2D(6.0, 0.0, 0.0))           # odom では 2 の付近
    est = loc.observe(['door', 'sofa'], ['plant', 'shelf'])
    assert est.node == 3


def test_lost_when_nothing_matches():
    loc = Localizer(_graph())
    loc.reset(Pose2D(0.0, 0.0, 0.0))
    loc.travelled = 200.0                     # 長く走って、odom は当てにならない
    loc.move(Pose2D(4.5, 0.0, 0.0))
    est = loc.observe(['elephant'], [])       # どのノードにもない目印しか見えない
    assert est.lost and not est.confident


def test_correction_from_deltas():
    loc = Localizer(_graph())
    loc.reset(Pose2D(3.0, 0.0, 0.0))
    est = loc.observe(['door', 'plant'], [], {'door': [0.4, -0.1, 0.41], 'plant': [0.5, -0.1, 0.51]})
    assert est.node == 1 and est.confident
    assert est.correction == pytest.approx((-0.45, 0.1), abs=0.01)
    loc.apply_correction(est.correction)
    assert loc.corrected(Pose2D(3.0, 0.0, 0.0)).x == pytest.approx(2.55, abs=0.01)


def test_small_delta_no_correction():
    loc = Localizer(_graph())
    loc.reset(Pose2D(3.0, 0.0, 0.0))
    est = loc.observe(['door', 'plant'], [], {'door': [0.05, 0.0, 0.05]})
    assert est.correction is None


def test_missed_landmark_lowers_reliability():
    g = _graph()
    for lm in g.nodes[1].landmarks:
        lm.missed = 9                         # door は 9 回見えなかった → 見えなくても node 1 を否定しない
    loc = Localizer(g)
    loc.reset(Pose2D(3.0, 0.0, 0.0))
    est = loc.observe([], ['door', 'plant'])
    assert est.node == 1


def _scan(front, left, right, openings=()):
    return {'free': {'front': front, 'left': left, 'right': right, 'back': None},
            'openings': [{'bearing_deg': b, 'span_deg': 40, 'width_m': 1.5, 'depth_m': 4} for b in openings]}


def _scan_graph():
    g = _graph()
    g.nodes[0].scan = _scan(6.0, 1.0, 1.0)                # 狭い廊下
    g.nodes[1].scan = _scan(6.0, 4.0, 1.0, [90])          # 左に開口部
    g.nodes[2].scan = _scan(1.5, 3.0, 3.0)                # 広間の突き当たり
    g.nodes[3].scan = _scan(6.0, 1.0, 1.0)                # 0 と同じ廊下
    return g


def test_scan_shape_picks_node_without_landmarks():
    loc = Localizer(_scan_graph())
    loc.reset(Pose2D(4.5, 0.0, 0.0))                       # odom では 1 と 2 の中間
    est = loc.observe([], [], scan=_scan(6.0, 4.2, 0.9, [85]))
    assert est.node == 1


def test_scan_alone_does_not_kill_node_when_person_blocks_front():
    loc = Localizer(_scan_graph())
    loc.reset(Pose2D(0.0, 0.0, 0.0))
    est = loc.observe([], [], scan=_scan(0.8, 1.0, 1.0))   # 人が前に立っている (前だけ違う)
    assert est.node == 0


def test_scan_ignored_without_data():
    from vlm_topo_nav.localizer import scan_likelihood, LocalizerParams
    assert scan_likelihood(None, _scan(1, 1, 1), LocalizerParams()) == 1.0
    assert scan_likelihood(_scan(1, 1, 1), None, LocalizerParams()) == 1.0


def test_clear_evidence_reestimates_from_scratch():
    loc = Localizer(_graph())
    loc.reset(Pose2D(3.0, 0.0, 0.0))
    loc.observe(['shelf'], ['door', 'plant'])            # 誤った観測 (node 2 のはず)
    assert loc.estimate().node == 2
    loc.clear_evidence()
    loc.move(Pose2D(3.0, 0.0, 0.0))
    est = loc.observe(['door', 'plant'], ['shelf'])
    assert est.node == 1


# ---------------------------------------------------------------- RouteFilter
def _line(n, names_fn, spacing=5.0):
    g = TopoGraph()
    for i in range(n):
        node = g.add_node(Pose2D(spacing * i, 0.0, 0.0))
        node.landmarks = [Landmark(name=x) for x in names_fn(i)]
    for i in range(n - 1):
        g.connect(i, i + 1)
    return g


def test_name_weights_downweight_common_names():
    from vlm_topo_nav.localizer import name_weights
    g = _line(10, lambda i: ['building'] + (['cone'] if i == 4 else []))
    w = name_weights(g)
    assert w['cone'] > 0.5 > w['building']


def test_route_filter_follows_distinct_landmarks():
    from vlm_topo_nav.localizer import RouteFilter
    g = _line(8, lambda i: ['lm%d' % i])
    rf = RouteFilter(g, list(range(8)))
    rf.reset(0.0, 1.0)
    for i in range(1, 8):
        rf.move(5.0)
        est = rf.observe(['lm%d' % i], [])
    assert est.node == 7 and est.confident and est.rate == pytest.approx(1.0, abs=0.1)


def test_route_filter_estimates_slip_and_true_node():
    """odom は 5 m ずつ進むが、実体は 4.5 m ずつ (率 0.9)。目印が区別できれば、実体のノードと率が分かる。"""
    from vlm_topo_nav.localizer import RouteFilter
    g = _line(20, lambda i: ['lm%d' % i])
    rf = RouteFilter(g, list(range(20)))
    rf.reset(0.0, 1.0)
    s_true = 0.0
    for k in range(1, 15):
        rf.move(5.0)
        s_true += 4.5
        j = round(s_true / 5.0)
        est = rf.observe(['lm%d' % j], [])
    assert est.node == j and est.confident
    assert est.rate == pytest.approx(0.9, abs=0.08)


def test_route_filter_is_not_confidently_wrong_when_all_nodes_look_alike():
    from vlm_topo_nav.localizer import RouteFilter
    g = _line(12, lambda i: ['building', 'steps'])           # どこも同じ景色
    rf = RouteFilter(g, list(range(12)))
    rf.reset(0.0, 1.0)
    for i in range(1, 12):
        rf.move(5.0 * 0.85)                                   # 滑って、実体は手前
        est = rf.observe(['building', 'steps'], [])
    assert not est.confident                                  # 区別できないので、確信しない
    assert est.spread > 2.0


def test_route_filter_anchor_resolves_after_alias():
    """似た景色が続いても、1 つだけ目立つ目印 (cone) があれば、そこで位置が決まる。"""
    from vlm_topo_nav.localizer import RouteFilter
    g = _line(14, lambda i: ['building'] + (['cone'] if i == 9 else []))
    rf = RouteFilter(g, list(range(14)))
    rf.reset(0.0, 1.0)
    s_true = 0.0
    for k in range(1, 12):
        rf.move(5.0)
        s_true += 4.5
        j = min(13, round(s_true / 5.0))
        est = rf.observe(['building'] + (['cone'] if j == 9 else []), [] if j == 9 else ['cone'])
    assert est.confident and abs(est.node - j) <= 1
