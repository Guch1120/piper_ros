from vlm_topo_nav.goalseek import GoalSeek, extended_target


def obj(area, score=0.8, prompt='door'):
    return {'prompt': prompt, 'score': score, 'area': area}


def test_reaches_after_consecutive_hits():
    g = GoalSeek('door', area_frac=0.1, hits=3)
    img = 1000.0
    assert not g.observe([obj(50)], img, 1.0).reached
    assert not g.observe([obj(150)], img, 1.0).reached
    assert g.state.near
    g.observe([obj(150)], img, 1.0)
    assert g.observe([obj(150)], img, 1.0).reached


def test_ignores_early_progress_and_other_names_and_low_score():
    g = GoalSeek('door', area_frac=0.1, hits=1, min_progress=0.6)
    assert not g.observe([obj(900)], 1000.0, 0.3).reached
    assert not g.observe([obj(900, prompt='window')], 1000.0, 1.0).reached
    assert not g.observe([obj(900, score=0.1)], 1000.0, 1.0).reached
    assert g.observe([obj(900)], 1000.0, 0.7).reached


def test_miss_tolerance_then_reset():
    g = GoalSeek('door', area_frac=0.1, hits=3, miss_tolerance=2)
    g.observe([obj(200)], 1000.0, 1.0)
    g.observe([obj(200)], 1000.0, 1.0)
    g.observe([], 1000.0, 1.0)
    g.observe([], 1000.0, 1.0)
    assert g.state.hits == 2           # 2 回の取りこぼしは許す
    g.observe([], 1000.0, 1.0)
    assert g.state.hits == 0


def test_extended_target():
    assert extended_target([(0, 0)], (3, 4), 0.0, 5.0) == (6.0, 8.0)
    # 同じ位置のノードは飛ばして、離れた前のノードから向きを取る
    assert extended_target([(3, 4), (0, 0)], (3, 4), 0.0, 5.0) == (6.0, 8.0)
    # 前のノードが無い / 全部同じ位置なら yaw
    x, y = extended_target([(3, 4)], (3, 4), 0.0, 5.0)
    assert (round(x, 6), round(y, 6)) == (8.0, 4.0)
