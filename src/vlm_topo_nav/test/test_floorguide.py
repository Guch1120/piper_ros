import math

import numpy as np
import pytest

from vlm_topo_nav.floorguide import floor_guide, steer_correction


def _mask(h=60, w=90, cols=(0, 90), height=40):
    m = np.zeros((h, w), dtype=bool)
    m[h - height:, cols[0]:cols[1]] = True
    return m


def test_floor_ahead_is_straight():
    g = floor_guide(_mask(cols=(20, 70)), fx=100.0)
    assert g.ok and abs(g.bearing) < 0.02 and g.ahead_frac > 0.9


def test_floor_on_left_steers_left():
    g = floor_guide(_mask(cols=(0, 40)), fx=100.0)
    assert g.ok and g.bearing > 0.1
    assert steer_correction(g) > 0


def test_floor_on_right_steers_right():
    g = floor_guide(_mask(cols=(55, 90)), fx=100.0)
    assert g.ok and g.bearing < -0.1 and steer_correction(g) < 0


def test_dead_end_no_far_floor():
    g = floor_guide(_mask(height=8), fx=100.0)          # 手前にしか床が無い (壁・段差)
    assert not g.ok and g.ahead_frac == 0.0
    assert steer_correction(g) == 0.0


def test_no_floor():
    g = floor_guide(np.zeros((60, 90), dtype=bool), fx=100.0)
    assert not g.ok and g.floor_frac == 0.0


def test_correction_is_capped_and_deadband():
    g = floor_guide(_mask(cols=(0, 20)), fx=100.0)
    assert abs(steer_correction(g, max_w=0.15)) <= 0.15
    g2 = floor_guide(_mask(cols=(20, 70)), fx=100.0)
    assert steer_correction(g2) == 0.0
    assert steer_correction(g2, camera_yaw=0.3) == pytest.approx(0.09, abs=0.01)


def test_person_blocks_columns():
    m = _mask(cols=(0, 90))
    m[:, 35:55] = False                                   # 正面に人が立っている
    m[50:, 35:55] = False
    g = floor_guide(m, fx=100.0)
    assert g.ok and g.ahead_frac < 0.5 and abs(g.bearing) > 0.2   # 左右どちらかの空きへ寄る


def test_optical_axis_yaw():
    from vlm_topo_nav.floorguide import optical_axis_yaw
    # 光学フレーム (z 前, x 右, y 下) -> base (x 前, y 左, z 上): 回転 = (0.5, -0.5, 0.5, 0.5) の並びで前を向く
    q_front = (-0.5, 0.5, -0.5, 0.5)
    assert optical_axis_yaw(*q_front) == pytest.approx(0.0, abs=1e-6)
    # それを base の z まわりに 30° 回すと、光学軸は左へ 30°
    h = math.radians(30) / 2
    qz, qw = math.sin(h), math.cos(h)
    x, y, z, w = q_front        # q = qz_rot * q_front
    q = (qw * x - qz * y, qw * y + qz * x, qw * z + qz * w, qw * w - qz * z)
    assert optical_axis_yaw(*q) == pytest.approx(math.radians(30), abs=1e-6)
    # 真下を向く: 定まらない
    assert optical_axis_yaw(0.0, 1.0, 0.0, 0.0) is None
