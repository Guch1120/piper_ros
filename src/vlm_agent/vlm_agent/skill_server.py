#!/usr/bin/env python3
"""下位層: プリミティブ動作を1つずつ実行する action server。

/vlm_agent/execute_skill (vlm_agent_interfaces/action/ExecuteSkill)
  move_hand  {dx,dy,dz [m, base_link], droll,dpitch,dyaw [deg, 手先軸]}
             -> MoveIt compute_cartesian_path + execute_trajectory (直線補間)
  gripper    {command: open|close}  -> MoveGroup (gripper グループの joint7)
  detect     {prompt}  -> /object_name に送り /sam3/object_list (SAM3+YOLOE) を待つ
  turn_base  {degrees}  -> その場回転 \  /odom を見ながら /commands/velocity (Kobuki)
  drive_base {meters}   -> 直進       /  (差動二輪なので横移動は turn_base + drive_base)

1 度に実行するのは 1 goal だけ。上限値のクランプは上位層 (core.parse_decision) と
ここ (同じ Limits) の両方で行う。
"""
import json
import math
import signal
import threading
import time

import rclpy
from action_msgs.msg import GoalStatus
from builtin_interfaces.msg import Duration
from geometry_msgs.msg import Pose, Twist
from moveit_msgs.action import ExecuteTrajectory, MoveGroup
from moveit_msgs.msg import Constraints, JointConstraint, MoveItErrorCodes
from moveit_msgs.srv import GetCartesianPath
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener

from sam3_bridge.msg import Sam3ObjectArray
from vlm_agent_interfaces.action import ExecuteSkill

from vlm_agent import core


class Cancelled(Exception):
    pass


