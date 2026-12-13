#!/usr/bin/env python3
"""Kobuki のジャイロ (IMU) の確認。静止したときのずれ (3 分) と、回転したときの角度の合い方を測る。

地図取りの前に、Kobuki の向き (use_imu_heading: true にしたあとの odom の向き) がどれだけ信用できるかを見る。
kobuki_ros_interfaces (ブザー) が要るので、Kobuki のコンテナ (oit-kobuki-ws-ros2) で動かす。
ホストから: bash docker/scripts/kobuki-imu-check.bash

  s [秒]      静止のずれ。既定 180 秒。ロボットに触らず、周りの人も揺らさないこと
  r [回転数]  回転。既定 1 回転。ロボットを手で、床の目印 (テープなど) に合わせて回し、元の向きに戻ったら Enter
  m           移動して戻る。好きな経路を手で押す・keyop で走って、出発点の位置と向きに戻したら Enter
              (動いたときの向きのずれを見る。静止のずれは、ファームウェアが固定していて 0 になることがある)
  q           終了
ブザー: 開始 = 上がる音、終了 = 下がる音、静止中は 1 分ごとに短い音、異常 (動いた) は警告音。
"""
import math
import statistics
import sys
import threading
import time

RED, GREEN, YELLOW, CYAN = '41;97', '42;30', '43;30', '46;30'


def banner(color, text):
    return '\033[%sm %s \033[0m' % (color, text)


def norm_angle(a):
    return math.atan2(math.sin(a), math.cos(a))


def yaw_from_quat(x, y, z, w):
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


class Unwrapper:
    """±π で折り返す向きを、連続した角度 [rad] にする。"""

    def __init__(self):
        self.prev = None
        self.total = 0.0

    def update(self, yaw):
        if self.prev is not None:
            self.total += norm_angle(yaw - self.prev)
        self.prev = yaw
        return self.total


class GyroIntegrator:
    """角速度 z [rad/s] を時刻付きで積分する。時間が大きく飛んだ区間 (途切れ) は積分しない。"""

    def __init__(self, max_gap=0.5):
        self.t = None
        self.total = 0.0
        self.max_gap = max_gap
        self.rates = []

    def update(self, t, wz):
        if self.t is not None and 0.0 < t - self.t <= self.max_gap:
            self.total += wz * (t - self.t)
        self.t = t
        self.rates.append(wz)
        return self.total


def summarize_static(duration, odom_yaw_total, gyro_rates, gyro_total, odom_move, rate_hz):
    """静止の結果を、数値と判定文にする。角度は度。"""
    mins = max(duration / 60.0, 1e-9)
    mean = statistics.fmean(gyro_rates) if gyro_rates else 0.0
    sd = statistics.pstdev(gyro_rates) if len(gyro_rates) > 1 else 0.0
    drift_odom = math.degrees(odom_yaw_total) / mins
    drift_gyro = math.degrees(gyro_total) / mins
    moved = odom_move > 0.02 or max((abs(r) for r in gyro_rates), default=0.0) > 0.1
    worst = abs(drift_odom)      # 判定は odom の向きで。生のジャイロの偏りは、ファームウェアが補償していて参考値
    if moved:
        verdict = '動いた可能性があります (位置 %.3f m、最大角速度 %.1f°/s)。やり直してください' % (
            odom_move, math.degrees(max(abs(r) for r in gyro_rates)))
    elif worst <= 1.0:
        verdict = '良好 (目安: 1°/分以下)'
    elif worst <= 3.0:
        verdict = '要注意 (1〜3°/分)。長い走行では向きがずれる。床や景色で補正する前提にする'
    else:
        verdict = '大きい (3°/分超)。設定 (use_imu_heading) や起動直後の静止を確認'
    return {'duration': duration, 'odom_deg_per_min': drift_odom, 'gyro_deg_per_min': drift_gyro,
            'gyro_bias_deg_s': math.degrees(mean), 'gyro_noise_deg_s': math.degrees(sd),
            'odom_move_m': odom_move, 'rate_hz': rate_hz, 'moved': moved, 'verdict': verdict}


def summarize_return(duration, odom_yaw_total, xy_start, xy_end):
    """出発点に戻した試験。向きは 360° の整数倍だけ回っていてよいので、(-180, 180] に畳んだ残りがずれ。"""
    resid = math.degrees(norm_angle(odom_yaw_total))
    mins = max(duration / 60.0, 1e-9)
    back = math.hypot(xy_end[0] - xy_start[0], xy_end[1] - xy_start[1]) if xy_start and xy_end else None
    return {'duration': duration, 'yaw_residual_deg': resid, 'deg_per_min': resid / mins, 'return_error_m': back,
            'turned_deg': math.degrees(odom_yaw_total)}


