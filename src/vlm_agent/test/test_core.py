import math

import pytest

from vlm_agent import core

L = core.Limits()


def test_extract_json_with_fence_and_prose():
    text = 'Sure!\n```json\n{"thought": "go {up}", "skill": "move_hand", "args": {"dz": 0.02}}\n```'
    obj = core.extract_json_object(text)
    assert obj['skill'] == 'move_hand' and obj['args']['dz'] == 0.02


def test_extract_json_skips_broken_first_brace():
    obj = core.extract_json_object('{oops} then {"skill": "done", "args": {}}')
    assert obj['skill'] == 'done'


@pytest.mark.parametrize('text', ['', '   ', 'no json here', '{"unterminated": '])
def test_extract_json_errors(text):
    with pytest.raises(core.DecisionError):
        core.extract_json_object(text)


def test_move_hand_clamps_and_defaults():
    d = core.parse_decision('{"skill":"move_hand","args":{"dx":0.2,"dyaw":-40,"foo":1}}', L)
    assert d.args['dx'] == pytest.approx(L.hand_translation_m)
    assert d.args['dyaw'] == pytest.approx(-L.hand_rotation_deg)
    assert d.args['dy'] == 0.0 and d.args['droll'] == 0.0
    assert any('clamped' in w for w in d.warnings)
    assert any('foo' in w for w in d.warnings)


def test_move_hand_zero_is_rejected():
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"move_hand","args":{}}', L)


def test_number_validation():
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"move_hand","args":{"dx":"far"}}', L)
    d = core.parse_decision('{"skill":"move_hand","args":{"dx":"0.01"}}', L)
    assert d.args['dx'] == pytest.approx(0.01)


def test_gripper_and_detect():
    assert core.parse_decision('{"skill":"gripper","args":{"command":"Close"}}', L).args == \
        {'command': 'close'}
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"gripper","args":{"command":"squeeze"}}', L)
    assert core.parse_decision('{"skill":"detect","args":{"prompt":" red cup "}}', L).args == \
        {'prompt': 'red cup'}
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"detect","args":{}}', L)


def test_turn_base_clamp_and_zero():
    d = core.parse_decision('{"skill":"turn_base","args":{"degrees":-90}}', L)
    assert d.args == {'degrees': -L.base_turn_deg} and d.warnings
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"turn_base","args":{"degrees":0}}', L)


def test_drive_base_clamp_and_zero():
    d = core.parse_decision('{"skill":"drive_base","args":{"meters":1.0}}', L)
    assert d.args == {'meters': L.base_forward_m}
    d = core.parse_decision('{"skill":"drive_base","args":{"meters":-0.1,"degrees":5}}', L)
    assert d.args == {'meters': -0.1} and d.warnings   # 余計な引数は無視して警告
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"drive_base","args":{}}', L)
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"move_base","args":{"forward":0.1}}', L)


def test_terminal_and_unknown():
    d = core.parse_decision('{"thought":"cup is in hand","skill":"done"}', L)
    assert d.terminal and d.args['reason'] == 'cup is in hand'
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"teleport","args":{}}', L)
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"gripper","args":"open"}', L)


def test_action_key_alias():
    assert core.parse_decision('{"action":"gripper","args":{"command":"open"}}', L).skill == \
        'gripper'


def test_prompts_contain_limits_and_history():
    sp = core.build_system_prompt(L, 'Test robot.')
    assert 'Test robot.' in sp and '0.05' in sp and 'turn_base' in sp and 'drive_base' in sp
    up = core.build_user_prompt('pick the cup', [
        {'step': 1, 'skill': 'detect', 'args': {'prompt': 'cup'}, 'success': True,
         'message': '1 "cup" found'}], 2, 20, feedback='unknown skill "x"')
    assert 'pick the cup' in up and 'step 1: detect' in up and 'unknown skill' in up


def test_summarize_detections():
    text, data = core.summarize_detections('cup', 640, 480, [
        {'score': 0.5, 'centroid_x': 320, 'centroid_y': 240, 'bbox_w': 64, 'bbox_h': 48},
        {'score': 0.9, 'centroid_x': 0, 'centroid_y': 480, 'bbox_w': 10, 'bbox_h': 10}])
    assert data['count'] == 2 and data['objects'][0]['score'] == 0.9
    assert data['objects'][1]['x'] == 0.5 and data['objects'][1]['y'] == 0.5
    assert [o['id'] for o in data['objects']] == [1, 2]
    assert text.startswith('2 "cup" found') and '#1(' in text and '3D' not in text
    text, data = core.summarize_detections('cup', 640, 480, [
        {'score': 0.5, 'centroid_x': 320, 'centroid_y': 240, 'bbox_w': 64, 'bbox_h': 48,
         'xyz': (0.4123, -0.05, 0.1)}])
    assert data['objects'][0]['xyz'] == [0.412, -0.05, 0.1] and '3D=(0.41,-0.05,0.10)m' in text
    text, data = core.summarize_detections('cup', 640, 480, [])
    assert data['count'] == 0 and 'no "cup"' in text


