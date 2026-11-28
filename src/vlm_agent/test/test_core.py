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