def summarize_rotation(expected_turns, odom_total, gyro_total):
    """回転の結果。expected_turns は回転数 (正)。向きは実測の符号に合わせる。"""
    sign = 1.0 if (odom_total if abs(odom_total) >= abs(gyro_total) else gyro_total) >= 0 else -1.0
    expected = sign * expected_turns * 360.0
    od, gy = math.degrees(odom_total), math.degrees(gyro_total)
    r = {'expected_deg': expected, 'odom_deg': od, 'gyro_deg': gy,
         'odom_error_pct': 100.0 * (od - expected) / abs(expected) if expected else 0.0,
         'gyro_error_pct': 100.0 * (gy - expected) / abs(expected) if expected else 0.0,
         'odom_vs_gyro_deg': od - gy}
    follows = abs(od - gy) <= max(2.0, 0.01 * abs(expected))
    r['odom_follows_gyro'] = follows
    r['note'] = ('odom の向きはジャイロに追従しています (use_imu_heading が有効に見える)' if follows else
                 'odom とジャイロが %.1f° ずれています。odom は車輪から計算された向きの可能性 '
                 '(use_imu_heading が false?)。ジャイロの誤差は %.1f%%' % (od - gy, r['gyro_error_pct']))
    return r


def run():
    import rclpy
    from kobuki_ros_interfaces.msg import Sound
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Imu
    RAW = '/sensors/imu_data_raw'     # /sensors/imu_data の角速度は 0 固定。生値の方に実際の値が出る

    class Check(Node):
        def __init__(self):
            super().__init__('vlm_topo_imu_check')
            self.odom_u, self.gyro_i = Unwrapper(), GyroIntegrator()
            self.xy = None
            self.recording = False
            self.odom_n = self.imu_n = 0
            self.last_odom = self.last_imu = 0.0
            self.xy0 = None
            self.bias = 0.0                # 生のジャイロの偏り [rad/s]。静止のあいだの平均で引く
            self.recent = __import__('collections').deque(maxlen=200)
            self.create_subscription(Odometry, '/odom', self._odom, 50)
            self.create_subscription(Imu, RAW, self._imu, qos_profile_sensor_data)
            self.sound = self.create_publisher(Sound, '/commands/sound', 10)

        def beep(self, v):
            self.sound.publish(Sound(value=v))

        def _odom(self, m):
            q = m.pose.pose.orientation
            self.yaw_total = self.odom_u.update(yaw_from_quat(q.x, q.y, q.z, q.w))
            self.xy = (m.pose.pose.position.x, m.pose.pose.position.y)
            self.odom_n += 1
            self.last_odom = time.monotonic()

        def _imu(self, m):
            t = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
            wz = m.angular_velocity.z
            self.recent.append((time.monotonic(), wz))
            self.gyro_i.update(t if t > 0 else time.monotonic(), wz - self.bias)
            self.imu_n += 1
            self.last_imu = time.monotonic()

        def snapshot(self):
            return (self.odom_u.total, self.gyro_i.total, self.xy, len(self.gyro_i.rates))

        def still_mean(self, secs=2.0):
            now = time.monotonic()
            v = [w for t, w in self.recent if now - t <= secs]
            return statistics.fmean(v) if v else 0.0

        def alive(self):
            now = time.monotonic()
            return now - self.last_odom < 1.0 and now - self.last_imu < 1.0

    rclpy.init()
    node = Check()
    executor = rclpy.executors.SingleThreadedExecutor()
    executor.add_node(node)
    spin = threading.Thread(target=executor.spin, daemon=True)
    spin.start()
    print(__doc__)
    time.sleep(1.5)
    if not node.alive():
        print(banner(YELLOW, '! /odom か /sensors/imu_data が届いていません。Kobuki のドライバは起動していますか?'))
    while True:
        try:
            line = input('\nimu> ').strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        cmd, *args = line.split()
        if cmd == 'q':
            break
        if cmd == 's':
            secs = float(args[0]) if args else 180.0
            if not node.alive():
                print(banner(YELLOW, '! /odom か /sensors/imu_data が届いていません'))
                continue
            print(banner(RED, '■ 静止の計測を始めます (%.0f 秒)。ロボットに触らないでください' % secs))
            node.beep(Sound.CLEANINGSTART)
            node.gyro_i.rates.clear()
            o0, g0, xy0, _ = node.snapshot()
            n0 = node.imu_n
            t0 = time.monotonic()
            last_min = 0
            try:
                while time.monotonic() - t0 < secs:
                    time.sleep(0.5)
                    el = time.monotonic() - t0
                    if int(el // 60) > last_min:
                        last_min = int(el // 60)
                        node.beep(Sound.BUTTON)
                    if int(el * 2) % 20 == 0:
                        o, g, xy, _ = node.snapshot()
                        print('  %3.0f / %.0f 秒  odom の向き %+.2f°  ジャイロ積分 %+.2f°' % (
                            el, secs, math.degrees(o - o0), math.degrees(g - g0)), flush=True)
            except KeyboardInterrupt:
                print('中断しました')
                continue
            o1, g1, xy1, _ = node.snapshot()
            dt = time.monotonic() - t0
            move = math.hypot(xy1[0] - xy0[0], xy1[1] - xy0[1]) if xy0 and xy1 else 0.0
            hz = (node.imu_n - n0) / max(dt, 1e-6)
            res = summarize_static(dt, o1 - o0, list(node.gyro_i.rates), g1 - g0, move, hz)
            node.beep(Sound.CLEANINGEND if not res['moved'] else Sound.ERROR)
            print(banner(GREEN if not res['moved'] else YELLOW, '▶ 終了。ロボットを動かして大丈夫です'))
            print('  odom の向きのずれ     %+.2f °/分' % res['odom_deg_per_min'])
            print('  [参考] 生のジャイロの偏り  %+.2f °/分相当 (バイアス %+.4f °/s、雑音 %.4f °/s)' % (
                res['gyro_deg_per_min'], res['gyro_bias_deg_s'], res['gyro_noise_deg_s']))
            print('  判定: ' + res['verdict'])
            node.bias = math.radians(res['gyro_bias_deg_s'])
            if abs(res['odom_deg_per_min']) < 0.01 and abs(res['gyro_bias_deg_s']) > 0.05:
                print(banner(YELLOW, '! odom の向きは静止中ほぼ動いていませんが、ジャイロの生値には %+.2f °/s の偏りがあります' % res['gyro_bias_deg_s']))
                print('    ファームウェアが静止中の向きを固定・補償している可能性があります。静止のずれだけでは信用できないので、'
                      '動いたときの試験 (r と m) を必ずやってください')
        elif cmd == 'm':
            if not node.alive():
                print(banner(YELLOW, '! /odom か /sensors/imu_data_raw が届いていません'))
                continue
            print(banner(CYAN, '↦ 移動して戻る試験: 出発点の位置と向きに印 (テープ) を付けて、そこに置いて Enter'))
            input()
            o0, g0, xy0, _ = node.snapshot()
            t0 = time.monotonic()
            node.beep(Sound.CLEANINGSTART)
            print(banner(RED, '■ 開始。好きな経路で動かし (2〜3 分、できれば数回曲がる)、出発点の位置と向きに戻したら Enter'))
            input()
            o1, g1, xy1, _ = node.snapshot()
            node.beep(Sound.CLEANINGEND)
            res = summarize_return(time.monotonic() - t0, o1 - o0, xy0, xy1)
            print(banner(GREEN, '▶ 終了'))
            print('  実際に回った角度 %+.0f° のうち、元の向きに戻ったはずなのに残った差: %+.2f° (%.2f °/分)' % (
                res['turned_deg'], res['yaw_residual_deg'], res['deg_per_min']))
            if res['return_error_m'] is not None:
                print('  odom 上の位置の戻り誤差: %.2f m (実際に印に戻したので 0 に近いほどよい。車輪の滑りの目安)' % res['return_error_m'])
            print('  (向きの差は、動いたときのジャイロ/向きのずれ。1°/分以下なら良好、3°/分を超えるなら床や景色で補正する前提に)')
        elif cmd == 'r':
            turns = float(args[0]) if args else 1.0
            if not node.alive():
                print(banner(YELLOW, '! /odom か /sensors/imu_data が届いていません'))
                continue
            print(banner(CYAN, '↻ 回転の計測: ロボットの向きを床の目印に合わせてから、Enter で開始'))
            input()
            node.bias = node.still_mean(2.0)        # 止まっている直前 2 秒のジャイロの偏り。回転中の積分から引く
            o0, g0, _, _ = node.snapshot()
            node.beep(Sound.CLEANINGSTART)
            print(banner(RED, '■ 開始。手でゆっくり %.1f 回転させ、元の向き (目印) に合わせたら Enter' % turns))
            stop = threading.Event()

            def show():
                while not stop.is_set():
                    o, g, _, _ = node.snapshot()
                    print('\r  odom %+8.1f°   ジャイロ積分 %+8.1f°   ' % (math.degrees(o - o0), math.degrees(g - g0)),
                          end='', flush=True)
                    time.sleep(0.2)
            th = threading.Thread(target=show, daemon=True)
            th.start()
            input()
            stop.set()
            th.join()
            o1, g1, _, _ = node.snapshot()
            node.beep(Sound.CLEANINGEND)
            res = summarize_rotation(turns, o1 - o0, g1 - g0)
            print('\n' + banner(GREEN, '▶ 終了'))
            print('  期待 %+.0f°   odom %+.1f° (誤差 %+.2f%%)   ジャイロ積分 %+.1f° (誤差 %+.2f%%)' % (
                res['expected_deg'], res['odom_deg'], res['odom_error_pct'], res['gyro_deg'], res['gyro_error_pct']))
            print('  ' + res['note'])
        else:
            print('s [秒] / r [回転数] / m / q')
    executor.shutdown()
    spin.join(2.0)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    run()