def _rotate(q, v):
    qv = (v[0], v[1], v[2], 0.0)
    qc = (-q[0], -q[1], -q[2], q[3])
    r = core.quat_multiply(core.quat_multiply(q, qv), qc)
    return r[:3]


def test_relative_hand_target_translation_in_base_frame():
    q = core.quat_from_rpy(0.3, -0.2, 1.0)
    p, q2 = core.relative_hand_target((0.1, 0.2, 0.3), q, {'dx': 0.01, 'dz': -0.02})
    assert p == pytest.approx((0.11, 0.2, 0.28))
    assert q2 == pytest.approx(q)


def test_relative_hand_target_rotation_about_tool_axis():
    # 手先が base の z まわりに 90deg 向いている時、手先 x 軸まわりの roll は base の y 軸まわりになる
    q = core.quat_from_rpy(0.0, 0.0, math.pi / 2)
    _, q2 = core.relative_hand_target((0, 0, 0), q, {'droll': 90.0})
    tool_z = _rotate(q2, (0.0, 0.0, 1.0))
    assert tool_z == pytest.approx((1.0, 0.0, 0.0), abs=1e-9)


def test_yaw_and_angle_diff():
    assert core.yaw_from_quat(core.quat_from_rpy(0, 0, 0.7)) == pytest.approx(0.7)
    assert core.angle_diff(math.radians(179), math.radians(-179)) == \
        pytest.approx(math.radians(-2))


def test_ramp_speed():
    assert core.ramp_speed(1.0, 0.1, 0.03, 0.08) == 0.1
    assert core.ramp_speed(0.04, 0.1, 0.03, 0.08) == pytest.approx(0.05)
    assert core.ramp_speed(0.001, 0.1, 0.03, 0.08) == 0.03
    assert core.ramp_speed(0.0, 0.1, 0.03, 0.08) == 0.0


def test_home_and_approach_parse():
    assert core.parse_decision('{"skill":"home"}', L).args == {}
    d = core.parse_decision('{"skill":"approach","args":{"object":"#2","distance":0.5}}', L)
    assert d.args == {'object': 2, 'distance': L.approach_distance_m} and d.warnings
    assert core.parse_decision('{"skill":"approach"}', L).args == {'object': 1, 'distance': 0.05}
    assert core.parse_decision('{"skill":"approach","args":{"distance":-1}}', L).args['distance'] == 0.0
    for bad in ('{"object":0}', '{"object":"cup"}'):
        with pytest.raises(core.DecisionError):
            core.parse_decision('{"skill":"approach","args":%s}' % bad, L)


def test_deproject_and_transform():
    x, y, z = core.deproject(420, 140, 2.0, 500.0, 500.0, 320.0, 240.0)
    assert (x, y, z) == pytest.approx((0.4, -0.4, 2.0))
    # 光学フレーム (x 右, y 下, z 奥) -> base (x 前, y 左, z 上): ROS 標準の rpy(-90°, 0, -90°)
    p = core.transform_point((0.1, 0.0, 0.3), core.quat_from_rpy(-math.pi / 2, 0, -math.pi / 2),
                             (0.0, 0.0, 1.0))
    assert p == pytest.approx((1.1, 0.0, 0.3), abs=1e-9)   # カメラ正面 1 m = base の前方


def test_object_depth_uses_center_and_ignores_invalid():
    import numpy as np
    d = np.full((100, 100), 2.0)          # 背景 2 m
    d[40:60, 40:60] = 0.5                 # 物体 0.5 m
    d[50, 50] = 0.0                       # 欠損
    assert core.object_depth(d, 50, 50, 20, 20) == pytest.approx(0.5)
    assert core.object_depth(np.zeros((10, 10)), 5, 5, 4, 4) is None


def test_approach_target_along_tool_axis():
    down = core.quat_from_rpy(math.pi, 0, 0)     # link6 の +z が真下 (base の -z)
    t = core.approach_target((0.4, 0.0, 0.05), down, 0.05, 0.1358)
    assert t == pytest.approx((0.4, 0.0, 0.05 + 0.05 + 0.1358))
    fwd = core.quat_from_rpy(0, math.pi / 2, 0)  # +z が前 (base の +x)
    t = core.approach_target((0.4, 0.0, 0.2), fwd, 0.0, 0.1)
    assert t == pytest.approx((0.3, 0.0, 0.2))


def test_gripper_state_text():
    assert core.gripper_state_text('close', 0.03, 0.006)[1] is True
    text, held = core.gripper_state_text('close', 0.001, 0.006)
    assert held is False and 'nothing is held' in text
    assert core.gripper_state_text('open', 0.07, 0.006)[1] is None
    assert 'unknown' in core.gripper_state_text('close', None, 0.006)[0]


