import importlib.util
import math
import os

spec = importlib.util.spec_from_file_location(
    'imu_check', os.path.join(os.path.dirname(__file__), '..', 'tools', 'imu_check.py'))
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)


def test_unwrapper_across_pi():
    u = ic.Unwrapper()
    total = 0.0
    for k in range(0, 200):                      # 1 回転 + α を 0.05 rad ずつ
        total = u.update(ic.norm_angle(0.05 * k))
    assert abs(total - 0.05 * 199) < 1e-9


def test_gyro_integrator_skips_gaps():
    g = ic.GyroIntegrator(max_gap=0.5)
    g.update(0.0, 1.0); g.update(0.1, 1.0); g.update(5.0, 1.0)   # 途切れた区間は積分しない
    assert abs(g.total - 0.1) < 1e-9


def test_static_summary_good_and_moved():
    rates = [math.radians(0.01)] * 100
    r = ic.summarize_static(300, math.radians(1.5), rates, math.radians(1.0), 0.0, 100)
    assert not r['moved'] and '良好' in r['verdict'] and abs(r['odom_deg_per_min'] - 0.3) < 1e-9
    r = ic.summarize_static(300, math.radians(60), rates, math.radians(60), 0.0, 100)
    assert '大きい' in r['verdict']
    r = ic.summarize_static(300, 0.0, [0.5] * 10, 0.0, 0.0, 100)
    assert r['moved']


def test_rotation_summary():
    r = ic.summarize_rotation(1.0, math.radians(-362), math.radians(-362.5))
    assert abs(r['expected_deg'] + 360) < 1e-9 and r['odom_follows_gyro']
    assert abs(r['odom_error_pct'] - 100 * (-362 + 360) / 360) < 1e-6
    r = ic.summarize_rotation(1.0, math.radians(300), math.radians(358))
    assert not r['odom_follows_gyro']


def test_return_summary_folds_full_turns():
    # 2 回転して戻ったときの向きの残りは 360° の整数倍を除いた分
    r = ic.summarize_return(120.0, math.radians(720 + 3), (0.0, 0.0), (0.1, 0.0))
    assert abs(r['yaw_residual_deg'] - 3.0) < 1e-6 and abs(r['deg_per_min'] - 1.5) < 1e-6
    assert abs(r['return_error_m'] - 0.1) < 1e-9
    r = ic.summarize_return(60.0, math.radians(-358), None, None)
    assert abs(r['yaw_residual_deg'] - 2.0) < 1e-6 and r['return_error_m'] is None
