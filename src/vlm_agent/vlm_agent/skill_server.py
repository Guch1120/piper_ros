#!/usr/bin/env python3
"""下位層: プリミティブ動作を1つずつ実行する action server。

/vlm_agent/execute_skill (vlm_agent_interfaces/action/ExecuteSkill)
  move_hand  {dx,dy,dz [m, base_link], droll,dpitch,dyaw [deg, 手先軸]}
             -> MoveIt compute_cartesian_path + execute_trajectory (直線補間)
  gripper    {command: open|close}  -> MoveGroup (gripper グループの joint7)。
             /joint_states の joint7 から指の間隔を返し、close では把持の有無を判定する
  home       {}  -> MoveGroup で腕を home_joints の関節角へ
  detect     {prompt}  -> /object_name に送り /sam3/object_list (SAM3+YOLOE) を待つ。
             深度 (aligned_depth_to_color) があれば各物体の 3D 位置 (base_link) も返す
  approach   {object, distance}  -> 最新 detect の物体 #object へ、今の手先の向きのまま
             指先が distance 手前に来る位置まで直線で寄る (失敗時は MoveGroup で計画)
  look       {direction, degrees} -> 手先カメラの光学中心まわりに手先を回して視線だけ変える (Cartesian)
  shift      {direction, meters}  -> 向きはそのまま手先を base_link の前後左右上下へ平行移動 (Cartesian)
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
from moveit_msgs.msg import (Constraints, JointConstraint, MoveItErrorCodes,
                             OrientationConstraint, PositionConstraint)
from moveit_msgs.srv import GetCartesianPath
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from sensor_msgs.msg import CameraInfo, Image, JointState
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener

from sam3_bridge.msg import Sam3ObjectArray
from vlm_agent_interfaces.action import ExecuteSkill

from vlm_agent import core


class Cancelled(Exception):
    pass


class ObstacleCheckError(RuntimeError):
    """前方の障害物を確認できない (深度・tf が無い、カメラが前を向いていない)。"""


class ObstacleAhead(RuntimeError):
    """前方に障害物があるので進まない / 止まった。"""


class SkillServer(Node):
    def __init__(self):
        super().__init__('vlm_skill_server')
        defaults = {
            # 上限 (上位層と同じ値にする)
            'limits.hand_translation_m': 0.05,
            'limits.hand_rotation_deg': 15.0,
            'limits.base_forward_m': 0.30,
            'limits.base_turn_deg': 45.0,
            'limits.approach_distance_m': 0.15,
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
            # joint7 = 指の間隔 [m] (piper_macro.xacro: 0..0.099、joint8 は mimic。
            # 実機ドライバは /joint_states の joint7 に実測の開き幅を出す)
            'gripper_open': 0.099,
            'gripper_close': 0.0,
            'gripper_speed_scale': 0.5,
            'gripper_hold_gap': 0.006,     # close 後の指の間隔がこれより広ければ「何か掴んでいる」
            'gripper_gap_scale': 1.0,      # 指の間隔 = joint7 * scale (joint7 が片指なら 2.0)
            'joint_states_topic': '/joint_states',
            'moveit_timeout': 30.0,        # 計画+実行の待ち時間 [s] (直線経路は軌道の長さ + これ)
            # home (SRDF の "zero" と同じ値が既定。実機に合わせて yaml で変える)
            'arm_joints': ['joint1', 'joint2', 'joint3', 'joint4', 'joint5', 'joint6'],
            'home_joints': [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            'home_speed_scale': 0.2,
            # approach: link6 から指先までの距離と、指先の向き (link6 の +z)
            'tcp_offset': 0.1358,
            # look: このフレーム (手先カメラの光学フレーム) の原点まわりに手先を回す
            'camera_frame': 'camera_color_optical_frame',
            'approach_max_travel': 0.60,   # 1 回で手先が動いてよい距離
            'approach_min_z': -1.0,        # 目標の z (base_link) がこれ未満なら拒否 (机に刺さる防止)
            'detection_max_age': 120.0,    # これより古い detect 結果は approach が自動で detect し直す
            'redetect_match_dist': 0.20,   # 台車移動後に detect し直したとき、同じ物とみなす距離 [m]
            # 深度 (realsense: align_depth.enable:=true)
            'use_depth': True,
            'depth_topic': '/camera/camera/aligned_depth_to_color/image_raw',
            'camera_info_topic': '/camera/camera/color/camera_info',
            'depth_min': 0.10,
            'depth_max': 3.0,
            'depth_max_age': 1.0,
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
            # 前進時の障害物確認 (手先カメラの深度画像)。base_frame (Piper の土台) 基準 [m]
            'obstacle_check': True,
            'base_front_offset': 0.15,     # 車体 (Piper を固定している棚) の前端の x
            'base_half_width': 0.25,       # 車体の幅の半分 (左右にこの範囲を確認する)
            'base_stop_margin': 0.10,      # 前端と障害物の間にこれだけ残して止まる
            'obstacle_z_min': -0.25,       # これより低い点は床として無視 (床は約 -0.30)
            'obstacle_z_max': 1.20,        # これより高い点は無視 (天井・照明など)
            'obstacle_min_points': 20,     # 深度のノイズで止まらないよう、この数以上で障害物とみなす
            'obstacle_stride': 4,          # 深度画像を何画素おきに見るか
            'obstacle_min_forward_view': 0.7,  # カメラの視線の前向き成分がこれ未満なら前方を確認できない
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        self.p = lambda k: self.get_parameter(k).value
        self.limits = core.Limits(
            hand_translation_m=float(self.p('limits.hand_translation_m')),
            hand_rotation_deg=float(self.p('limits.hand_rotation_deg')),
            base_forward_m=float(self.p('limits.base_forward_m')),
            base_turn_deg=float(self.p('limits.base_turn_deg')),
            approach_distance_m=float(self.p('limits.approach_distance_m')))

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

        self.joint_lock = threading.Lock()
        self.joints = {}          # name -> (position, monotonic receive time)
        self.create_subscription(JointState, str(self.p('joint_states_topic')),
                                 self._on_joint_states, 10, callback_group=self.cb)
        self.depth_lock = threading.Lock()
        self.depth_msg = None     # (Image, monotonic receive time)
        self.camera_info = None
        if bool(self.p('use_depth')):
            self.create_subscription(Image, str(self.p('depth_topic')), self._on_depth, 1,
                                     callback_group=self.cb)
            self.create_subscription(CameraInfo, str(self.p('camera_info_topic')),
                                     self._on_camera_info, 1, callback_group=self.cb)
        self.last_detection = None   # approach 用: {'prompt','objects','time','odom'}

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
                               '(move_hand, look, shift, gripper, home, detect, approach, turn_base, drive_base)')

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
        pos, rot = self._hand_pose()
        (tx, ty, tz), q = core.relative_hand_target(pos, rot, args)
        ok, msg, data = self._cartesian_move(goal_handle, (tx, ty, tz), q)
        if not ok:
            # 並進で届かないときは台車で寄る/引くよう VLM を誘導する
            hint = 'try a smaller or different motion'
            if any(abs(args.get(k, 0.0)) > 1e-6 for k in ('dx', 'dy', 'dz')):
                hint += ('; if the arm cannot reach that place, move the base instead: '
                         'drive_base forward/backward, or turn_base then drive_base for left/right')
            return False, msg + '; ' + hint, data
        return True, 'moved hand to (%.3f, %.3f, %.3f)' % (tx, ty, tz), data

    # ------------------------------------------------------------ look
    def _skill_look(self, goal_handle, args):
        direction, deg = args['direction'], args['degrees']
        hand_p, hand_q = self._hand_pose()
        cam_p, cam_q = self._frame_pose(str(self.p('camera_frame')))
        target_p, target_q = core.look_target(hand_p, hand_q, cam_p, cam_q, direction, deg)
        ok, msg, data = self._cartesian_move(goal_handle, target_p, target_q)
        if not ok:
            if direction in ('left', 'right'):
                hint = 'use turn_base to face further %s' % direction
            else:
                hint = 'try a smaller angle, or home and then look %s' % direction
            return False, 'the arm cannot turn the camera %s by %.0f deg (%s); %s' % (
                direction, deg, msg, hint), data
        return True, 'camera turned %s by %.0f deg' % (direction, deg), data

    # ------------------------------------------------------------ shift
    # アームで届かないときの台車での代わり方 (VLM への誘導文)
    SHIFT_BASE_HINT = {
        'forward': 'use drive_base forward (positive meters), then detect again',
        'backward': 'use drive_base backward (negative meters), then detect again',
        'left': 'use turn_base left, drive_base, then turn back and look again',
        'right': 'use turn_base right, drive_base, then turn back and look again',
        'up': 'the base cannot raise the camera; use look up instead',
        'down': 'the base cannot lower the camera; use look down instead',
    }

    def _skill_shift(self, goal_handle, args):
        direction, m = args['direction'], args['meters']
        hand_p, hand_q = self._hand_pose()
        target_p, target_q = core.shift_target(hand_p, hand_q, direction, m)
        ok, msg, data = self._cartesian_move(goal_handle, target_p, target_q)
        if not ok:
            return False, 'the arm cannot move the camera %s by %.2f m (%s); try a smaller ' \
                'distance, or %s' % (direction, m, msg, self.SHIFT_BASE_HINT[direction]), data
        return True, 'camera moved %s by %.2f m' % (direction, m), data

    def _hand_pose(self):
        return self._frame_pose(str(self.p('ee_link')))

    def _frame_pose(self, frame):
        base = str(self.p('base_frame'))
        try:
            tf = self.tf_buffer.lookup_transform(base, frame, rclpy.time.Time(),
                                                 timeout=rclpy.duration.Duration(seconds=1.0))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError('cannot get the pose %s->%s from tf (is the arm driver / '
                               'robot_state_publisher running?): %s' % (base, frame, type(e).__name__))
        t, r = tf.transform.translation, tf.transform.rotation
        return (t.x, t.y, t.z), (r.x, r.y, r.z, r.w)

    def _cartesian_move(self, goal_handle, position, q):
        """手先 (ee_link) を base_frame の目標姿勢へ直線補間で動かす。"""
        base, ee = str(self.p('base_frame')), str(self.p('ee_link'))
        tx, ty, tz = position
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
            return False, 'no straight-line path (%.0f%% reachable, error %d)' % (
                res.fraction * 100, res.error_code.val), {'fraction': res.fraction}
        traj = res.solution
        _slow_down(traj.joint_trajectory, float(self.p('hand_speed_scale')))
        pts = traj.joint_trajectory.points
        duration = (pts[-1].time_from_start.sec + pts[-1].time_from_start.nanosec * 1e-9) if pts else 0.0

        self._check_cancel(goal_handle)
        goal = ExecuteTrajectory.Goal()
        goal.trajectory = traj
        # 待ち時間は軌道の長さ + 余裕。固定 (moveit_timeout) だと、長い軌道でアームはまだ動いて
        # いるのに失敗を返してしまう (実機で 42 s の軌道に 30 s で TimeoutError になった)
        out = self._run_action(self.execute_cli, goal, goal_handle,
                               duration + float(self.p('moveit_timeout')))
        if out.error_code.val != MoveItErrorCodes.SUCCESS:
            return False, 'execution failed (MoveIt error %d)' % out.error_code.val, {}
        return True, 'ok', {'position': [tx, ty, tz], 'orientation': list(q)}

    def _move_group(self, goal_handle, group, constraints, speed):
        goal = MoveGroup.Goal()
        r = goal.request
        r.group_name = group
        r.num_planning_attempts = 3
        r.allowed_planning_time = 5.0
        r.max_velocity_scaling_factor = speed
        r.max_acceleration_scaling_factor = speed
        r.start_state.is_diff = True
        r.goal_constraints.append(constraints)
        goal.planning_options.plan_only = False
        return self._run_action(self.move_group_cli, goal, goal_handle,
                                float(self.p('moveit_timeout')))

    # ------------------------------------------------------------ gripper
    def _skill_gripper(self, goal_handle, args):
        cmd = args['command']
        value = float(self.p('gripper_open' if cmd == 'open' else 'gripper_close'))
        c = Constraints()
        jc = JointConstraint()
        jc.joint_name = str(self.p('gripper_joint'))
        jc.position = value
        jc.tolerance_above = jc.tolerance_below = 0.002
        jc.weight = 1.0
        c.joint_constraints.append(jc)
        t_start = time.monotonic()
        try:
            out = self._move_group(goal_handle, str(self.p('gripper_group')), c,
                                   float(self.p('gripper_speed_scale')))
            moveit_err = out.error_code.val
        except (RuntimeError, TimeoutError) as e:
            # 物を掴むと指が目標 (0) に届かず実行エラーになることがある -> 実際の間隔で判断する
            moveit_err = str(e)
        time.sleep(0.5)   # joint_states が追いつくのを待つ
        pos = self._joint_position(jc.joint_name, newer_than=t_start)
        gap = None if pos is None else abs(pos) * float(self.p('gripper_gap_scale'))
        text, held = core.gripper_state_text(cmd, gap, float(self.p('gripper_hold_gap')))
        data = {'command': cmd, 'target': value, 'gap': gap, 'holding': held}
        if moveit_err != MoveItErrorCodes.SUCCESS:
            if cmd == 'close' and held:
                return True, text + ' (the fingers stopped on the object)', data
            return False, 'gripper %s failed (MoveIt: %s); %s' % (cmd, moveit_err, text), data
        return True, text, data

    def _on_joint_states(self, msg):
        now = time.monotonic()
        with self.joint_lock:
            for name, pos in zip(msg.name, msg.position):
                self.joints[name] = (pos, now)

    def _joint_position(self, name, newer_than=0.0):
        with self.joint_lock:
            v = self.joints.get(name)
        if v is None or v[1] < newer_than:
            return None
        return v[0]

    # ------------------------------------------------------------ home
    def _skill_home(self, goal_handle, args):
        names = [str(n) for n in self.p('arm_joints')]
        values = [float(v) for v in self.p('home_joints')]
        if len(names) != len(values):
            raise ValueError('arm_joints and home_joints must have the same length')
        c = Constraints()
        for n, v in zip(names, values):
            jc = JointConstraint()
            jc.joint_name, jc.position = n, v
            jc.tolerance_above = jc.tolerance_below = 0.01
            jc.weight = 1.0
            c.joint_constraints.append(jc)
        out = self._move_group(goal_handle, str(self.p('arm_group')), c,
                               float(self.p('home_speed_scale')))
        if out.error_code.val != MoveItErrorCodes.SUCCESS:
            return False, 'home failed (MoveIt error %d)' % out.error_code.val, {}
        return True, 'arm is at the home pose', {'joints': dict(zip(names, values))}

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
        note = self._add_3d(objs, best.width, best.height)
        text, data = core.summarize_detections(prompt, best.width, best.height, objs)
        if note:
            text += ' (' + note + ')'
        data['frames'] = len(frames)
        with self.odom_lock:
            od = self.odom
        self.last_detection = {'prompt': prompt, 'objects': data['objects'],
                               'time': time.monotonic(), 'odom': od}
        return True, text, data

    # ------------------------------------------------------------ 深度 -> 3D
    def _on_depth(self, msg):
        with self.depth_lock:
            self.depth_msg = (msg, time.monotonic())

    def _on_camera_info(self, msg):
        self.camera_info = msg

    def _add_3d(self, objs, img_w, img_h):
        """objs に 'xyz' (base_frame [m]) を書き足す。付けられないときは理由を返す。"""
        if not objs or not bool(self.p('use_depth')):
            return ''
        with self.depth_lock:
            dm = self.depth_msg
        info = self.camera_info
        if dm is None or info is None:
            return 'no 3D: depth image or camera_info not received'
        msg, t = dm
        if time.monotonic() - t > float(self.p('depth_max_age')):
            return 'no 3D: depth image is stale'
        try:
            depth = _depth_to_meters(msg)
        except ValueError as e:
            return 'no 3D: %s' % e
        dh, dw = depth.shape
        sx, sy = dw / max(1, int(img_w) or dw), dh / max(1, int(img_h) or dh)
        kx, ky = dw / max(1, info.width or dw), dh / max(1, info.height or dh)
        fx, fy, cx, cy = info.k[0] * kx, info.k[4] * ky, info.k[2] * kx, info.k[5] * ky
        base = str(self.p('base_frame'))
        # カメラは手先に付いている (eye-in-hand) ので、深度画像を撮った時刻の tf を使う
        tf = None
        for stamp in (rclpy.time.Time.from_msg(msg.header.stamp), rclpy.time.Time()):
            try:
                tf = self.tf_buffer.lookup_transform(base, msg.header.frame_id, stamp,
                                                     timeout=rclpy.duration.Duration(seconds=0.3))
                break
            except Exception as e:  # noqa: BLE001
                err = e
        if tf is None:
            return 'no 3D: no tf %s->%s (%s)' % (base, msg.header.frame_id, type(err).__name__)
        tt, tr = tf.transform.translation, tf.transform.rotation
        missing = 0
        for o in objs:
            u, v = o['centroid_x'] * sx, o['centroid_y'] * sy
            z = core.object_depth(depth, u, v, o['bbox_w'] * sx, o['bbox_h'] * sy,
                                  float(self.p('depth_min')), float(self.p('depth_max')))
            if z is None:
                missing += 1
                continue
            pc = core.deproject(u, v, z, fx, fy, cx, cy)
            o['xyz'] = core.transform_point((tt.x, tt.y, tt.z), (tr.x, tr.y, tr.z, tr.w), pc)
        return '%d without valid depth' % missing if missing else ''

    # ------------------------------------------------------------ approach
    def _skill_approach(self, goal_handle, args):
        det = self.last_detection
        if det is None:
            return False, 'no detection yet; run detect first', {}
        n = args['object']
        redetected = ''
        with self.odom_lock:
            od_now = self.odom
        moved = core.base_moved(det.get('odom'), od_now)
        if moved or time.monotonic() - det['time'] > float(self.p('detection_max_age')):
            # 台車が動いた / 結果が古い: 同じ名前で detect し直し、予測した位置 (台車が動いていなければ
            # 前回の位置、動いていれば移動量で補正した位置) に一番近いものを同じ物体とみなす
            old = det['objects'][n - 1] if n <= len(det['objects']) else None
            ok, text, _ = self._skill_detect(goal_handle, {'prompt': det['prompt']})
            new = self.last_detection if ok else None
            pred = None
            if old is not None and 'xyz' in old:
                pred = (core.predict_after_base_motion(old['xyz'], det['odom'], new['odom'])
                        if moved and new is not None and det.get('odom') is not None
                        and new.get('odom') is not None else old['xyz'])
            m = None
            if new is not None and pred is not None:
                m = core.nearest_object(new['objects'], pred, float(self.p('redetect_match_dist')))
            if m is not None:
                n, det = m, new
                redetected = ' (detected "%s" again%s: now #%d)' % (
                    det['prompt'], ' after the base moved' if moved else '', n)
            elif not moved:
                # 台車は動いていないので前回の 3D 位置 (base_frame) はそのまま使える。
                # 手先カメラが別の方を向いていて今は見えないだけのことが多い
                self.last_detection = det
                redetected = ' (not visible from the current view; used the detect from %.0f s ' \
                    'ago)' % (time.monotonic() - det['time'])
            else:
                return False, 'the base moved, and "%s" #%d was not found again near its ' \
                    'expected place (%s). Point the camera toward it (home or look) and detect ' \
                    'again' % (det['prompt'], n, text), {}
        objs = det['objects']
        if not objs:
            return False, 'the latest detect of "%s" found nothing, so there is nothing to ' \
                'approach. Run detect again first, with a short object name (one or two words, ' \
                'e.g. "bottle")' % det['prompt'], {}
        if n > len(objs):
            return False, 'object #%d does not exist (latest detect of "%s" has %d)' % (
                n, det['prompt'], len(objs)), {}
        obj = objs[n - 1]
        if 'xyz' not in obj:
            return False, 'object #%d has no 3D position (no depth / tf); move with move_hand ' \
                'instead' % n, {}
        pos, q = self._hand_pose()
        target = core.approach_target(obj['xyz'], q, args['distance'],
                                      float(self.p('tcp_offset')))
        travel = math.dist(pos, target)
        if travel > float(self.p('approach_max_travel')):
            return False, 'object #%d is %.2f m from the hand (limit %.2f m); move the base ' \
                'closer first' % (n, travel, float(self.p('approach_max_travel'))), \
                {'travel': travel}
        if target[2] < float(self.p('approach_min_z')):
            return False, 'the approach target is too low (z=%.2f m); point the gripper ' \
                'differently' % target[2], {'target': list(target)}
        ok, msg, data = self._cartesian_move(goal_handle, target, q)
        how = 'straight line'
        if not ok:
            # 直線で行けないときは MoveIt に経路を任せる (向きは今のまま)
            out = self._move_group(goal_handle, str(self.p('arm_group')),
                                   self._pose_constraints(target, q),
                                   float(self.p('hand_speed_scale')))
            if out.error_code.val != MoveItErrorCodes.SUCCESS:
                return False, 'cannot reach object #%d: %s, and planning failed (MoveIt ' \
                    'error %d); try another gripper direction or move the base' % (
                        n, msg, out.error_code.val), {'target': list(target)}
            how = 'planned path'
        return True, 'fingertips are now about %.2f m before "%s" #%d (moved %.2f m, %s)%s' % (
            args['distance'], det['prompt'], n, travel, how, redetected), \
            {'target': list(target), 'object_xyz': obj['xyz']}

    def _pose_constraints(self, position, q):
        base, ee = str(self.p('base_frame')), str(self.p('ee_link'))
        c = Constraints()
        pc = PositionConstraint()
        pc.header.frame_id, pc.link_name = base, ee
        box = SolidPrimitive()
        box.type, box.dimensions = SolidPrimitive.SPHERE, [0.005]
        pc.constraint_region.primitives.append(box)
        center = Pose()
        center.position.x, center.position.y, center.position.z = position
        center.orientation.w = 1.0
        pc.constraint_region.primitive_poses.append(center)
        pc.weight = 1.0
        oc = OrientationConstraint()
        oc.header.frame_id, oc.link_name = base, ee
        (oc.orientation.x, oc.orientation.y, oc.orientation.z, oc.orientation.w) = q
        oc.absolute_x_axis_tolerance = oc.absolute_y_axis_tolerance = 0.05
        oc.absolute_z_axis_tolerance = 0.05
        oc.weight = 1.0
        c.position_constraints.append(pc)
        c.orientation_constraints.append(oc)
        return c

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
            note = motion()   # 文字列を返したらそれを結果の文にする (障害物の手前で止めた等)
            # 台車が動くと detect の 3D 位置 (base_link) はずれるが、消さずに残す。
            # approach が detect 時のオドメトリと比べて、自動で detect し直す
            od = self._fresh_odom()
            return True, note or message, {'odom': {'x': od[0], 'y': od[1],
                                                    'yaw_deg': math.degrees(od[2])}}
        finally:
            self._stop_base()   # 正常終了・失敗・キャンセルのどれでも必ず止める

    def _forward_clearance(self):
        """手先カメラの深度画像で、車体前端から前方の障害物までの距離 [m] を返す。

        (clearance, depth_msg): 見えている範囲に障害物が無ければ clearance は None。
        前方を確認できない (深度が無い・古い・tf が無い・カメラが前を向いていない) ときは ObstacleCheckError。
        """
        with self.depth_lock:
            dm = self.depth_msg
        info = self.camera_info
        if dm is None or info is None:
            raise ObstacleCheckError('depth image or camera_info not received')
        msg, t = dm
        if time.monotonic() - t > float(self.p('depth_max_age')):
            raise ObstacleCheckError('depth image is stale')
        depth = _depth_to_meters(msg)
        dh, dw = depth.shape
        kx, ky = dw / max(1, info.width or dw), dh / max(1, info.height or dh)
        fx, fy, cx, cy = info.k[0] * kx, info.k[4] * ky, info.k[2] * kx, info.k[5] * ky
        base = str(self.p('base_frame'))
        try:
            # 台車の移動中は腕を動かさないので最新の tf でよい
            tf = self.tf_buffer.lookup_transform(base, msg.header.frame_id, rclpy.time.Time(),
                                                 timeout=rclpy.duration.Duration(seconds=0.5))
        except Exception as e:  # noqa: BLE001
            raise ObstacleCheckError('no tf %s->%s (%s)' % (base, msg.header.frame_id,
                                                            type(e).__name__))
        tt, tr = tf.transform.translation, tf.transform.rotation
        rot = (tr.x, tr.y, tr.z, tr.w)
        view = core.quat_rotate(rot, (0.0, 0.0, 1.0))   # 光学フレームの視線 (+z) の base_frame での向き
        if view[0] < float(self.p('obstacle_min_forward_view')):
            raise ObstacleCheckError('the camera is not facing forward (view direction x=%.2f)'
                                     % view[0])
        pts = core.depth_to_points(depth, fx, fy, cx, cy, int(self.p('obstacle_stride')),
                                   float(self.p('depth_min')), float(self.p('depth_max')))
        pts = core.transform_points((tt.x, tt.y, tt.z), rot, pts)
        c = core.forward_clearance(pts, float(self.p('base_front_offset')),
                                   float(self.p('base_half_width')),
                                   float(self.p('obstacle_z_min')), float(self.p('obstacle_z_max')),
                                   int(self.p('obstacle_min_points')))
        return c, msg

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
        tol = float(self.p('base_linear_tolerance'))
        margin = float(self.p('base_stop_margin'))
        note = None
        guard = None
        if distance > 0 and bool(self.p('obstacle_check')):
            # 前進: 手先カメラの深度で前方を確かめ、障害物の手前 (margin) までしか進まない。
            # 確かめられないときは進まない (安全側)。後退は見えないので確認しない
            try:
                clear, _ = self._forward_clearance()
            except ObstacleCheckError as e:
                raise ObstacleCheckError('%s; cannot check the path ahead, so the base did not '
                                         'move (run home to face the camera forward)' % e)
            if clear is not None:
                allowed = clear - margin
                if allowed <= tol:
                    raise ObstacleAhead('an obstacle is %.2f m ahead of the base front (keeping '
                                        '%.2f m); the base did not move. Use the arm from here '
                                        'or turn_base' % (clear, margin))
                if allowed < distance:
                    note = ('moved %.2f m instead of %.2f m: stopped %.2f m before an obstacle '
                            'ahead' % (allowed, distance, margin))
                    distance = allowed
            last = {'msg': None}

            def guard():
                # 走行中も新しい深度フレームごとに確かめる (人が前に入った等)
                with self.depth_lock:
                    dm = self.depth_msg
                if dm is not None and time.monotonic() - dm[1] > float(self.p('depth_max_age')):
                    raise ObstacleCheckError('depth image became stale while driving; stopped')
                if dm is None or dm[0] is last['msg']:
                    return
                c, m = self._forward_clearance()
                last['msg'] = m
                if c is not None and c <= margin:
                    raise ObstacleAhead('stopped: an obstacle came within %.2f m of the base '
                                        'front while driving' % c)
        timeout = abs(distance) / max(vmin, 0.5 * vmax) + 3.0

        def remaining(od):
            along = (od[0] - x0) * math.cos(yaw0) + (od[1] - y0) * math.sin(yaw0)
            return abs(distance) - sign * along
        self._control_loop(goal_handle, timeout, remaining, tol, vmax, vmin,
                           float(self.p('base_slow_zone_m')),
                           lambda v: _twist(sign * v, 0.0), guard)
        return note

    def _control_loop(self, goal_handle, timeout, remaining_fn, tol, vmax, vmin, slow, make_cmd,
                      guard=None):
        period = 1.0 / max(1.0, float(self.p('control_rate')))
        deadline = time.monotonic() + timeout
        while True:
            self._check_cancel(goal_handle)
            if guard is not None:
                guard()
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


def _depth_to_meters(msg):
    """sensor_msgs/Image (16UC1 [mm] / 32FC1 [m]) -> numpy (H, W) [m]。cv_bridge (cv2) を使わない。"""
    import numpy as np
    if msg.encoding in ('16UC1', 'mono16'):
        dtype, scale = np.dtype(np.uint16), 0.001
    elif msg.encoding == '32FC1':
        dtype, scale = np.dtype(np.float32), 1.0
    else:
        raise ValueError('unsupported depth encoding %s' % msg.encoding)
    dtype = dtype.newbyteorder('>' if msg.is_bigendian else '<')
    row = msg.step // dtype.itemsize
    arr = np.frombuffer(bytes(msg.data), dtype=dtype).reshape(msg.height, row)[:, :msg.width]
    return arr.astype(np.float32) * scale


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