# ---------------------------------------------------------------- look
def test_look_parse_default_clamp_and_errors():
    d = core.parse_decision('{"skill":"look","args":{"direction":"Down"}}', L)
    assert d.args == {'direction': 'down', 'degrees': L.hand_rotation_deg}
    d = core.parse_decision('{"skill":"look","args":{"direction":"left","degrees":-90}}', L)
    assert d.args['degrees'] == L.hand_rotation_deg and d.warnings
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"look","args":{"direction":"behind"}}', L)


def _forward(q):
    return core.quat_rotate(q, (0.0, 0.0, 1.0))   # 光学フレームの視線 (+z)


def test_look_target_keeps_camera_and_turns_view():
    # カメラ: base の前方 (+x) を向き、画像の右 = base の -y、画像の下 = base の -z
    # (光学フレーム x右 y下 z奥 -> base: x=-y_b, y=-z_b, z=+x_b)
    cam_q = core.quat_normalize((-0.5, 0.5, -0.5, 0.5))
    assert all(abs(a - b) < 1e-9 for a, b in zip(_forward(cam_q), (1.0, 0.0, 0.0)))
    cam_p = (0.3, 0.0, 0.4)
    # 手先はカメラの 5 cm 後ろ、向きはカメラと同じとする (手先->カメラの相対姿勢は固定)
    hand_p, hand_q = (0.25, 0.0, 0.4), cam_q
    for direction, expect in (('down', (0, 0, -1)), ('up', (0, 0, 1)),
                              ('left', (0, 1, 0)), ('right', (0, -1, 0))):
        p, q = core.look_target(hand_p, hand_q, cam_p, cam_q, direction, 30.0)
        # 手先とカメラの相対姿勢は固定なので、新しいカメラ姿勢 = q (hand_q == cam_q)
        f = _forward(q)
        # 視線が指定方向へ 30 度傾く
        comp = sum(a * b for a, b in zip(f, expect))
        assert abs(comp - math.sin(math.radians(30))) < 1e-9, direction
        assert abs(f[0] - math.cos(math.radians(30))) < 1e-9, direction
        # カメラの位置 (手先から見たカメラのオフセットを新姿勢で回したもの) は動かない
        off = tuple(c - h for c, h in zip(cam_p, hand_p))  # base での手先->カメラ
        # 手先座標系でのオフセットを求めて新姿勢で戻す
        inv = (-hand_q[0], -hand_q[1], -hand_q[2], hand_q[3])
        off_local = core.quat_rotate(inv, off)
        new_cam = [p[i] + core.quat_rotate(q, off_local)[i] for i in range(3)]
        assert all(abs(a - b) < 1e-9 for a, b in zip(new_cam, cam_p)), direction


def test_catalog_mentions_look_and_base_guidance():
    cat = core.skill_catalog(L)
    assert '- look:' in cat and 'look left/right cannot turn' in cat and "out of the arm's reach" in cat


# ---------------------------------------------------------------- shift
def test_shift_parse_and_target():
    d = core.parse_decision('{"skill":"shift","args":{"direction":"Forward"}}', L)
    assert d.args == {'direction': 'forward', 'meters': L.hand_translation_m}
    d = core.parse_decision('{"skill":"shift","args":{"direction":"left","meters":0.5}}', L)
    assert d.args['meters'] == L.hand_translation_m and d.warnings
    with pytest.raises(core.DecisionError):
        core.parse_decision('{"skill":"shift","args":{"direction":"diagonal"}}', L)
    q = core.quat_normalize((0.1, 0.2, 0.3, 0.9))
    p, q2 = core.shift_target((0.2, 0.0, 0.3), q, 'right', 0.04)
    assert p == (0.2, -0.04, 0.3) and q2 == q
    p, _ = core.shift_target((0.2, 0.0, 0.3), q, 'up', 0.04)
    assert abs(p[2] - 0.34) < 1e-12


def test_early_fail_rejected_until_min_steps():
    # step は fail 自身を含む。それまでに動いた手数 (step - 1) が min_steps 未満なら拒否
    assert core.early_fail_feedback(1, 5) is not None
    msg = core.early_fail_feedback(5, 5)
    assert msg is not None and '4 step' in msg and 'look' in msg
    assert core.early_fail_feedback(6, 5) is None
    assert core.early_fail_feedback(1, 0) is None    # 0 = 無効


# ---------------------------------------------------------------- forward_clearance (drive_base 前方確認)
def test_forward_clearance_nearest_obstacle_in_corridor():
    import numpy as np
    wall = np.array([[0.60, y, z] for y in np.linspace(-0.2, 0.2, 10) for z in np.linspace(0.0, 0.4, 10)])
    c = core.forward_clearance(wall, front_x=0.15, half_width=0.25, z_lo=-0.25, z_hi=1.2, min_points=20)
    assert c == pytest.approx(0.45)


