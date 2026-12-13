#!/usr/bin/env python3
"""巡回走行: 地図 (graph.json) のノードをサブゴールとして、順に走る。

走り方 (自己位置推定はまだ無い。odom だけで、次のノードの odom 座標へ向かう)
  経路の層   サブゴール (ノード番号か名前) をつなぐノード列を、グラフの最短経路で作る
  局所の動き 次のノードへ向かう速度指令 (向きがずれていればその場で回る)。ノードの手前 (arrive_radius) で次へ進む。
             サブゴールでは止まり、そこで目印を確かめてから次へ
  安全の層   URG で前方の帯を見て、stop_dist (URG から) 以内に物があれば止まり、手前では減速する。自己位置は使わない
割り込み   keyop が /commands/velocity に出した指令を見つけたら、すぐ一時停止する (再開は `resume`)
目印の記録 各ノードに着いたとき、記録してあった目印が見えたかをログに残す (patrol_*.jsonl)
             passive: 走りながら (サブゴール以外のノード) / stopped: 止まって (サブゴール)

入力:  /vlm_topo_nav/nav_cmd (std_msgs/String)  コマンド (下)
       /odom, /scan, /commands/velocity (keyop の割り込み検出), /sam3/objects
出力:  /commands/velocity (geometry_msgs/Twist)  走行中だけ。一時停止・待機中は何も出さない
       /vlm_topo_nav/nav_status (String JSON, latched)
       <地図のフォルダ>/patrol_<日時>.jsonl
コマンド: go <ノード番号か名前>...   巡回を始める (例: go 3 10 22 / go kitchen door)
          loop on|off              最後まで行ったら、また最初のサブゴールへ向かう
          speed <m/s>              走る速さ (最大 max_speed_limit)。走行中でも変えられる
          pause / resume / stop    一時停止 / 今の位置から経路を引き直して再開 / 中止
"""
import json
import math
import os
import time
from datetime import datetime

import numpy as np
import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rcl_interfaces.msg import SetParametersResult
from rclpy.node import Node
from rclpy.parameter import Parameter
from tf2_ros import Buffer, TransformListener
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sam3_bridge.msg import Sam3ObjectArray, StringArray
from sensor_msgs.msg import CameraInfo, Image, LaserScan
from std_msgs.msg import String

try:
    from kobuki_ros_interfaces.msg import BumperEvent, CliffEvent, WheelDropEvent
except ImportError:   # piper のワークスペースに kobuki_ros_interfaces が無いとき
    BumperEvent = CliffEvent = WheelDropEvent = None

from vlm_topo_nav import floorguide, goalseek, scanfeat
from vlm_topo_nav import patrol_core as pc
from vlm_topo_nav.localizer import RouteFilter
from vlm_topo_nav import labeling
from vlm_topo_nav.graph import Landmark, Pose2D, TopoGraph, yaw_from_quat


ACTIVE = ('running', 'blocked', 'checking', 'recovering')