class SkillServer(Node):
    def __init__(self):
        super().__init__('vlm_skill_server')
        defaults = {
            # 上限 (上位層と同じ値にする)
            'limits.hand_translation_m': 0.05,
            'limits.hand_rotation_deg': 15.0,
            'limits.base_forward_m': 0.30,
            'limits.base_turn_deg': 45.0,
            # MoveIt
            'arm_group': 'arm',
            'ee_link': 'link6',
            'base_frame': 'base_link',
            'cartesian_service': '/compute_cartesian_path',
            'execute_action': '/execute_trajectory',
            'move_group_action': '/move_action',
            'cartesian_max_step': 0.005,
            'cartesian_min_fraction': 0.95,
            'avoid_collisions': True,
            'hand_speed_scale': 0.2,       # cartesian 軌道の時間を 1/scale 倍に引き伸ばす
            'gripper_group': 'gripper',
            'gripper_joint': 'joint7',
            'gripper_open': 0.07,
            'gripper_close': 0.0,
            'gripper_speed_scale': 0.5,
            'moveit_timeout': 30.0,
            # SAM3 / YOLOE
            'object_name_topic': '/object_name',
            'object_list_topic': '/sam3/object_list',
            'detect_frames': 3,            # prompt 一致フレームをこの枚数見て最多検出のものを返す
            'detect_timeout': 10.0,
            # Kobuki
            'cmd_vel_topic': '/commands/velocity',
            'odom_topic': '/odom',
            'base_linear_speed': 0.10,     # m/s
            'base_angular_speed': 0.40,    # rad/s
            'base_min_linear_speed': 0.03,
            'base_min_angular_speed': 0.15,
            'base_slow_zone_m': 0.08,
            'base_slow_zone_rad': 0.30,
            # 残りがこれ以下で停止 (大きくすると毎回その分だけ手前で止まる)
            'base_linear_tolerance': 0.003,
            'base_angular_tolerance_deg': 0.5,
            'odom_stale_sec': 0.5,
            'control_rate': 20.0,
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        self.p = lambda k: self.get_parameter(k).value
        self.limits = core.Limits(
            hand_translation_m=float(self.p('limits.hand_translation_m')),
            hand_rotation_deg=float(self.p('limits.hand_rotation_deg')),
            base_forward_m=float(self.p('limits.base_forward_m')),
            base_turn_deg=float(self.p('limits.base_turn_deg')))

        self.cb = ReentrantCallbackGroup()
        self.busy = threading.Lock()
        self.shutdown_event = threading.Event()   # Ctrl-C: 実行中のスキルを即中断する

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.cartesian_cli = self.create_client(
            GetCartesianPath, str(self.p('cartesian_service')), callback_group=self.cb)
        self.execute_cli = ActionClient(self, ExecuteTrajectory, str(self.p('execute_action')),
                                        callback_group=self.cb)
        self.move_group_cli = ActionClient(self, MoveGroup, str(self.p('move_group_action')),
                                           callback_group=self.cb)

        self.object_name_pub = self.create_publisher(String, str(self.p('object_name_topic')), 1)
        self.det_lock = threading.Lock()
        self.det_frames = []
        self.det_waiting = None   # (prompt, t_request)
        self.create_subscription(Sam3ObjectArray, str(self.p('object_list_topic')),
                                 self._on_objects, 5, callback_group=self.cb)

        self.cmd_pub = self.create_publisher(Twist, str(self.p('cmd_vel_topic')), 10)
        self.odom_lock = threading.Lock()
        self.odom = None          # (x, y, yaw, monotonic receive time)
        self.create_subscription(Odometry, str(self.p('odom_topic')), self._on_odom, 10,
                                 callback_group=self.cb)

        self.server = ActionServer(
            self, ExecuteSkill, '/vlm_agent/execute_skill',
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _g: CancelResponse.ACCEPT,
            callback_group=self.cb)
        self.get_logger().info('skill server ready: /vlm_agent/execute_skill '
                               '(move_hand, gripper, detect, turn_base, drive_base)')

    # ------------------------------------------------------------ action
    def _on_goal(self, goal):
        if self.busy.locked():
            self.get_logger().warning('reject %s: another skill is running' % goal.skill)
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _execute(self, goal_handle):
        req = goal_handle.request
        result = ExecuteSkill.Result()
        with self.busy:
            t0 = time.monotonic()
            try:
                args = core.parse_args_json(req.args_json)
                # 上位層を経由しない直接呼び出しにも同じ検証・クランプを掛ける
                dec = core.parse_decision(json.dumps({'skill': req.skill, 'args': args}),
                                          self.limits)
                if dec.terminal:
                    raise ValueError('done/fail are handled by the agent, not the skill server')
                self._feedback(goal_handle, 'start %s %s' % (dec.skill, json.dumps(dec.args)))
                handler = getattr(self, '_skill_' + dec.skill)
                ok, message, data = handler(goal_handle, dec.args)
                if dec.warnings:
                    message += ' (' + '; '.join(dec.warnings) + ')'
            except Cancelled:
                ok, message, data = False, 'cancelled', {}
            except Exception as e:  # noqa: BLE001 - 失敗も結果として上位層に返す
                ok, message, data = False, '%s: %s' % (type(e).__name__, e), {}
            result.success = bool(ok)
            result.message = message
            result.result_json = json.dumps(data, ensure_ascii=False)
            self.get_logger().info('%s %s -> %s: %s (%.1fs)' % (
                req.skill, req.args_json, 'ok' if ok else 'FAILED', message,
                time.monotonic() - t0))
            if message == 'cancelled' and goal_handle.is_cancel_requested:
                goal_handle.canceled()
            elif ok:
                goal_handle.succeed()
            else:
                goal_handle.abort()
            return result

    def _feedback(self, goal_handle, text):
        fb = ExecuteSkill.Feedback()
        fb.status = text
        goal_handle.publish_feedback(fb)

    def _check_cancel(self, goal_handle):
        if goal_handle.is_cancel_requested or self.shutdown_event.is_set():
            raise Cancelled()

    # ------------------------------------------------------------ 待ち合わせ
    def _wait_future(self, future, timeout, goal_handle=None, on_cancel=None):
        ev = threading.Event()
        future.add_done_callback(lambda _f: ev.set())
        deadline = time.monotonic() + timeout
        while not ev.wait(0.05):
            if goal_handle is not None and (goal_handle.is_cancel_requested or
                                            self.shutdown_event.is_set()):
                if on_cancel is not None:
                    on_cancel()
                raise Cancelled()
            if time.monotonic() > deadline:
                raise TimeoutError('timed out after %.0fs' % timeout)
        return future.result()

    def _run_action(self, client, goal, goal_handle, timeout):
        if not client.wait_for_server(timeout_sec=2.0):
            raise RuntimeError('action server not available')
        gh = self._wait_future(client.send_goal_async(goal), 5.0, goal_handle)
        if not gh.accepted:
            raise RuntimeError('goal rejected by MoveIt')
        res = self._wait_future(gh.get_result_async(), timeout, goal_handle,
                                on_cancel=gh.cancel_goal_async)
        if res.status != GoalStatus.STATUS_SUCCEEDED and res.result.error_code.val == 0:
            raise RuntimeError('MoveIt goal ended with status %d' % res.status)
        return res.result

    # ------------------------------------------------------------ move_hand
    def _skill_move_hand(self, goal_handle, args):
        base, ee = str(self.p('base_frame')), str(self.p('ee_link'))
        try:
            tf = self.tf_buffer.lookup_transform(base, ee, rclpy.time.Time(),
                                                 timeout=rclpy.duration.Duration(seconds=1.0))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError('cannot get the hand pose %s->%s from tf (is the arm driver / '
                               'robot_state_publisher running?): %s' % (base, ee, type(e).__name__))
        t, r = tf.transform.translation, tf.transform.rotation
        (tx, ty, tz), q = core.relative_hand_target((t.x, t.y, t.z), (r.x, r.y, r.z, r.w), args)
        target = Pose()
        target.position.x, target.position.y, target.position.z = tx, ty, tz
        (target.orientation.x, target.orientation.y,
         target.orientation.z, target.orientation.w) = q

        if not self.cartesian_cli.wait_for_service(timeout_sec=2.0):
            raise RuntimeError('%s not available (is move_group running?)'
                               % self.p('cartesian_service'))
        req = GetCartesianPath.Request()
        req.header.frame_id = base
        req.header.stamp = self.get_clock().now().to_msg()
        req.start_state.is_diff = True
        req.group_name = str(self.p('arm_group'))
        req.link_name = ee
        req.waypoints = [target]
        req.max_step = float(self.p('cartesian_max_step'))
        req.jump_threshold = 0.0
        req.avoid_collisions = bool(self.p('avoid_collisions'))
        res = self._wait_future(self.cartesian_cli.call_async(req), 10.0, goal_handle)
        min_frac = float(self.p('cartesian_min_fraction'))
        if res.error_code.val != MoveItErrorCodes.SUCCESS or res.fraction < min_frac:
            return False, 'no straight-line path (%.0f%% reachable, error %d); try a smaller or ' \
                'different motion' % (res.fraction * 100, res.error_code.val), \
                {'fraction': res.fraction}
        traj = res.solution
        _slow_down(traj.joint_trajectory, float(self.p('hand_speed_scale')))

        self._check_cancel(goal_handle)
        goal = ExecuteTrajectory.Goal()
        goal.trajectory = traj
        out = self._run_action(self.execute_cli, goal, goal_handle,
                               float(self.p('moveit_timeout')))
        if out.error_code.val != MoveItErrorCodes.SUCCESS:
            return False, 'execution failed (MoveIt error %d)' % out.error_code.val, {}
        return True, 'moved hand to (%.3f, %.3f, %.3f)' % (tx, ty, tz), \
            {'position': [tx, ty, tz], 'orientation': list(q)}

    # ------------------------------------------------------------ gripper
    def _skill_gripper(self, goal_handle, args):
        value = float(self.p('gripper_open' if args['command'] == 'open' else 'gripper_close'))
        goal = MoveGroup.Goal()
        r = goal.request
        r.group_name = str(self.p('gripper_group'))
        r.num_planning_attempts = 1
        r.allowed_planning_time = 5.0
        r.max_velocity_scaling_factor = float(self.p('gripper_speed_scale'))
        r.max_acceleration_scaling_factor = float(self.p('gripper_speed_scale'))
        r.start_state.is_diff = True
        c = Constraints()
        jc = JointConstraint()
        jc.joint_name = str(self.p('gripper_joint'))
        jc.position = value
        jc.tolerance_above = jc.tolerance_below = 0.005
        jc.weight = 1.0
        c.joint_constraints.append(jc)
        r.goal_constraints.append(c)
        goal.planning_options.plan_only = False
        out = self._run_action(self.move_group_cli, goal, goal_handle,
                               float(self.p('moveit_timeout')))
        if out.error_code.val != MoveItErrorCodes.SUCCESS:
            return False, 'gripper %s failed (MoveIt error %d)' % (
                args['command'], out.error_code.val), {}
        return True, 'gripper %s' % ('opened' if args['command'] == 'open' else 'closed'), \
            {'joint': jc.joint_name, 'position': value}

    # ------------------------------------------------------------ detect
    def _on_objects(self, msg):
        with self.det_lock:
            if self.det_waiting is None:
                return
            prompt, t_req = self.det_waiting
            if msg.prompt.strip() != prompt or time.monotonic() < t_req:
                return
            self.det_frames.append(msg)

    def _skill_detect(self, goal_handle, args):
        prompt = args['prompt']
        with self.det_lock:
            self.det_frames = []
            # prompt 切替直後のフレームは旧 prompt の結果なので、受信時刻でも区切る
            self.det_waiting = (prompt, time.monotonic() + 0.05)
        try:
            self.object_name_pub.publish(String(data=prompt))
            need = max(1, int(self.p('detect_frames')))
            deadline = time.monotonic() + float(self.p('detect_timeout'))
            while True:
                self._check_cancel(goal_handle)
                with self.det_lock:
                    frames = list(self.det_frames)
                if len(frames) >= need or time.monotonic() > deadline:
                    break
                time.sleep(0.05)
        finally:
            with self.det_lock:
                self.det_waiting = None
        if not frames:
            return False, 'no result from SAM3 within %.0fs (is the SAM3 server / ' \
                'object_name_bridge running?)' % float(self.p('detect_timeout')), {}
        best = max(frames, key=lambda m: (len(m.objects),
                                          max([o.score for o in m.objects], default=0.0)))
        objs = [{'score': o.score, 'centroid_x': o.centroid_x, 'centroid_y': o.centroid_y,
                 'bbox_w': o.bbox_w, 'bbox_h': o.bbox_h} for o in best.objects]
        text, data = core.summarize_detections(prompt, best.width, best.height, objs)
        data['frames'] = len(frames)
        return True, text, data

    # ------------------------------------------------------------ turn_base / drive_base
    def _on_odom(self, msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        with self.odom_lock:
            self.odom = (p.x, p.y, core.yaw_from_quat((q.x, q.y, q.z, q.w)), time.monotonic())

    def _fresh_odom(self):
        with self.odom_lock:
            od = self.odom
        if od is None or time.monotonic() - od[3] > float(self.p('odom_stale_sec')):
            raise RuntimeError('odometry %s is not being received; base stopped'
                               % self.p('odom_topic'))
        return od

    def _stop_base(self):
        for _ in range(3):
            self.cmd_pub.publish(Twist())
            time.sleep(0.02)

    def _skill_turn_base(self, goal_handle, args):
        return self._run_base(lambda: self._turn(goal_handle, math.radians(args['degrees'])),
                              'turned %.0f deg' % args['degrees'])

    def _skill_drive_base(self, goal_handle, args):
        return self._run_base(lambda: self._drive(goal_handle, args['meters']),
                              'moved %.2f m' % args['meters'])

    def _run_base(self, motion, message):
        try:
            motion()
            od = self._fresh_odom()
            return True, message, {'odom': {'x': od[0], 'y': od[1],
                                            'yaw_deg': math.degrees(od[2])}}
        finally:
            self._stop_base()   # 正常終了・失敗・キャンセルのどれでも必ず止める

    def _turn(self, goal_handle, angle):
        x0, y0, yaw0, _ = self._fresh_odom()
        target = yaw0 + angle
        sign = 1.0 if angle > 0 else -1.0
        vmax, vmin = float(self.p('base_angular_speed')), float(self.p('base_min_angular_speed'))
        tol = math.radians(float(self.p('base_angular_tolerance_deg')))
        timeout = abs(angle) / max(vmin, 0.5 * vmax) + 3.0
        self._control_loop(goal_handle, timeout, lambda od: sign * core.angle_diff(target, od[2]),
                           tol, vmax, vmin, float(self.p('base_slow_zone_rad')),
                           lambda v: _twist(0.0, sign * v))

    def _drive(self, goal_handle, distance):
        x0, y0, yaw0, _ = self._fresh_odom()
        sign = 1.0 if distance > 0 else -1.0
        vmax, vmin = float(self.p('base_linear_speed')), float(self.p('base_min_linear_speed'))
        timeout = abs(distance) / max(vmin, 0.5 * vmax) + 3.0

        def remaining(od):
            along = (od[0] - x0) * math.cos(yaw0) + (od[1] - y0) * math.sin(yaw0)
            return abs(distance) - sign * along
        self._control_loop(goal_handle, timeout, remaining,
                           float(self.p('base_linear_tolerance')), vmax, vmin,
                           float(self.p('base_slow_zone_m')),
                           lambda v: _twist(sign * v, 0.0))

    def _control_loop(self, goal_handle, timeout, remaining_fn, tol, vmax, vmin, slow, make_cmd):
        period = 1.0 / max(1.0, float(self.p('control_rate')))
        deadline = time.monotonic() + timeout
        while True:
            self._check_cancel(goal_handle)
            rem = remaining_fn(self._fresh_odom())
            if rem <= tol:
                return
            if time.monotonic() > deadline:
                raise TimeoutError('base did not reach the target in %.0fs (%.3f left)'
                                   % (timeout, rem))
            self.cmd_pub.publish(make_cmd(core.ramp_speed(rem, vmax, vmin, slow)))
            time.sleep(period)


def _twist(vx, wz):
    t = Twist()
    t.linear.x = float(vx)
    t.angular.z = float(wz)
    return t


def _slow_down(jt, scale):
    """JointTrajectory の時間を 1/scale 倍に引き伸ばす (Humble の cartesian 経路は速度指定不可)。"""
    if not (0.0 < scale < 1.0):
        return
    for pt in jt.points:
        t = (pt.time_from_start.sec + pt.time_from_start.nanosec * 1e-9) / scale
        pt.time_from_start = Duration(sec=int(t), nanosec=int((t - int(t)) * 1e9))
        pt.velocities = [v * scale for v in pt.velocities]
        pt.accelerations = [a * scale * scale for a in pt.accelerations]


def main(args=None):
    # SIGINT で rclpy が先に context を閉じると停止指令を送れないので、自前で KeyboardInterrupt を受ける
    rclpy.init(args=args, signal_handler_options=SignalHandlerOptions.NO)
    # SIGINT が無視された状態で起動されても (非対話シェルのバックグラウンド起動等)、
    # SIGINT / SIGTERM (ros2 launch の終了時) で確実に停止処理へ入る
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    node = SkillServer()
    executor = MultiThreadedExecutor(num_threads=6)
    executor.add_node(node)
    try:
        # spin() は C 側で待ち続けて SIGINT を拾えないことがあるので、タイムアウト付きで回す
        while rclpy.ok():
            executor.spin_once(timeout_sec=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown_event.set()
        # 実行中のスキルが Cancelled で抜けて finally の停止指令を出すのを待つ
        t_end = time.monotonic() + 3.0
        while node.busy.locked() and time.monotonic() < t_end:
            executor.spin_once(timeout_sec=0.05)
        try:
            node._stop_base()
        except Exception:  # noqa: BLE001
            pass
        executor.shutdown(timeout_sec=1.0)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
