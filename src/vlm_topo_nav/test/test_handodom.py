import math

import pytest

from vlm_topo_nav.graph import Pose2D
from vlm_topo_nav.handodom import apply_ops, parse_line


def test_distance_records():
    ops, cap, hint, err = parse_line('d 5')
    assert ops == [('d', 5.0)] and cap and hint == '' and err == ''


def test_turn_then_distance_with_hint():
    ops, cap, hint, err = parse_line('t 90 d 5 lab entrance')
    assert ops == [('t', 90.0), ('d', 5.0)] and cap and hint == 'lab entrance'


def test_turn_only_does_not_record():
    ops, cap, hint, err = parse_line('t -90')
    assert ops == [('t', -90.0)] and not cap


def test_plain_text_is_hint():
    assert parse_line('') == ([], True, '', '')
    ops, cap, hint, err = parse_line('door at the end')      # 先頭が d でも t でもない
    assert ops == [] and cap and hint == 'door at the end'
    ops, cap, hint, err = parse_line('doorway')               # d で始まる単語はヒント
    assert ops == [] and hint == 'doorway' and err == ''


def test_units_and_compact_forms():
    assert parse_line('d5m')[0] == [('d', 5.0)]
    assert parse_line('d 4.5 t 30deg')[0] == [('d', 4.5), ('t', 30.0)]
    assert parse_line('D -2')[0] == [('d', -2.0)]


def test_too_large_is_rejected():
    assert parse_line('d 500')[3]
    assert parse_line('t 720')[3]


def test_apply_ops_order():
    p = apply_ops(Pose2D(0, 0, 0), [('d', 5.0), ('t', 90.0), ('d', 3.0)])
    assert (p.x, p.y) == pytest.approx((5.0, 3.0))
    assert p.yaw == pytest.approx(math.pi / 2)
    q = apply_ops(Pose2D(0, 0, 0), [('t', 90.0), ('d', 5.0)])
    assert (q.x, q.y) == pytest.approx((0.0, 5.0), abs=1e-9)


def test_yaw_wraps():
    p = apply_ops(Pose2D(0, 0, 0), [('t', 270.0)])
    assert p.yaw == pytest.approx(-math.pi / 2)