def test_forward_clearance_ignores_floor_sides_self_and_noise():
    import numpy as np
    floor = np.array([[x, 0.0, -0.30] for x in np.linspace(0.3, 2.0, 100)])        # 床
    side = np.array([[0.4, 0.6, 0.1]] * 50)                                        # 車体の幅の外
    body = np.array([[0.10, 0.0, 0.1]] * 50)                                       # 前端より後ろ (自分)
    noise = np.array([[0.3, 0.0, 0.1]] * 5)                                        # 数点だけのノイズ
    pts = np.vstack([floor, side, body, noise])
    assert core.forward_clearance(pts, 0.15, 0.25, -0.25, 1.2, min_points=20) is None


def test_depth_to_points_and_transform_roundtrip():
    import numpy as np
    depth = np.full((4, 4), 2.0)
    pts = core.depth_to_points(depth, fx=1.0, fy=1.0, cx=1.5, cy=1.5, stride=1)
    assert pts.shape == (16, 3)
    assert np.allclose(pts[:, 2], 2.0)
    # 光学フレーム (z 奥) -> base (x 前): z 軸を x 軸へ向ける回転 (y まわり +90°) と平行移動
    q = core.quat_from_axis_angle((0.0, 1.0, 0.0), math.pi / 2)
    out = core.transform_points((0.1, 0.0, 0.3), q, [[0.0, 0.0, 2.0]])
    assert np.allclose(out[0], [2.1, 0.0, 0.3])


# ---------------------------------------------------------------- repeat_feedback (同じ行動の繰り返し防止)
def _h(step, skill, args, ok, msg=''):
    return {'step': step, 'skill': skill, 'args': args, 'success': ok, 'message': msg}


def test_repeat_after_success_of_idempotent_skill_is_blocked_and_suggests_done():
    hist = [_h(1, 'home', {}, True, 'arm is at the home pose')]
    fb = core.repeat_feedback(hist, 'home', {})
    assert fb and 'done' in fb


def test_repeat_after_failure_is_blocked():
    hist = [_h(1, 'approach', {'object': 1, 'distance': 0.1}, False, 'the latest detection is too old')]
    fb = core.repeat_feedback(hist, 'approach', {'object': 1, 'distance': 0.1})
    assert fb and 'FAILED' in fb and 'too old' in fb


def test_different_args_or_skill_is_allowed():
    hist = [_h(1, 'approach', {'object': 1, 'distance': 0.1}, True)]
    assert core.repeat_feedback(hist, 'approach', {'object': 1, 'distance': 0.05}) is None
    assert core.repeat_feedback(hist, 'detect', {'prompt': 'bottle'}) is None
    assert core.repeat_feedback([], 'home', {}) is None


def test_incremental_skill_allowed_until_max_same():
    a = {'direction': 'forward', 'meters': 0.05}
    hist = [_h(1, 'shift', a, True)]
    assert core.repeat_feedback(hist, 'shift', a, max_same=3) is None
    hist.append(_h(2, 'shift', a, True))
    assert core.repeat_feedback(hist, 'shift', a, max_same=3) is None
    hist.append(_h(3, 'shift', a, True))
    assert core.repeat_feedback(hist, 'shift', a, max_same=3) is not None


# ---------------------------------------------------------------- 台車移動後の detect し直し
def test_predict_after_forward_drive():
    od0, od1 = (0.0, 0.0, 0.0), (0.2, 0.0, 0.0)
    p = core.predict_after_base_motion((0.82, -0.02, 0.07), od0, od1)
    assert p == pytest.approx((0.62, -0.02, 0.07))


def test_predict_after_turn_left_object_moves_right():
    od0, od1 = (1.0, 2.0, 0.3), (1.0, 2.0, 0.3 + math.pi / 2)
    p = core.predict_after_base_motion((1.0, 0.0, 0.0), od0, od1)
    assert p == pytest.approx((0.0, -1.0, 0.0), abs=1e-9)


def test_base_moved_and_nearest_object():
    assert not core.base_moved((0, 0, 0), (0.005, 0, 0.001))
    assert core.base_moved((0, 0, 0), (0.2, 0, 0))
    assert core.base_moved((0, 0, 0), (0, 0, math.radians(5)))
    assert not core.base_moved(None, (0, 0, 0))
    objs = [{'xyz': (1.0, 0.5, 0.0)}, {'score': 0.9}, {'xyz': (0.6, 0.0, 0.05)}]
    assert core.nearest_object(objs, (0.62, -0.02, 0.07), 0.2) == 3
    assert core.nearest_object(objs, (2.0, 2.0, 0.0), 0.2) is None