class Patrol(Node):
    def __init__(self):
        super().__init__('vlm_topo_patrol')
        defaults = {
            'map_path': '',                    # graph.json。空なら map_dir の下で一番新しいもの
            'map_dir': '/ros2_ws/maps/vlm_topo_nav',
            'map_name': '',
            'odom_topic': '/odom',
            'cmd_vel_topic': '/commands/velocity',
            'scan_topic': '/scan',
            'scan_yaw_offset': 0.0,            # [rad] URG の 0° がロボットの前から回っている角度 (後ろ向きなら 3.1416)
            'scan_max_age': 0.5,               # [s] これより古い scan しか無ければ止まる
            # True (既定): 進行方向が URG の視野に入っていなければ走らない。False にすると、前方を URG で
            # 見ないまま走る (前方の障害物では止まらない。keyop で止めるのは人)。後ろ向きの URG で試すときだけ
            'require_scan_coverage': True,
            'speed': 0.5,                      # [m/s] 走る速さ。実行中に変えられる
            'max_speed_limit': 0.7,            # [m/s] speed の上限 (Kobuki の最大速度)
            'accel': 0.5,                      # [m/s^2] 加速の上限 (滑り防止)。減速・停止は即時
            'max_angular': 0.8,                # [rad/s]
            'stop_dist': 0.45,                 # [m] URG からこの距離以内に物があれば止まる
            'slow_dist': 1.0,                  # [m] 止まる距離の手前この範囲で減速する
            'half_width': 0.25,                # [m] 前方の帯の半幅 (ロボットの半幅 + 余裕)
            'min_creep': 0.15,                 # [m/s] 減速中の最低速度 (止まる距離までは進む)
            'arrive_radius': 0.4,              # [m] サブゴール以外のノードは、これ以内で通過とする
            'arrive_radius_subgoal': 0.25,     # [m] サブゴールはこれ以内で止まる
            'max_start_dist': 2.0,             # [m] 最寄りのノードがこれより遠ければ始めない (odom の原点違いの検出)
            'blocked_timeout': 60.0,           # [s] 前方がこの時間ふさがったままなら一時停止にする
            'clear_hold': 1.0,                 # [s] 前方が空いてからこの時間たったら走り出す
            'stuck_sec': 20.0,                 # [s] 目標に近づかない時間がこれを超えたら一時停止にする
            'loop': False,
            'check_landmarks': 'stopped+passive',   # off | stopped (サブゴールだけ) | stopped+passive
            'stop_check_frames': 4,            # サブゴールで集める SAM3 のフレーム数
            'check_timeout': 8.0,              # [s] サブゴールで目印を待つ上限
            'detect_switch_sec': 1.0,          # プロンプトを変えてから、この時間の結果は捨てる
            'detect_min_score': 0.3,
            'sam3_prompts_topic': '/object_name_list',
            'sam3_objects_topic': '/sam3/objects',
            'sam3_list_topic': '/sam3/object_list',   # 撮影時刻 (header.stamp) を取る
            # 床 (SAM3 の floor) による針路の補正。off | log (記録だけ) | apply (角速度に足す)
            'floor_steer': 'log', 'floor_prompt': 'floor,paved path,walkway',   # 床。カンマ区切りで複数 (和集合)。floor だけだとレンガの道などが抜ける
             'floor_mask_topic': '/sam/mask',
            'color_info_topic': '/camera/camera/color/camera_info',
            'floor_camera_yaw': 0.0,     # 光学軸がロボットの前から回っている角度 [rad] (左 +)。tf が引けないときの値
            'floor_camera_yaw_auto': True,   # tf (joint_states から作られる) でカメラの向きを毎回引く
            'arm_base_frame': 'base_link', 'camera_frame': 'camera_color_optical_frame',
            # 窓方式: 走行予定の向きに床が続いていれば補正しない。途切れたら、予定の向きから ±floor_window_deg 以内の
            # 一番近い床の方向へ曲げる (広場・分岐でも、床の「一番広い方向」に引かれない)。bearing は従来の方式
            'floor_mode': 'window', 'floor_window_deg': 30.0, 'floor_margin_deg': 4.0, 'floor_skip_bottom': 0.25,
            'floor_gain': 0.8, 'floor_max_w': 0.5, 'floor_deadband': 0.05, 'floor_reach_frac': 0.35,
            'floor_max_age': 1.5, 'floor_log_sec': 1.0,
            # 見失ったとき (推定が低い・期待のノードと違う) に、止まってその場で回り、観察し直す。off | on
            'recover': 'on', 'recover_angles_deg': [60.0, -120.0, 180.0], 'recover_turn_rate': 0.5,
            'recover_frames': 4, 'recover_timeout': 8.0, 'recover_candidates': 4, 'recover_max_prompts': 12,
            'localize_scan': True,       # 止まったときの LiDAR の形も、ノード推定の観測に使う
            'frame_max_gap': 1.0,        # [s] 撮影時刻の姿勢が odom の記録から、これより離れていたら届いた時刻で代用
            'arm_base_offset': [0.0, 0.0, 0.0],
            # 終点の目印 (ガラス扉など) が見えたら止まる。空なら使わない (終点も odom の距離で止まる)。
            # odom は滑りで縮むので、距離で止まると手前で止まる。使うときは終点のノードにその目印が要る
            'goal_landmark': '', 'goal_area_frac': 0.14, 'goal_hits': 3, 'goal_min_progress': 0.6,
            'goal_creep_speed': 0.2,
            # 走行距離 (odom) の上限 = 経路の長さ × この倍率。超えたら一時停止 (暴走の歯止め)。0 で無効
            'max_path_factor': 0.0,
            # 起動時に「今いるのはノード N (その位置と向き)」と宣言する。odom の原点が地図と違うとき (Kobuki を
            # 再起動した、台車で運んだ) に、座標を地図に合わせる。-1 で使わない。走行中でなければ、patrol_cli の at N でもできる
            'start_node': -1,
            # Kobuki のバンパ・段差 (cliff)・車輪の浮きで止める (kobuki_ros_interfaces が要る。無ければ使えない)
            'kobuki_events': True,
            'control_hz': 10.0,
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        self.p = lambda k: self.get_parameter(k).value
        self.add_on_set_parameters_callback(self._check_params)

        self.graph_path = self._find_map()
        self.graph = TopoGraph.load(self.graph_path)
        self.map_root = os.path.dirname(self.graph_path)
        self.log_path = os.path.join(self.map_root, 'patrol_%s.jsonl'
                                     % datetime.now().strftime('%Y%m%d_%H%M%S'))
        self.guard_cfg = pc.ForwardGuard(
            stop_dist=float(self.p('stop_dist')), slow_dist=float(self.p('slow_dist')),
            half_width=float(self.p('half_width')), yaw_offset=float(self.p('scan_yaw_offset')))
        self.follow_cfg = pc.FollowParams(max_angular=float(self.p('max_angular')))

        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.cmd_pub = self.create_publisher(Twist, str(self.p('cmd_vel_topic')), 10)
        self.status_pub = self.create_publisher(String, '/vlm_topo_nav/nav_status', latched)
        self.prompts_pub = self.create_publisher(StringArray, str(self.p('sam3_prompts_topic')), 1)
        self.create_subscription(Odometry, str(self.p('odom_topic')), self._on_odom, 20)
        self.create_subscription(LaserScan, str(self.p('scan_topic')), self._on_scan,
                                 qos_profile_sensor_data)
        self.create_subscription(Twist, str(self.p('cmd_vel_topic')), self._on_cmd_vel, 10)
        self.create_subscription(String, str(self.p('sam3_objects_topic')), self._on_sam3, 5)
        # 画像の撮影時刻 (header.stamp) を取るため。/sam3/objects (JSON) の直前に同じフレームの分が出る
        self.create_subscription(Sam3ObjectArray, str(self.p('sam3_list_topic')), self._on_sam3_list, 5)
        self.goal_name = str(self.p('goal_landmark')).strip()
        if str(self.p('floor_steer')) != 'off' or self.goal_name:
            self.create_subscription(CameraInfo, str(self.p('color_info_topic')), self._on_cinfo, 1)
        if str(self.p('floor_steer')) != 'off':
            self.create_subscription(Image, str(self.p('floor_mask_topic')), self._on_mask, 2)
        self.create_subscription(String, '/vlm_topo_nav/nav_cmd', self._on_nav_cmd, 10)
        self.events_ok = False
        if bool(self.p('kobuki_events')) and BumperEvent is not None:
            self.create_subscription(BumperEvent, '/events/bumper', self._on_bumper, 10)
            self.create_subscription(CliffEvent, '/events/cliff', self._on_cliff, 10)
            self.create_subscription(WheelDropEvent, '/events/wheel_drop', self._on_wheel_drop, 10)
            self.events_ok = True
        elif bool(self.p('kobuki_events')):
            self.get_logger().warning('kobuki_ros_interfaces が無いので、バンパ・段差・車輪の浮きでは止まれません')

        self.pose = None               # 地図の座標系の姿勢 (odom に align を掛けたもの)
        self.odom_raw = None           # odom そのままの姿勢
        self.align = (0.0, 0.0, 0.0)   # (回転 [rad], 平行移動 x, y): 地図 = R(回転) * odom + 平行移動
        self.align_pending = int(self.p('start_node'))
        self.poses = pc.PoseBuffer(horizon=5.0, max_gap=float(self.p('frame_max_gap')))
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.cam_yaw = None            # (向き [rad], monotonic)。tf から
        self.last_scan = None          # 直近の停止中の LiDAR の形 (見失ったあとの推定でも使う)
        self.rec = None                # 観察し直しの進行
        self.scan_raw = None           # 直近の LaserScan (止まったときの形の記録に使う)
        self.mask = None               # (ID マスク, 画像の幅, 受信の monotonic)
        self.fx = None                 # 画像の幅 cinfo_w に対する横の焦点距離 [px]
        self.cinfo_w = None
        self.cinfo_h = None
        self.goal = None               # GoalSeek (終点の目印で止まる)。経路の終点にその目印があるときだけ
        self.path_start = 0.0          # 経路を始めた時点の path_len
        self.route_len = 0.0           # 経路の長さ (地図上) [m]
        self.odom_reached_goal = False
        self.floor = None              # (FloorGuide, monotonic, 撮影時の odom 姿勢)
        self.last_floor_log = 0.0
        self.frame_stamp = None        # 直近の /sam3/object_list の撮影時刻 [s]
        self.guard = None              # (GuardResult, monotonic)
        self.tracker = pc.OwnCmdTracker()
        self.state, self.reason = 'idle', ''
        self.route, self.idx, self.subgoals = [], 0, []
        self.sub_done = 0              # 着いたサブゴールの数 (再開のとき、残りを出すのに使う)
        self.loop = bool(self.p('loop'))
        self.v_prev = 0.0
        self.blocked_since = None
        self.clear_since = None
        self.best_dist, self.t_improve = None, 0.0
        self.check = None              # 目印の確認中の情報
        self.rf = None                 # 経路上の位置の推定 (RouteFilter)。確信できたずれのときだけ観察し直す。走り方は変えない
        self.path_len = 0.0            # odom で進んだ距離の合計 [m] (回転だけの間は増えない)
        self.path_mark = 0.0           # 推定を前に進めた時点の path_len
        self._last_xy = None
        self.last_status = 0.0
        self.last_tick = time.monotonic()
        self.dist, self.target = None, None
        self.create_timer(1.0 / float(self.p('control_hz')), self._tick)
        self._log('start', map=self.graph_path, nodes=len(self.graph.nodes),
                  speed=self.p('speed'), stop_dist=self.p('stop_dist'),
                  scan_yaw_offset=self.p('scan_yaw_offset'))
        self._status()
        self.get_logger().info(
            'map %s (%d nodes, %d edges). 速さ %.2f m/s, 停止距離 %.2f m (URG から), scan_yaw_offset %.2f。'
            ' コマンド: ros2 run vlm_topo_nav patrol_cli' % (
                self.graph_path, len(self.graph.nodes), len(self.graph.edges),
                float(self.p('speed')), float(self.p('stop_dist')),
                float(self.p('scan_yaw_offset'))))

    # ------------------------------------------------------------ 準備
    def _find_map(self):
        path = str(self.p('map_path'))
        if path:
            return path
        base = str(self.p('map_dir'))
        name = str(self.p('map_name'))
        if name:
            return os.path.join(base, name, 'graph.json')
        cands = [os.path.join(base, d, 'graph.json') for d in os.listdir(base)
                 if os.path.exists(os.path.join(base, d, 'graph.json'))]
        if not cands:
            raise RuntimeError('graph.json が %s の下にありません (map_name か map_path を指定)' % base)
        return max(cands, key=os.path.getmtime)

    def _check_params(self, params):
        for p in params:
            if p.name == 'speed':
                v = float(p.value)
                if not (0.0 < v <= float(self.p('max_speed_limit'))):
                    return SetParametersResult(
                        successful=False,
                        reason='speed は 0 より大きく %.2f m/s 以下' % float(self.p('max_speed_limit')))
        return SetParametersResult(successful=True)

    # ------------------------------------------------------------ callbacks
    def _on_odom(self, msg):
        q = msg.pose.pose.orientation
        raw = Pose2D(msg.pose.pose.position.x, msg.pose.pose.position.y,
                     yaw_from_quat(q.x, q.y, q.z, q.w))
        self.odom_raw = raw
        if self.align_pending >= 0 and self.state not in ACTIVE:
            self._align_to(self.align_pending)
            self.align_pending = -1
        pose = self._to_map(raw)
        self.pose = (pose, time.monotonic())
        if self._last_xy is not None:
            self.path_len += math.hypot(pose.x - self._last_xy[0], pose.y - self._last_xy[1])
        self._last_xy = (pose.x, pose.y)
        self.poses.add(msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9, pose)

    def _to_map(self, raw):
        th, tx, ty = self.align
        if th == 0.0 and tx == 0.0 and ty == 0.0:
            return raw
        c, sn = math.cos(th), math.sin(th)
        return Pose2D(c * raw.x - sn * raw.y + tx, sn * raw.x + c * raw.y + ty, pc.norm_angle(raw.yaw + th))

    def _align_to(self, node_id):
        """今の odom の姿勢が、地図のノード node_id の姿勢になるように、座標を合わせる。"""
        if self.odom_raw is None:
            self.get_logger().warning('odom がまだ来ていないので、at %s は後で行います' % node_id)
            self.align_pending = node_id
            return
        if node_id not in self.graph.nodes:
            self.get_logger().warning('ノード %s はありません' % node_id)
            return
        n = self.graph.nodes[node_id].pose
        r = self.odom_raw
        th = pc.norm_angle(n.yaw - r.yaw)
        c, sn = math.cos(th), math.sin(th)
        self.align = (th, n.x - (c * r.x - sn * r.y), n.y - (sn * r.x + c * r.y))
        self._last_xy = None                     # 座標が飛ぶので、走行距離の差分を取り直す
        self.poses.buf.clear()
        self.pose = (self._to_map(r), time.monotonic())
        self._log('align', node=node_id, odom=[round(r.x, 3), round(r.y, 3), round(math.degrees(r.yaw), 1)],
                  rotation_deg=round(math.degrees(th), 1), shift=[round(self.align[1], 3), round(self.align[2], 3)])
        self.get_logger().info('座標を合わせました: 今の位置をノード %d (%.1f, %.1f, %.0f°) とします (odom の回転 %.1f°)' % (
            node_id, n.x, n.y, math.degrees(n.yaw), math.degrees(th)))

    def _kobuki_stop(self, what):
        """バンパ・段差・車輪の浮き: 走行中なら、すぐ止めて一時停止にする。"""
        self._log('kobuki_event', what=what, state=self.state, pose=self._pose_dict())
        if self.state in ACTIVE:
            self._pause('Kobuki: %s' % what, publish_zero=True)
        else:
            self.get_logger().warning('Kobuki: %s (走行中ではないので記録だけ)' % what)

    def _on_bumper(self, msg):
        if msg.state == BumperEvent.PRESSED:
            self._kobuki_stop('バンパ (%s)' % {0: '左', 1: '中央', 2: '右'}.get(msg.bumper, msg.bumper))

    def _on_cliff(self, msg):
        if msg.state == CliffEvent.CLIFF:
            self._kobuki_stop('段差 (cliff %s)' % {0: '左', 1: '中央', 2: '右'}.get(msg.sensor, msg.sensor))

    def _on_wheel_drop(self, msg):
        if msg.state == WheelDropEvent.DROPPED:
            self._kobuki_stop('車輪が浮いた (%s)' % {0: '左', 1: '右'}.get(msg.wheel, msg.wheel))

    def _on_cinfo(self, msg):
        if msg.width > 0 and msg.k[0] > 0:
            self.fx, self.cinfo_w, self.cinfo_h = float(msg.k[0]), int(msg.width), int(msg.height)

    def _on_mask(self, msg):
        if msg.encoding not in ('16UC1', 'mono16') or msg.width == 0:
            return
        dt = np.dtype('>u2' if msg.is_bigendian else '<u2')
        arr = np.frombuffer(bytes(msg.data), dtype=dt).reshape(msg.height, msg.step // 2)[:, :msg.width]
        self.mask = (arr[::2, ::2], msg.width, time.monotonic())     # 計算を軽くするため間引く

    def _on_scan(self, msg):
        self.scan_raw = (list(msg.ranges), msg.angle_min, msg.angle_increment, msg.range_min, msg.range_max)
        res = self.guard_cfg.evaluate(msg.ranges, msg.angle_min, msg.angle_increment,
                                      msg.range_min, msg.range_max)
        self.guard = (res, time.monotonic())

    def _on_cmd_vel(self, msg):
        if self.state not in ACTIVE:
            return
        if not self.tracker.is_own(msg.linear.x, msg.angular.z, time.monotonic()):
            self._pause('keyop の操作を検出しました', publish_zero=True)

    def _on_sam3_list(self, msg):
        self.frame_stamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9

    def _floor_prompts(self):
        return [x.strip() for x in str(self.p('floor_prompt')).split(',') if x.strip()]

    def _update_floor(self, objs):
        """/sam/mask (直前に同じフレームの分が届く) の床の領域から、進める方向を出す。"""
        if str(self.p('floor_steer')) == 'off' or self.mask is None or self.fx is None:
            return
        arr, w, t = self.mask
        if time.monotonic() - t > 1.0:
            return
        fnames = {labeling.normalize_name(x) for x in self._floor_prompts()}
        ids = [int(o['id']) for o in objs if labeling.normalize_name(o.get('prompt', '')) in fnames and 'id' in o]
        if not ids:
            self.floor = (floorguide.FloorGuide(False), time.monotonic(), None)
            return
        fx = self.fx * (w / float(self.cinfo_w)) / 2.0           # 間引き (1/2) と画像の大きさの違いを反映
        g = floorguide.floor_guide(np.isin(arr, ids), fx, reach_frac=float(self.p('floor_reach_frac')),
                                   skip_bottom_frac=float(self.p('floor_skip_bottom')))
        pose = self.poses.at(self.frame_stamp) if self.frame_stamp is not None else None
        self.floor = (g, time.monotonic(), pose)

    def _update_goal(self, objs):
        if self.goal is None or self.state != 'running' or not self.cinfo_w:
            return
        if self.idx != len(self.route) - 1:
            return                                   # 終点に向かう区間だけ
        before = self.goal.state.reached
        st = self.goal.observe(objs, float(self.cinfo_w * self.cinfo_h), self._progress())
        if st.frac > 0.0:
            self._log('goal_seen', frac=round(st.frac, 3), hits=st.hits, progress=round(self._progress(), 2),
                      path=round(self.path_len - self.path_start, 1), pose=self._pose_dict())
        if st.reached and not before:
            self.get_logger().info('終点の「%s」が見えました (画像の %.0f%%): 止まります' % (self.goal_name, 100 * st.frac))

    def _on_sam3(self, msg):
        try:
            objs = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        if isinstance(objs, list):
            self._update_floor(objs)
            self._update_goal(objs)
        c = self.check
        if c is None or self.pose is None:
            return
        now = time.monotonic()
        if now < c['t_from']:
            return
        if isinstance(objs, list):
            # 撮影時刻の姿勢を使う (取れなければ、届いた時刻の姿勢で代用)
            pose = self.poses.at(self.frame_stamp) if self.frame_stamp is not None else None
            c['frames'].append((pose or self.pose[0], objs))

    def _on_nav_cmd(self, msg):
        toks = pc.parse_tokens(msg.data)
        if not toks:
            return
        cmd, args = toks[0].lower(), toks[1:]
        if cmd == 'go':
            self._start(args)
        elif cmd == 'loop':
            self.loop = (args[:1] == ['on'])
            self._log('loop', value=self.loop)
            self._status()
        elif cmd == 'speed':
            try:
                v = float(args[0])
            except (IndexError, ValueError):
                self.get_logger().warning('speed <m/s>')
                return
            res = self.set_parameters([Parameter('speed', Parameter.Type.DOUBLE, v)])[0]
            if res.successful:
                self._log('speed', value=v)
                self.get_logger().info('speed = %.2f m/s' % v)
            else:
                self.get_logger().warning('speed %.2f は受け付けられません: %s' % (v, res.reason))
            self._status()
        elif cmd == 'at':
            if self.state in ACTIVE:
                self.get_logger().warning('走行中は at できません。先に stop してください')
            else:
                try:
                    self._align_to(int(args[0]))
                except (IndexError, ValueError):
                    self.get_logger().warning('at <ノード番号>  (今の位置と向きをそのノードとして、座標を合わせる)')
        elif cmd == 'pause':
            if self.state in ACTIVE:
                self._pause('操作で一時停止', publish_zero=True)
        elif cmd == 'resume':
            self._resume()
        elif cmd == 'stop':
            self._finish('stopped', '操作で中止')
        else:
            self.get_logger().warning('不明なコマンド: %s (go / at / loop / speed / pause / resume / stop)' % cmd)

    # ------------------------------------------------------------ 開始・再開
    def _precheck(self):
        """走り出してよいか。ダメなら理由。"""
        now = time.monotonic()
        if self.pose is None or now - self.pose[1] > 1.0:
            return '/odom が来ていません (kobuki_node は起動していますか)'
        if self.guard is None or now - self.guard[1] > float(self.p('scan_max_age')):
            return '/scan が来ていません (URG は起動していますか)'
        if not self.guard[0].covered and not bool(self.p('require_scan_coverage')):
            if not getattr(self, '_warned_cover', False):
                self._warned_cover = True
                self.get_logger().error(
                    '!! 進行方向が URG の視野に入っていません。require_scan_coverage:=false なので走りますが、'
                    '前方の障害物では止まりません。keyop (スペース) で止められるようにしてください')
        elif not self.guard[0].covered:
            return ('進行方向 (前 ±30°) が URG の視野に入っていません。scan_yaw_offset (今 %.2f) か、'
                    'URG の取り付けの向きを確かめてください。このままでは前方の障害物を検出できないので走りません '
                    '(承知のうえで走るなら require_scan_coverage:=false)'
                    % float(self.p('scan_yaw_offset')))
        return ''

    def _plan(self, subgoals):
        route, err = pc.build_route(self.graph, self.pose[0], subgoals,
                                    float(self.p('max_start_dist')))
        return route, err

    def _start(self, tokens):
        if self.state in ACTIVE:
            self.get_logger().warning('走行中です。先に stop してください')
            return
        why = self._precheck()
        if why:
            return self._error(why)
        start, _ = self.graph.nearest(self.pose[0])
        goals, err = pc.resolve_subgoals(self.graph, tokens, start)
        if err or not goals:
            return self._error(err or 'サブゴールがありません (go <ノード番号か名前>...)')
        route, err = self._plan(goals)
        if err:
            return self._error(err)
        self.subgoals, self.sub_done = goals, 0
        self._begin(route, 'go', goals=goals)

    def _resume(self):
        if self.state != 'paused':
            self.get_logger().info('一時停止中ではありません (state=%s)' % self.state)
            return
        why = self._precheck()
        if why:
            return self._error(why)
        # 今の位置から、残りのサブゴールを引き直す (keyop で動かした後でも続けられる)
        remaining = self.subgoals[self.sub_done:] or self.subgoals
        route, err = self._plan(remaining)
        if err:
            return self._error(err)
        self._begin(route, 'resume', goals=remaining)

    def _new_filter(self):
        """今の経路 (ノード列) の上で、位置と滑りの率を推定するフィルタを作り直す。"""
        nodes = [n for n, _ in self.route]
        self.path_mark = self.path_len
        self.rf = None
        if len(nodes) >= 2:
            try:
                self.rf = RouteFilter(self.graph, nodes)
                self.rf.reset(0.0, 1.5)
            except Exception as e:   # 推定の不具合で走行を止めない
                self.get_logger().warning('RouteFilter を作れません: %s' % e)

    def _new_goal(self):
        """経路の終点の目印で止まる仕組みと、走行距離の上限の起点を作り直す。"""
        self.path_start = self.path_len
        self.odom_reached_goal = False
        pts = [self.pose[0]] + [self.graph.nodes[n].pose for n, _ in self.route] if self.pose else []
        self.route_len = sum(a.distance_to(b) for a, b in zip(pts, pts[1:]))
        self.goal = None
        if not self.goal_name or not self.route:
            return
        last = self.graph.nodes[self.route[-1][0]]
        key = labeling.normalize_name(self.goal_name)
        if not any(labeling.normalize_name(lm.name) == key for lm in last.landmarks):
            self.get_logger().warning('終点のノード %d に目印「%s」がありません: 終点も odom の距離で止まります'
                                      % (last.id, self.goal_name))
            return
        self.goal = goalseek.GoalSeek(
            self.goal_name, area_frac=float(self.p('goal_area_frac')), hits=int(self.p('goal_hits')),
            min_progress=float(self.p('goal_min_progress')), min_score=float(self.p('detect_min_score')))
        self.get_logger().info('終点では「%s」が画像の %.0f%% 以上で %d 回続けて見えたら止まります'
                               % (self.goal_name, 100 * self.goal.area_frac, self.goal.need_hits))

    def _progress(self):
        return (self.path_len - self.path_start) / max(self.route_len, 1.0)

    def _begin(self, route, event, goals):
        self.route, self.idx = route, 0
        self._new_filter()
        self._new_goal()
        self.v_prev = 0.0
        self.blocked_since = self.clear_since = None
        self.best_dist, self.t_improve = None, time.monotonic()
        self.state, self.reason = 'running', ''
        self._begin_check(self.route[0][0])
        self._log(event, goals=goals, route=[n for n, _ in route],
                  subgoal_flags=[s for _, s in route], pose=self._pose_dict())
        self.get_logger().info('%s: サブゴール %s、経路 %s' % (
            event, goals, ' -> '.join('%d%s' % (n, '*' if s else '') for n, s in route)))
        self._status(force=True)

    # ------------------------------------------------------------ 状態の変化
    def _pause(self, reason, publish_zero=False):
        self.state, self.reason = 'paused', reason
        self.check = None
        self.rec = None
        self.v_prev = 0.0
        if publish_zero:
            self._publish(0.0, 0.0)
        self._log('paused', reason=reason, pose=self._pose_dict(),
                  target=self.route[self.idx][0] if self.route and self.idx < len(self.route) else None)
        self.get_logger().warning('一時停止: %s (再開: patrol_cli で resume)' % reason)
        self._status(force=True)

    def _error(self, reason):
        self.reason = reason
        self.get_logger().error(reason)
        self._log('error', reason=reason)
        if self.state not in ACTIVE + ('paused',):
            self.state = 'error'
        self._status(force=True)

    def _finish(self, state, reason):
        if self.state in ACTIVE:
            self._publish(0.0, 0.0)
        self.state, self.reason = state, reason
        self.check = None
        self.v_prev = 0.0
        self._log(state, reason=reason, pose=self._pose_dict())
        self.get_logger().info('%s: %s' % (state, reason))
        self._status(force=True)

    # ------------------------------------------------------------ 制御
    def _tick(self):
        now = time.monotonic()
        dt = clamp_dt(now - self.last_tick)
        self.last_tick = now
        if self.state not in ACTIVE:
            self._status()
            return
        why = self._precheck()
        if why:   # odom か scan が途切れた: 止めて、戻ったら自動で続ける
            self._publish(0.0, 0.0)
            self.v_prev = 0.0
            if self.reason != why:
                self.get_logger().warning(why)
            self.reason = why
            self._status()
            return
        if self.state == 'checking':
            return self._tick_checking(now)
        if self.state == 'recovering':
            return self._tick_recovering(now)
        pose = self.pose[0]
        node_id, is_sub = self.route[self.idx]
        node = self.graph.nodes[node_id]
        target = (node.pose.x, node.pose.y)
        prev = None
        if self.idx > 0:
            pn = self.graph.nodes[self.route[self.idx - 1][0]].pose
            prev = (pn.x, pn.y)
        cap = float(self.p('max_path_factor'))
        if cap > 0.0 and self.path_len - self.path_start > cap * self.route_len:
            return self._pause('走行距離が経路の %.1f 倍 (%.0f m) を超えました (滑り・迷走?)'
                               % (cap, cap * self.route_len), publish_zero=True)
        seeking = self.goal is not None and self.idx == len(self.route) - 1
        if seeking:
            if self.goal.state.reached:
                self._publish(0.0, 0.0)
                return self._finish('done', '終点の「%s」が見えたので止まりました (走行 %.1f m、地図の経路 %.1f m)' % (
                    self.goal_name, self.path_len - self.path_start, self.route_len))
            # 終点のノードに odom で着いても止まらない。見えるまで同じ向きに進み続ける (距離の上限まで)
            prevs = [(self.graph.nodes[n].pose.x, self.graph.nodes[n].pose.y)
                     for n, _ in reversed(self.route[:self.idx])]
            target = goalseek.extended_target(prevs, target, node.pose.yaw, max(cap, 1.6) * self.route_len)
            if not self.odom_reached_goal and math.hypot(pose.x - node.pose.x, pose.y - node.pose.y) < \
                    float(self.p('arrive_radius_subgoal')):
                self.odom_reached_goal = True
                self._log('odom_reached_goal_node', node=node_id, progress=round(self._progress(), 2),
                          pose=self._pose_dict())
                self.get_logger().info('odom 上は終点に着きましたが、「%s」が見えるまで進みます' % self.goal_name)
        v, w, dist, err = pc.follow_cmd(pose, target, float(self.p('speed')), is_sub and not seeking,
                                        self.follow_cfg)
        if seeking and self.goal.state.near:
            v = min(v, float(self.p('goal_creep_speed')))    # ガラスは LiDAR に映りにくい。見えたらゆっくり
        self.dist, self.target = dist, node_id
        radius = float(self.p('arrive_radius_subgoal' if is_sub else 'arrive_radius'))
        if not seeking and (dist < radius or (not is_sub and pc.passed_node(pose, target, prev))):
            return self._arrive(node_id, is_sub, now)
        # 目標に近づいているか
        if self.best_dist is None or dist < self.best_dist - 0.1:
            self.best_dist, self.t_improve = dist, now
        elif now - self.t_improve > float(self.p('stuck_sec')) and self.state == 'running':
            return self._pause('%.0f 秒間、ノード %d に近づいていません (滑り・引っかかり?)'
                               % (float(self.p('stuck_sec')), node_id), publish_zero=True)
        # 前方の安全
        guard = self.guard[0]
        if v > 0.0:
            v = min(v, pc.guarded_speed(float(self.p('speed')), guard, float(self.p('min_creep'))))
            if guard.blocked:
                if self.blocked_since is None:
                    self.blocked_since = now
                    self._log('blocked', front=guard.min_dist, pose=self._pose_dict(), target=node_id)
                    self.get_logger().warning('前方 %.2f m に障害物: 停止します' % guard.min_dist)
                self.clear_since = None
                self.state = 'blocked'
                self.reason = '前方 %.2f m に障害物' % guard.min_dist
                self.v_prev = 0.0
                self._publish(0.0, 0.0)
                if now - self.blocked_since > float(self.p('blocked_timeout')):
                    self._pause('前方が %.0f 秒ふさがったままです' % float(self.p('blocked_timeout')),
                                publish_zero=False)
                self._status()
                return
        if self.state == 'blocked':       # 空いた: しばらく様子を見てから走り出す
            if self.clear_since is None:
                self.clear_since = now
            if now - self.clear_since < float(self.p('clear_hold')):
                self._publish(0.0, 0.0)
                return
            self._log('unblocked', waited=round(now - self.blocked_since, 1))
            self.get_logger().info('前方が空きました: 再開します')
            self.state, self.reason = 'running', ''
            self.blocked_since = self.clear_since = None
            self.best_dist, self.t_improve = dist, now
        w = self._floor_steer(w, v, now, err)
        # 加速は緩やかに、減速・停止は即時
        v = min(v, self.v_prev + float(self.p('accel')) * dt)
        self.v_prev = v
        self._publish(v, w)
        self._status()

    # ------------------------------------------------------------ 見失ったときの観察し直し
    def _recover_names(self, expected, loc):
        """観察し直しで探す名前: 期待のノードと、今の推定で確率の高い上位のノードの目印 (名前の重複は除く)。"""
        ids = [expected.id] + [i for i in (loc.get('node'), loc.get('second')) if i is not None]
        names, seen_ids = [], set()
        for i in ids:
            if i in seen_ids or i not in self.graph.nodes:
                continue
            seen_ids.add(i)
            if len(seen_ids) > int(self.p('recover_candidates')) + 1:
                break
            for lm in self.graph.nodes[i].landmarks:
                n = labeling.normalize_name(lm.name)
                if n not in names:
                    names.append(n)
        return names[:int(self.p('recover_max_prompts'))]

    def _begin_recover(self, expected, loc):
        names = self._recover_names(expected, loc)
        if not names or self.pose is None:
            return self._pause('見失いました (推定ノード %s、期待 %d)。観察し直す目印がありません' % (loc['node'], expected.id),
                               publish_zero=True)
        pose = self.pose[0]
        angles = [math.radians(float(a)) for a in self.p('recover_angles_deg')]
        targets, cum = [], 0.0
        for a in angles:                       # 度数は、前の向きからの回転量。絶対の向きに直す
            cum += a
            targets.append(pc.norm_angle(pose.yaw + cum))
        self.prompts_pub.publish(StringArray(data=names + self._floor_prompts()))
        self.rec = {'expected': expected.id, 'names': names, 'targets': targets, 'k': -1, 'phase': 'turn',
                    'seen': set(), 'queried': False, 'frames': [], 'start_yaw': pose.yaw,
                    'loc': loc, 'scan': self.last_scan, 'deadline': time.monotonic() + 60.0,
                    'first': True}
        self.state, self.reason = 'recovering', '見失い: その場で回って観察し直します'
        self.v_prev = 0.0
        self.check = None
        self._publish(0.0, 0.0)
        self._log('recover_start', expected=expected.id, estimated=loc['node'], prob=loc['prob'],
                  names=names, headings_deg=[round(math.degrees(t), 1) for t in targets],
                  pose=self._pose_dict())
        self.get_logger().warning('見失いました (推定ノード %s、確率 %.2f、期待 %d)。その場で回って %s を探します'
                                  % (loc['node'], loc['prob'], expected.id, ', '.join(names)))
        # 向きを変える前に、今の向きでも集める
        self._collect_start(time.monotonic())
        self._status(force=True)

    def _collect_start(self, now):
        r = self.rec
        r['phase'] = 'collect'
        r['t_from'] = now + float(self.p('detect_switch_sec')) if r['first'] else now + 0.4
        r['first'] = False
        r['frames'] = []
        r['t_end'] = now + float(self.p('recover_timeout'))
        self.check = {'node': None, 'frames': r['frames'], 't_from': r['t_from'], 'names': r['names']}

    def _tick_recovering(self, now):
        r = self.rec
        if r is None or now > r['deadline']:
            self.check = None
            return self._pause('観察し直しが終わりません', publish_zero=True)
        if r['phase'] == 'collect':
            self._publish(0.0, 0.0)
            if len(r['frames']) >= int(self.p('recover_frames')) or now > r['t_end']:
                self._collect_done()
                r['k'] += 1
                if r['k'] >= len(r['targets']):
                    return self._finish_recover()
                r['phase'] = 'turn'
            self._status()
            return
        # 向きを変える (その場旋回。前進はしない)
        pose = self.pose[0]
        err = pc.norm_angle(r['targets'][r['k']] - pose.yaw)
        if abs(err) < math.radians(4.0):
            self._publish(0.0, 0.0)
            return self._collect_start(now)
        rate = min(float(self.p('recover_turn_rate')), max(0.2, abs(1.5 * err)))
        self._publish(0.0, math.copysign(rate, err))
        self._status()

    def _collect_done(self):
        """今の向きで集めたフレームで、探した名前のうち見えたものを数える。"""
        r = self.rec
        class _N:                                  # evaluate_landmarks に渡すための、名前だけの仮のノード
            landmarks = [Landmark(name=n) for n in r['names']]
        res = pc.evaluate_landmarks(_N, r['frames'], tuple(float(v) for v in self.p('arm_base_offset')),
                                    float(self.p('detect_min_score')))
        r['seen'].update(res['seen'])
        if res['frames'] > 0:
            r['queried'] = True
        self._log('recover_look', heading_deg=round(math.degrees(self.pose[0].yaw), 1),
                  frames=res['frames'], seen=res['seen'], not_seen=res['not_seen'])
        self.check = None

    def _finish_recover(self):
        r = self.rec
        self.check = None
        self._publish(0.0, 0.0)
        seen = sorted(r['seen'])
        not_seen = sorted(set(r['names']) - r['seen']) if r['queried'] else []
        if not r['queried']:
            return self._pause('見失いました。観察し直しで、SAM3 の結果が来ませんでした', publish_zero=True)
        if self.rf is None:
            return self._pause('観察し直せません (経路の推定がありません)', publish_zero=True)
        # 見回した全体の結果を観測として足す。LiDAR の形は、最初の向きのものだけ使う
        est = self.rf.observe(seen, not_seen, r['scan'])
        out = {'expected': r['expected'], 'node': est.node, 'prob': round(est.prob, 3), 'confident': est.confident,
               'ambiguous': est.ambiguous, 'rate': round(est.rate, 3), 'spread': round(est.spread, 2),
               'seen': seen, 'not_seen': not_seen}
        self._log('recover_done', **out)
        # 元の向きへ戻る必要はない (次の経路は、今の位置と向きから引く)
        self.rec = None
        if est.confident and est.node == r['expected']:
            self.get_logger().info('観察し直して、ノード %d にいると確認できました (確率 %.2f)。続けます' % (est.node, est.prob))
            self.state, self.reason = 'running', ''
            return self._advance()
        if est.confident:
            return self._pause('観察し直した結果、ノード %s にいる可能性が高いです (確率 %.2f、期待は %d)。'
                               '位置が地図とずれています。確認して resume してください' % (est.node, est.prob, r['expected']))
        return self._pause('観察し直しても、どのノードか決められません (最有力 %s、確率 %.2f)。'
                           '場所を確認して resume するか、stop してください' % (est.node, est.prob))

    def _camera_yaw(self, now):
        """光学軸がロボットの前から回っている角度 [rad]。tf (joint_states 由来) から。引けなければ固定値。"""
        fixed = float(self.p('floor_camera_yaw'))
        if not bool(self.p('floor_camera_yaw_auto')):
            return fixed
        if self.cam_yaw is not None and now - self.cam_yaw[1] < 0.5:
            return self.cam_yaw[0]
        try:
            t = self.tf_buffer.lookup_transform(str(self.p('arm_base_frame')), str(self.p('camera_frame')),
                                                rclpy.time.Time())
        except Exception:
            return fixed
        q = t.transform.rotation
        yaw = floorguide.optical_axis_yaw(q.x, q.y, q.z, q.w)
        if yaw is None:
            return fixed
        yaw = pc.norm_angle(yaw + float(self.p('arm_base_offset')[2]))   # アームの base_link の取り付けの向き
        self.cam_yaw = (yaw, now)
        return yaw

    def _floor_steer(self, w, v, now, err=0.0):
        """床の見え方から出した針路の補正。log のときは記録だけで、w は変えない。"""
        mode = str(self.p('floor_steer'))
        if mode == 'off' or self.floor is None:
            return w
        g, t, _ = self.floor
        if now - t > float(self.p('floor_max_age')):
            return w
        cam = self._camera_yaw(now)
        offset = None
        if str(self.p('floor_mode')) == 'window':
            # 走行予定の向き (ロボット基準 err) を、カメラの光学軸基準にして、そこに床が続くかを見る
            offset = floorguide.window_offset(g, err - cam, math.radians(float(self.p('floor_window_deg'))),
                                              math.radians(float(self.p('floor_margin_deg'))))
            gain, cap = float(self.p('floor_gain')), float(self.p('floor_max_w'))
            corr = 0.0 if offset is None else max(-cap, min(cap, gain * offset))
        else:
            corr = floorguide.steer_correction(g, float(self.p('floor_gain')), float(self.p('floor_max_w')),
                                               float(self.p('floor_deadband')), cam)
        if v > 0.0 and now - self.last_floor_log >= float(self.p('floor_log_sec')):
            self.last_floor_log = now
            self._log('floor', camera_yaw_deg=round(math.degrees(self._camera_yaw(now)), 1), ok=g.ok, bearing_deg=round(math.degrees(g.bearing), 1),
                      width=round(g.width_frac, 2), floor=round(g.floor_frac, 2),
                      ahead=round(g.ahead_frac, 2), correction=round(corr, 3), w_cmd=round(w, 3),
                      offset_deg=None if offset is None else round(math.degrees(offset), 1), heading_err_deg=round(math.degrees(err), 1),
                      applied=(mode == 'apply'), pose=self._pose_dict(), target=self.target)
        if mode == 'apply' and v > 0.0:
            return w + corr
        return w

    def _arrive(self, node_id, is_sub, now):
        node = self.graph.nodes[node_id]
        pose = self.pose[0]
        err = pose.distance_to(node.pose)
        if is_sub:
            self.sub_done += 1
        if is_sub and self._check_enabled('stopped') and self.check is not None \
                and self.check['node'] == node_id and node.landmarks:
            # 止まって、目印を確かめる
            self.state = 'checking'
            self.v_prev = 0.0
            self.check['t_from'] = now + 0.3
            self.check['frames'] = []
            self.check['deadline'] = now + float(self.p('check_timeout'))
            self.check['arrival_error'] = err
            self._publish(0.0, 0.0)
            self.get_logger().info('サブゴール %d に着きました (誤差 %.2f m)。目印を確かめます' % (node_id, err))
            self._status(force=True)
            return
        if self.check is not None and self.check['node'] == node_id and node.landmarks \
                and self._check_enabled('passive'):
            self._finish_check(node, 'passive', err)
        else:
            self._log('node_reached', node=node_id, subgoal=is_sub, mode='no_check',
                      arrival_error=round(err, 3), pose=self._pose_dict())
        if is_sub:
            self.get_logger().info('サブゴール %d に着きました (誤差 %.2f m)' % (node_id, err))
        self._advance()

    def _tick_checking(self, now):
        self._publish(0.0, 0.0)
        c = self.check
        done = len(c['frames']) >= int(self.p('stop_check_frames')) or now > c['deadline']
        if not done:
            self._status()
            return
        node = self.graph.nodes[c['node']]
        loc = self._finish_check(node, 'stopped', c.get('arrival_error', 0.0))
        self.state = 'running'
        if loc and str(self.p('recover')) == 'on' and (loc['confident'] and loc['node'] != node.id):
            return self._begin_recover(node, loc)
        self._advance()

    def _advance(self):
        self.idx += 1
        self.best_dist, self.t_improve = None, time.monotonic()
        if self.idx >= len(self.route):
            if self.loop and self.subgoals:
                route, err = self._plan(self.subgoals)
                if err:
                    return self._finish('error', err)
                self._log('loop_again', route=[n for n, _ in route])
                self.route, self.idx, self.sub_done = route, 0, 0
                self._new_filter()
                self._new_goal()
                self.get_logger().info('巡回を続けます: 経路 %s' % [n for n, _ in route])
            else:
                return self._finish('done', '全サブゴールに着きました')
        self._begin_check(self.route[self.idx][0])
        self._status(force=True)

    # ------------------------------------------------------------ 目印の確認
    def _check_enabled(self, kind):
        mode = str(self.p('check_landmarks'))
        return mode != 'off' and (kind in mode)

    def _begin_check(self, node_id):
        node = self.graph.nodes[node_id]
        names = []
        for lm in node.landmarks:
            if lm.name not in names:
                names.append(lm.name)
        prompts = list(names)
        if str(self.p('floor_steer')) != 'off':
            for fp in self._floor_prompts():
                if labeling.normalize_name(fp) not in [labeling.normalize_name(x) for x in prompts]:
                    prompts.append(fp)           # 床は走行中ずっと見る
        if self.goal is not None and labeling.normalize_name(self.goal_name) not in \
                [labeling.normalize_name(x) for x in prompts]:
            prompts.append(self.goal_name)           # 終点の目印は、終点に向かう間ずっと探す
        if prompts:
            self.prompts_pub.publish(StringArray(data=prompts))
        if str(self.p('check_landmarks')) == 'off' or not names:
            self.check = None
            return
        self.check = {'node': node_id, 't_from': time.monotonic() + float(self.p('detect_switch_sec')),
                      'frames': [], 'names': names}

    def _finish_check(self, node, mode, arrival_error):
        c = self.check
        offset = tuple(float(v) for v in self.p('arm_base_offset'))
        res = pc.evaluate_landmarks(node, c['frames'], offset, float(self.p('detect_min_score')))
        loc = self._localize(res, mode)
        self._log('node_reached', node=node.id, subgoal=(mode == 'stopped'), mode=mode,
                  arrival_error=round(arrival_error, 3), pose=self._pose_dict(), localize=loc, **res)
        text = '目印 [%s] 見えた: %s / 見えず: %s / 不明: %s' % (
            mode, ', '.join(res['seen']) or '-', ', '.join(res['not_seen']) or '-',
            ', '.join(res['unknown']) or '-')
        if res['deltas']:
            text += ' / 位置のずれ: ' + ', '.join('%s %.2f m' % (n, d[2]) for n, d in res['deltas'].items())
        self.get_logger().info('ノード %d: %s (フレーム %d)' % (node.id, text, res['frames']))
        if loc:
            self.get_logger().info('推定: ノード %s (確率 %.2f、位置の広がり %.1f m、滑りの率 %.2f)%s、期待は %d' % (
                loc['node'], loc['prob'], loc['spread'], loc['rate'],
                ' 確信' if loc['confident'] else (' 割れている' if loc['ambiguous'] else ' 確信できない'), node.id))
        self.check = None
        return loc

    def _localize(self, res, mode='passive'):
        """目印の見え方 (と、止まったときの LiDAR の形) で、経路上の位置を推定する。記録だけで、走り方は変えない。

        passive (走りながら) は、見えたものだけを証拠にする (通り過ぎる間のフレームは少なく、「見えなかった」は弱い)。
        """
        try:
            if self.rf is None or self.pose is None:
                return None
            self.rf.move(self.path_len - self.path_mark)
            self.path_mark = self.path_len
            scan = None
            if mode == 'stopped' and bool(self.p('localize_scan')) and self.scan_raw is not None:
                r, amin, inc, rmin, rmax = self.scan_raw     # 止まっているときだけ (人や動く物の影響を減らす)
                scan = scanfeat.scan_summary(r, amin, inc, rmin, rmax, float(self.p('scan_yaw_offset')))
            not_seen = res['not_seen'] if mode == 'stopped' else []
            if res['seen'] or not_seen or scan:
                est = self.rf.observe(res['seen'], not_seen, scan)
            else:
                est = self.rf.estimate()          # フレームが無い (unknown) ときは観測しない
            self.last_scan = scan
            return {'node': est.node, 'prob': round(est.prob, 3), 's': round(est.s, 2), 'spread': round(est.spread, 2),
                    'rate': round(est.rate, 3), 'confident': est.confident, 'ambiguous': est.ambiguous,
                    'second': est.second, 'second_prob': round(est.second_prob, 3)}
        except Exception as e:   # 推定の不具合で走行を止めない
            self.get_logger().warning('localize failed: %s' % e)
            return None

    # ------------------------------------------------------------ 出力
    def _publish(self, v, w):
        self.tracker.sent_cmd(v, w, time.monotonic())
        msg = Twist()
        msg.linear.x, msg.angular.z = float(v), float(w)
        self.cmd_pub.publish(msg)

    def _pose_dict(self):
        if self.pose is None:
            return None
        p = self.pose[0]
        return {'x': round(p.x, 3), 'y': round(p.y, 3), 'yaw_deg': round(math.degrees(p.yaw), 1)}

    def _log(self, event, **kw):
        rec = {'t': datetime.now().isoformat(timespec='milliseconds'), 'event': event}
        rec.update(kw)
        try:
            with open(self.log_path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + '\n')
        except OSError as e:
            self.get_logger().warning('log write failed: %s' % e)

    def _status(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_status < 1.0:
            return
        self.last_status = now
        guard = self.guard[0] if self.guard else None
        st = {'state': self.state, 'reason': self.reason, 'speed': float(self.p('speed')),
              'loop': self.loop, 'subgoals': self.subgoals,
              'route': [n for n, _ in self.route], 'idx': self.idx,
              'target': self.target if self.state in ACTIVE else None,
              'dist': round(self.dist, 2) if self.dist is not None else None,
              'front_min': round(guard.min_dist, 2) if guard and guard.min_dist is not None else None,
              'map': self.graph_path, 'nodes': len(self.graph.nodes), 'log': self.log_path}
        self.status_pub.publish(String(data=json.dumps(st, ensure_ascii=False)))


def clamp_dt(dt):
    return max(0.01, min(0.5, dt))


def main(args=None):
    rclpy.init(args=args)
    node = Patrol()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        # 終了時は止める (走行中だった場合)
        if node.state in ACTIVE and rclpy.ok():
            node._publish(0.0, 0.0)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
