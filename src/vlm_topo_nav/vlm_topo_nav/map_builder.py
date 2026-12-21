#!/usr/bin/env python3
"""地図作り: keyop で走らせながら、地点 (ノード) とそのつながり (エッジ) を記録する。

ノードを作るタイミング
  - 自動: 最後に記録した地点から node_spacing [m] 離れたとき (auto_capture)。
          既存ノードの revisit_radius 以内なら新しく作らず、そのノードへつなぐだけ。
  - 手動: /vlm_topo_nav/capture (std_msgs/String) を受けたとき (builder_cli の Enter)。
          文字列は VLM へのヒント (空でよい)。
1 ノードの記録 (どちらも同じ)
  1. /odom の速度がほぼ 0 になるまで待つ (動いている間は撮らない。状態は waiting_stop)
  2. LiDAR (/scan) の形の特徴 (方向ごとの空き・開口部・間引いた距離) を取る
  3. iPhone の VLM に画像を見せ、場所の名前・説明・目印になる物の名前・表示の文字 (signs) を答えさせる
  4. その名前 (+ floor) を SAM3 (/object_name_list) に渡し、/sam3/objects から位置を集める
  5. 画像を保存し、ノードを追加して直前のノードとつなぎ、graph.json を保存する
再訪 (既存ノードの revisit_radius 以内に来た) のとき (revisit_observe)
  止まるのを待って、LiDAR の特徴を取り、そのノードの目印を SAM3 で探し直す (VLM は使わない)。
  目印ごとに「見えた / 見えなかった」回数を数え、ノードの visits に残す。
  止まらずにノードから離れたら見直しは飛ばす (つなぐだけ)。

入力:  /odom (nav_msgs/Odometry), カメラ画像, /sam3/objects (String JSON), /sam3/object_list
       /vlm_topo_nav/capture (std_msgs/String)  手動記録 (中身はヒント)
       /vlm_topo_nav/auto    (std_msgs/Bool)    距離による自動記録の有効/無効
出力:  /vlm_topo_nav/status  (String JSON, latched)
       /vlm_topo_nav/graph   (String JSON, latched)  地図全体
       /vlm_topo_nav/markers (visualization_msgs/MarkerArray, latched)  RViz 表示用
       <map_dir>/<map_name>/graph.json と images/node_XXX.jpg
"""
import json
import math
import os
import queue
import threading
import time
from datetime import datetime

import rclpy
from geometry_msgs.msg import Point
from nav_msgs.msg import Odometry
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sam3_bridge.msg import Sam3ObjectArray, StringArray
from sensor_msgs.msg import CompressedImage, Image, LaserScan
from std_msgs.msg import Bool, Empty, String
from visualization_msgs.msg import Marker, MarkerArray

from vlm_agent.imageutil import to_jpeg
from vlm_topo_nav import handodom, labeling, scanfeat
from vlm_topo_nav.graph import (Landmark, Pose2D, StillDetector, TopoGraph, capture_trigger,
                                odom_position, yaw_from_quat)


class MapBuilder(Node):
    def __init__(self):
        super().__init__('vlm_topo_map_builder')
        defaults = {
            'map_dir': '/ros2_ws/maps/vlm_topo_nav',
            'map_name': '',                    # 空なら日時 (例: 20261129_153000)
            'resume': False,                   # 既存の graph.json に続けて書く (odom の原点が同じときだけ)
            'odom_topic': '/odom',
            # topic: /odom を使う (Kobuki を走らせて記録)。
            # manual: 人力 odom。台車で運びながら、人が測った距離と回転を builder_cli に入れる (Kobuki のバッテリが無いとき)。
            #         /odom は使わず、姿勢は入力の積み上げ。自動記録と、止まるまでの待ちと、再訪の自動判定はしない
            'odom_mode': 'topic',
            'frame': 'odom',
            'image_topic': '/camera/camera/color/image_raw',
            'image_topic_type': 'auto',        # auto | raw | compressed
            'auto_capture': True,
            'node_spacing': 2.0,               # [m] 自動で記録する最大間隔
            'node_yaw_deg': 45.0,              # [deg] この角度以上曲がったら記録 (0 以下で無効)
            'min_yaw_move_dist': 0.3,          # [m] 旋回トリガを発火させる最小移動距離
            'structure_trigger': True,         # LiDAR の開口部や空きの急変で自動記録する
            'min_structure_move_dist': 1.0,    # [m] 構造変化トリガを発火させる最小移動距離
            'structure_hold_sec': 1.0,         # [s] 構造変化がこの時間続いて初めて発火 (横切る人への誤反応防止)
            'structure_check_interval': 0.5,   # [s] LiDAR 構造変化をチェックする周期
            'structure_free_ratio': 2.0,       # 空き距離の急変とみなす倍率
            'structure_free_min_diff': 1.5,    # [m] 空き距離の急変とみなす最小差分
            'structure_free_cap': 8.0,         # [m] 空き距離の比較上限
            'revisit_radius': 0.6,             # [m] 既存ノードにこれより近ければ新しく作らない
            'revisit_yaw_deg': 60.0,           # [deg] 再訪とみなす向きの許容差 (180 以上で向き不問)
            'still_linear': 0.02,              # [m/s] これ以下を「止まっている」とする
            'still_angular': 0.05,             # [rad/s]
            'still_hold_sec': 0.5,             # 止まった状態がこの時間続いたら撮る
            'llm_request_topic': '/iphone_llm/request',
            'llm_response_topic': '/iphone_llm/response',
            'llm_timeout': 120.0,
            'llm_max_tokens': 200,
            'llm_temperature': 0.1,
            'llm_max_width': 640,
            'llm_retries': 1,                  # 応答が読めなかったときに聞き直す回数
            'max_objects': 6,
            'max_signs': 5,
            'ignore_objects': list(labeling.DEFAULT_IGNORE),
            'sam3_prompts_topic': '/object_name_list',
            'sam3_objects_topic': '/sam3/objects',
            'sam3_list_topic': '/sam3/object_list',
            'detect_frames': 4,                # この数のフレームを集めて代表を選ぶ
            'detect_timeout': 15.0,
            'detect_switch_sec': 1.5,          # プロンプトを変えてから、この時間の結果は捨てる (SAM3 確定待ち)
            # 検出が 1 つも無い結果だけ集まっても、この秒数 (プロンプトを渡してから) までは待つ。
            # SAM3 サーバが MODE=hybrid だと、プロンプトを変えて最初の約 5 秒は「検出 0 個」を返すため
            'detect_empty_wait': 7.0,
            'detect_wait_confirmed': True,     # SAM3 確定済み (confirmed=True) が来るまで待つ
            'detect_confirm_timeout': 4.5,     # [s] confirmed を待つ上限 (見つからない物で詰まらないため)
            'detect_min_score': 0.3,
            'detect_floor': True,
            'floor_prompt': 'floor',
            'floor_prompts': ['floor', 'pavement'],  # 屋内/屋外両対応の床プロンプト (空なら floor_prompt を使用)
            # SAM3 画像ゲート: 待機(走行)中に人・移動物を監視し、LiDAR 構造変化の誤検知を抑える
            'dynamic_gate_enable': True,
            'dynamic_gate_prompts': ['person'],
            'dynamic_gate_max_ratio': 0.12,    # 画像面積のこの割合以上なら LiDAR 構造変化を棄却
            'dynamic_gate_max_dist': 2.5,      # [m] 3D 距離がこの値以下でも LiDAR 構造変化を棄却 (0 以下で無効)
            'dynamic_gate_min_score': 0.3,
            'dynamic_gate_max_age': 2.0,
            # 位置の基準 (sam3_bridge_node の world_frame、アームの base_link) の、Kobuki
            # (odom の子フレーム) から見た [x, y, yaw]。base_footprint -> base_link の tf が無いので与える
            'arm_base_offset': [0.0, 0.0, 0.0],
            # LiDAR (URG)
            'scan_topic': '/scan',
            'scan_yaw_offset': 0.0,            # [rad] LiDAR の 0° がロボットの前から回っている角度 (左 +)
            'scan_max_age': 1.0,               # [s] これより古い scan は使わない
            'scan_step_deg': 2.0,              # 生の距離を残す間隔
            'scan_strip_width': 0.4,           # [m] 前/左/右/後の帯の幅 (ロボット幅)
            'scan_free_quantile': 0.1,         # 左前/右前の扇形で使う分位点
            'scan_min_valid_range': 0.25,      # [m] 機体の自己遮蔽を除外する最小有効距離
            'scan_ignore_sectors': [0.0, 0.0], # 支柱などの固定遮蔽角度 [lo1, hi1, lo2, hi2, ...] (lo==hi なら無視)
            'scan_open_depth': 2.0,            # [m] これより遠くまで抜けている所を開口部とみなす
            'scan_open_min_width': 0.6,        # [m] 開口部とみなす最小の幅
            'scan_open_max_gap': 2,            # 開口部内で許容する連続欠損点数
            # 再訪したときに止まって目印を探し直す
            'revisit_observe': True,
            'revisit_leave_margin': 0.4,       # [m] 止まる前に revisit_radius + これだけ離れたら見直さない
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        self.p = lambda k: self.get_parameter(k).value

        name = str(self.p('map_name')) or datetime.now().strftime('%Y%m%d_%H%M%S')
        self.map_root = os.path.join(str(self.p('map_dir')), name)
        self.graph_path = os.path.join(self.map_root, 'graph.json')
        os.makedirs(os.path.join(self.map_root, 'images'), exist_ok=True)
        if bool(self.p('resume')) and os.path.exists(self.graph_path):
            self.graph = TopoGraph.load(self.graph_path)
            self.get_logger().warning(
                'resumed %s (%d nodes). odom の原点が前回と同じでないと位置がずれます'
                % (self.graph_path, len(self.graph.nodes)))
        else:
            self.graph = TopoGraph(frame=str(self.p('frame')))

        self.cb = ReentrantCallbackGroup()
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.status_pub = self.create_publisher(String, '/vlm_topo_nav/status', latched)
        self.graph_pub = self.create_publisher(String, '/vlm_topo_nav/graph', latched)
        self.marker_pub = self.create_publisher(MarkerArray, '/vlm_topo_nav/markers', latched)
        self.llm_pub = self.create_publisher(String, str(self.p('llm_request_topic')), 10)
        self.prompts_pub = self.create_publisher(StringArray, str(self.p('sam3_prompts_topic')), 1)

        self.lock = threading.Lock()
        self.odom = None               # (Pose2D, linear, angular, monotonic)
        self.still = StillDetector(float(self.p('still_linear')), float(self.p('still_angular')),
                                   float(self.p('still_hold_sec')))
        self.manual_odom = str(self.p('odom_mode')) == 'manual'
        self.auto = bool(self.p('auto_capture')) and not self.manual_odom
        self.hand_pose = Pose2D(0.0, 0.0, 0.0)     # 人力 odom の今の姿勢 (manual のとき)
        self.pending_ops = []                      # 前の記録から入力された動き ([['t', 度], ['d', m]])
        self.current = None            # 今いる (最後に記録 / 再訪した) ノード id
        self.last_pose = None          # そのときの姿勢 (自動記録の距離・角度の基準)
        self.last_scan = None          # そのときの LiDAR 特徴 (構造変化トリガの基準)
        self.prev_odom_pose = None     # 直前 odom の姿勢 (エッジの道のり・累積旋回角を積算)
        self.seg_dist = 0.0            # 最後のノードからの累積走行距離 [m]
        self.seg_dyaw = 0.0            # 最後のノードからの累積旋回角 [rad]
        self.last_struct_check = 0.0   # LiDAR 構造変化チェックの最終時刻
        self.struct_since = None       # 構造変化が続いている開始時刻 (横切る人の誤反応防止)
        if self.manual_odom and self.graph.nodes:     # 続きから: 最後のノードの姿勢から人力 odom を始める
            last = self.graph.nodes[max(self.graph.nodes)]
            self.hand_pose = Pose2D(last.pose.x, last.pose.y, last.pose.yaw)
            self.odom = (self.hand_pose, 0.0, 0.0, time.monotonic())
            self.current, self.last_pose = last.id, self.hand_pose
            self.last_scan = last.scan
            self.get_logger().info('人力 odom: 最後のノード %d (%.2f, %.2f, %.0f°) から続けます'
                                   % (last.id, last.pose.x, last.pose.y, math.degrees(last.pose.yaw)))
        self.busy = False              # 記録中 (自動記録を重ねない)
        self.requests = queue.Queue()
        self.llm_waiting = {}
        self.llm_seq = 0
        self.det_frames = None         # 収集中なら [(monotonic, objs)]
        self.det_size = (0, 0)
        self.watch_sam3 = None         # 待機中の最新 SAM3 結果 (monotonic, objs): 画像ゲート用
        self.image = None
        self.scan = None               # (LaserScan, monotonic)

        if self.manual_odom:
            self.odom = (self.hand_pose, 0.0, 0.0, time.monotonic())
        else:
            self.create_subscription(Odometry, str(self.p('odom_topic')), self._on_odom, 20,
                                     callback_group=self.cb)
        self.create_subscription(String, str(self.p('llm_response_topic')), self._on_llm, 10,
                                 callback_group=self.cb)
        self.create_subscription(String, str(self.p('sam3_objects_topic')), self._on_sam3, 5,
                                 callback_group=self.cb)
        self.create_subscription(Sam3ObjectArray, str(self.p('sam3_list_topic')),
                                 self._on_sam3_list, 5, callback_group=self.cb)
        self.create_subscription(String, '/vlm_topo_nav/capture', self._on_capture, 10,
                                 callback_group=self.cb)
        self.create_subscription(Bool, '/vlm_topo_nav/auto', self._on_auto, 10,
                                 callback_group=self.cb)
        self.create_subscription(Empty, '/vlm_topo_nav/undo', self._on_undo, 10,
                                 callback_group=self.cb)
        self.create_subscription(LaserScan, str(self.p('scan_topic')), self._on_scan,
                                 qos_profile_sensor_data, callback_group=self.cb)
        topic = str(self.p('image_topic'))
        compressed = (str(self.p('image_topic_type')) == 'compressed' or
                      (str(self.p('image_topic_type')) == 'auto' and
                       topic.rstrip('/').endswith('compressed')))
        self.create_subscription(CompressedImage if compressed else Image, topic,
                                 lambda m, c=compressed: self._on_image(m, c),
                                 qos_profile_sensor_data, callback_group=self.cb)

        self.worker = threading.Thread(target=self._worker, daemon=True)
        self.worker.start()
        self._restore_watch_prompts()
        self._publish_graph()
        self._status('ready')
        self.get_logger().info('map: %s (auto_capture=%s, spacing=%.2f m). 手動記録: '
                               'ros2 run vlm_topo_nav builder_cli で Enter'
                               % (self.graph_path, self.auto, float(self.p('node_spacing'))))

    def _revisit_yaw_rad(self):
        deg = float(self.p('revisit_yaw_deg'))
        return None if deg >= 180.0 else math.radians(max(0.0, deg))

    def _node_yaw_rad(self):
        deg = float(self.p('node_yaw_deg'))
        return None if deg <= 0.0 else math.radians(deg)

    def _ignore_sectors(self):
        raw = list(self.p('scan_ignore_sectors') or [])
        out = []
        for i in range(0, len(raw) - 1, 2):
            lo, hi = float(raw[i]), float(raw[i + 1])
            if lo != hi:
                out.append((lo, hi))
        return out

    def _floor_prompts(self):
        if not bool(self.p('detect_floor')):
            return []
        raw = list(self.p('floor_prompts') or [])
        names = [labeling.normalize_name(str(x)) for x in raw]
        names = [n for n in names if n]
        if not names:
            fp = labeling.normalize_name(str(self.p('floor_prompt')))
            if fp:
                names = [fp]
        return names

    def _dynamic_gate_prompts(self):
        if not bool(self.p('dynamic_gate_enable')):
            return []
        return [labeling.normalize_name(str(x)) for x in (self.p('dynamic_gate_prompts') or [])
                if labeling.normalize_name(str(x))]

    def _restore_watch_prompts(self):
        """記録していない待機(走行)中、SAM3 に人・移動物監視プロンプトを戻す。"""
        prompts = self._dynamic_gate_prompts()
        if prompts:
            self.prompts_pub.publish(StringArray(data=prompts))

    def _dynamic_gate_blocked(self, now):
        """SAM3/YOLOE 画像ゲート: 人・移動物が大きく映っているか 3D 距離が近ければ True。"""
        prompts = self._dynamic_gate_prompts()
        if not prompts or self.watch_sam3 is None:
            return False, 0.0, None
        ts, objs = self.watch_sam3
        if now - ts > float(self.p('dynamic_gate_max_age')):
            return False, 0.0, None
        min_score = float(self.p('dynamic_gate_min_score'))
        w, h = self.det_size
        ratio = labeling.prompt_area_ratio(objs, prompts, w, h, min_score=min_score)
        dist = labeling.min_prompt_distance(objs, prompts, min_score=min_score)
        max_dist = float(self.p('dynamic_gate_max_dist'))
        by_ratio = ratio >= float(self.p('dynamic_gate_max_ratio'))
        by_dist = max_dist > 0.0 and dist is not None and dist <= max_dist
        return (by_ratio or by_dist), ratio, dist

    # ------------------------------------------------------------ callbacks
    def _on_odom(self, msg):
        q = msg.pose.pose.orientation
        pose = Pose2D(msg.pose.pose.position.x, msg.pose.pose.position.y,
                      yaw_from_quat(q.x, q.y, q.z, q.w))
        lin, ang = msg.twist.twist.linear.x, msg.twist.twist.angular.z
        now = time.monotonic()
        with self.lock:
            self.odom = (pose, lin, ang, now)
            if self.prev_odom_pose is not None:
                step_d = self.prev_odom_pose.distance_to(pose)
                if step_d < 1.0:
                    self.seg_dist += step_d
                    self.seg_dyaw += self.prev_odom_pose.yaw_diff_to(pose)
            self.prev_odom_pose = pose
            self.still.update(lin, ang, now)
            if not self.auto or self.busy:
                return
            if self.last_pose is None and self.graph.nodes and self.current is None:
                return   # resume 直後: 最初の手動記録で位置を決める
            scan_changed = False
            if (bool(self.p('structure_trigger')) and self.last_pose is not None and
                    self.last_scan is not None and
                    now - self.last_struct_check >= float(self.p('structure_check_interval')) and
                    self.last_pose.distance_to(pose) >= float(self.p('min_structure_move_dist'))):
                self.last_struct_check = now
                curr_scan = self._scan_features()
                if scanfeat.scan_structure_changed(
                        self.last_scan, curr_scan,
                        free_ratio_thresh=float(self.p('structure_free_ratio')),
                        free_min_diff=float(self.p('structure_free_min_diff')),
                        free_cap=float(self.p('structure_free_cap'))):
                    blocked, dyn_ratio, dyn_dist = self._dynamic_gate_blocked(now)
                    if blocked:
                        self.struct_since = None
                        dist_s = '%.2fm' % dyn_dist if dyn_dist is not None else '-'
                        self.get_logger().info(
                            'structure trigger suppressed by SAM3 dynamic gate '
                            '(ratio=%.2f, dist=%s)' % (dyn_ratio, dist_s))
                    else:
                        if self.struct_since is None:
                            self.struct_since = now
                        if now - self.struct_since >= float(self.p('structure_hold_sec')):
                            scan_changed = True
                else:
                    self.struct_since = None
            elif not bool(self.p('structure_trigger')):
                self.struct_since = None
            kind, nid, reason = capture_trigger(
                self.graph, pose, self.last_pose,
                float(self.p('node_spacing')), float(self.p('revisit_radius')),
                revisit_yaw_rad=self._revisit_yaw_rad(),
                yaw_spacing_rad=self._node_yaw_rad(),
                min_yaw_move_dist=float(self.p('min_yaw_move_dist')),
                scan_changed=scan_changed,
                min_scan_move_dist=float(self.p('min_structure_move_dist')),
                current_id=self.current)
            if kind == 'none':
                return
            if kind == 'revisit':
                prev = self.current
                pl, dy = self.seg_dist, self.seg_dyaw
                self.current, self.last_pose = nid, pose
                self.last_scan = self.graph.nodes[nid].scan
                self.seg_dist, self.seg_dyaw = 0.0, 0.0
                self.struct_since = None
                if prev is not None and prev != nid:
                    self.graph.connect(prev, nid, path_length=pl, delta_yaw=dy)
                    changed = True
                else:
                    changed = False
                self.busy = True
                self.requests.put({'trigger': 'revisit', 'hint': '', 'node': nid,
                                   'prev': prev, 'changed': changed,
                                   'observe': bool(self.p('revisit_observe'))})
            else:
                self.busy = True
                self.requests.put({'trigger': reason, 'hint': ''})
                return
        self.get_logger().info('revisit node %d (from %s, by %s)' % (nid, prev, reason))

    def _on_capture(self, msg):
        hint, ops, do_capture = msg.data, [], True
        if msg.data.startswith('{'):               # builder_cli (人力 odom): {"hint", "ops", "capture"}
            try:
                d = json.loads(msg.data)
                hint, ops, do_capture = str(d.get('hint', '')), d.get('ops') or [], bool(d.get('capture', True))
            except (json.JSONDecodeError, AttributeError):
                pass
        if ops:
            if not self.manual_odom:
                self.get_logger().warning('odom_mode が manual ではないので、距離・回転の入力は無視します')
            else:
                with self.lock:
                    if self.busy:
                        self.get_logger().warning('記録中です。距離・回転の入力は無視します (終わってからもう一度)')
                        return
                    self.hand_pose = handodom.apply_ops(self.hand_pose, [(str(k), float(v)) for k, v in ops])
                    self.pending_ops.extend([str(k), float(v)] for k, v in ops)
                    self.odom = (self.hand_pose, 0.0, 0.0, time.monotonic())
                self.get_logger().info('人力 odom: %s -> (%.2f, %.2f, %.0f°)' % (
                    handodom.ops_text(ops), self.hand_pose.x, self.hand_pose.y, math.degrees(self.hand_pose.yaw)))
        if not do_capture:
            self._status('moved', pose=[round(self.hand_pose.x, 2), round(self.hand_pose.y, 2),
                                        round(math.degrees(self.hand_pose.yaw), 1)])
            return
        with self.lock:
            self.busy = True
        self.requests.put({'trigger': 'manual', 'hint': hint})

    def _on_undo(self, _msg):
        with self.lock:
            self.busy = True
        self.requests.put({'trigger': 'undo', 'hint': ''})

    def _on_auto(self, msg):
        with self.lock:
            self.auto = bool(msg.data)
        self.get_logger().info('auto_capture = %s' % self.auto)
        self._status('ready')

    def _on_scan(self, msg):
        self.scan = (msg, time.monotonic())

    def _scan_features(self):
        """止まっている今の LiDAR の特徴。scan が無い・古いときは None。"""
        sc = self.scan
        if sc is None or time.monotonic() - sc[1] > float(self.p('scan_max_age')):
            return None
        m = sc[0]
        return scanfeat.scan_summary(
            list(m.ranges), m.angle_min, m.angle_increment, m.range_min, m.range_max,
            yaw_offset=float(self.p('scan_yaw_offset')), step_deg=float(self.p('scan_step_deg')),
            open_depth=float(self.p('scan_open_depth')),
            open_min_width=float(self.p('scan_open_min_width')),
            free_quantile=float(self.p('scan_free_quantile')),
            strip_width=float(self.p('scan_strip_width')),
            min_valid_range=float(self.p('scan_min_valid_range')),
            ignore_sectors=self._ignore_sectors(),
            open_max_gap=int(self.p('scan_open_max_gap')))

    def _on_image(self, msg, compressed):
        self.image = (msg, compressed)

    def _on_llm(self, msg):
        try:
            resp = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        with self.lock:
            slot = self.llm_waiting.get(resp.get('id'))
        if slot is not None:
            slot[1] = resp
            slot[0].set()

    def _on_sam3(self, msg):
        try:
            objs = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        objs = objs if isinstance(objs, list) else []
        now = time.monotonic()
        with self.lock:
            if self.det_frames is not None:
                self.det_frames.append((now, objs))
            else:
                self.watch_sam3 = (now, objs)

    def _on_sam3_list(self, msg):
        self.det_size = (int(msg.width), int(msg.height))

    # ------------------------------------------------------------ 記録
    def _worker(self):
        while rclpy.ok():
            try:
                req = self.requests.get(timeout=0.2)
            except queue.Empty:
                continue
            # 溜まった要求はまとめて 1 回 (手動・undo があれば優先)
            while not self.requests.empty():
                nxt = self.requests.get_nowait()
                if nxt['trigger'] in ('manual', 'undo'):
                    req = nxt
            try:
                if req['trigger'] == 'undo':
                    self._undo()
                elif req['trigger'] == 'revisit':
                    if req.get('observe', True):
                        self._observe_revisit(req['node'], req.get('prev'))
                    else:
                        if req.get('changed'):
                            self._save()
                        self._status('revisit', node=req['node'], connected_from=req.get('prev'))
                else:
                    self._capture(req['trigger'], req['hint'])
            except Exception as e:  # noqa: BLE001
                self.get_logger().error('capture failed: %s: %s' % (type(e).__name__, e))
                self._status('error', reason='%s: %s' % (type(e).__name__, e))
            finally:
                self._restore_watch_prompts()
                with self.lock:
                    self.busy = False

    def _capture(self, trigger, hint):
        if self.odom is None:
            raise RuntimeError('no odom on %s (is kobuki_node running?)' % self.p('odom_topic'))
        # 1. 止まるまで待つ
        announced = False
        while True:
            with self.lock:
                still = self.manual_odom or self.still.is_still(time.monotonic())
                pose = self.odom[0]
            if still:
                break
            if not announced:
                self.get_logger().info('[%s] 停止待ち: ロボットを止めてください' % trigger)
                self._status('waiting_stop', trigger=trigger)
                announced = True
            time.sleep(0.05)
        if trigger in ('distance', 'turn', 'structure'):
            exclude = self.current if trigger in ('turn', 'structure') else None
            nid_near, d_near = self.graph.nearest(pose, max_yaw_diff=self._revisit_yaw_rad(),
                                                  exclude_id=exclude)
            if nid_near is not None and d_near <= float(self.p('revisit_radius')):   # 止まるまでに既存ノードの近く (かつ近い向き) へ来た
                nid = nid_near
                with self.lock:
                    prev = self.current
                    pl, dy = self.seg_dist, self.seg_dyaw
                    self.current, self.last_pose = nid, pose
                    self.last_scan = self.graph.nodes[nid].scan
                    self.seg_dist, self.seg_dyaw = 0.0, 0.0
                    if prev is not None:
                        self.graph.connect(prev, nid, path_length=pl, delta_yaw=dy)
                if bool(self.p('revisit_observe')):
                    self._observe_revisit(nid, prev, already_still=True)
                else:
                    self._save()
                    self._status('revisit', node=nid, connected_from=prev)
                return
        nid = (max(self.graph.nodes) + 1) if self.graph.nodes else 0
        scan = self._scan_features()
        # 2. 画像を保存
        image_rel = self._save_image(nid)
        # 3. VLM にラベルを付けさせる
        self._status('labeling', trigger=trigger, node=nid)
        place, desc, names, signs, reply, err = self._label(hint)
        # 4. SAM3 で位置を確かめる
        prompts = list(names)
        floor_list = self._floor_prompts()
        for fp in floor_list:
            if fp not in prompts:
                prompts.append(fp)
        frames, det_note = [], ''
        if prompts:
            self._status('detecting', node=nid, prompts=prompts)
            frames, det_note = self._detect(prompts)
        agg = labeling.aggregate_detections(frames, prompts, float(self.p('detect_min_score')))
        offset = tuple(float(v) for v in self.p('arm_base_offset'))
        landmarks, missing = [], []
        for n in names:
            d = agg.get(n)
            if d is None:
                missing.append(n)
                continue
            pos = [round(float(v), 3) for v in d['pos']] if d.get('pos') else None
            landmarks.append(Landmark(name=n, score=round(d['score'], 3), pos_robot=pos,
                                      pos_odom=odom_position(pose, pos, offset),
                                      centroid_px=d.get('centroid'), count=d.get('count', 1),
                                      area_frac=self._area_frac(d.get('area'))))
        w, h = self.det_size
        fr = labeling.floor_ratio(frames, floor_list, w, h) if floor_list and frames else None
        if err:
            desc = (desc + ' ' if desc else '') + '(VLM error: %s)' % err
        if det_note:
            desc = (desc + ' ' if desc else '') + '(SAM3: %s)' % det_note
        # 5. ノードを追加してつなぐ
        with self.lock:
            node = self.graph.add_node(pose, trigger=trigger, place=place, description=desc,
                                       landmarks=landmarks, not_found=missing, floor_ratio=fr,
                                       image=image_rel, vlm_reply=reply, signs=signs, scan=scan,
                                       hand_ops=list(self.pending_ops) if self.manual_odom else [])
            self.pending_ops = []
            prev = self.current
            pl, dy = self.seg_dist, self.seg_dyaw
            if prev is not None:
                self.graph.connect(prev, node.id, path_length=pl, delta_yaw=dy)
            self.current, self.last_pose, self.last_scan = node.id, pose, scan
            self.seg_dist, self.seg_dyaw = 0.0, 0.0
            self.struct_since = None
        self._save()
        summary = ', '.join('%s%s' % (lm.name, '' if lm.pos_odom else '(no 3D)')
                            for lm in landmarks) or '-'
        self.get_logger().info(
            'node %d [%s] at (%.2f, %.2f, %.0f deg): place="%s" landmarks=%s not_found=%s floor=%s '
            'signs=%s scan=%s'
            % (node.id, trigger, pose.x, pose.y, math.degrees(pose.yaw), place, summary,
               missing or '-', fr, signs or '-', _scan_text(scan)))
        prev_node = self.graph.nodes.get(prev) if prev is not None else None
        same_pose = bool(self.manual_odom and prev_node is not None
                         and prev_node.pose.distance_to(node.pose) < 0.01)
        if same_pose:
            self.get_logger().warning('node %d は node %d と同じ位置です (距離 d を入力しましたか?)' % (node.id, prev))
        self._status('saved', same_pose=same_pose, node=node.id, place=place, landmarks=[lm.name for lm in landmarks],
                     not_found=missing, floor_ratio=fr, connected_to=prev, signs=signs,
                     scan=_scan_text(scan))

    def _observe_revisit(self, nid, prev, already_still=False):
        """既存ノード nid に戻ってきた: 止まったら LiDAR を取り、目印を SAM3 で探し直す。"""
        node = self.graph.nodes.get(nid)
        if node is None:
            return
        leave = float(self.p('revisit_radius')) + float(self.p('revisit_leave_margin'))
        announced = False
        while not already_still:
            with self.lock:
                still = self.manual_odom or self.still.is_still(time.monotonic())
                pose = self.odom[0]
            if still:
                break
            if pose.distance_to(node.pose) > leave:
                self.get_logger().info('revisit node %d: 止まらずに離れたので見直しは飛ばします' % nid)
                self._save()
                self._status('revisit', node=nid, connected_from=prev, skipped=True)
                return
            if not announced:
                self._status('waiting_stop', trigger='revisit', node=nid)
                announced = True
            time.sleep(0.05)
        with self.lock:
            pose = self.odom[0]
        # 停止までに大きく向きが変わっていれば、記録時と視野が違うため見直しを飛ばす
        max_yaw = self._revisit_yaw_rad()
        if max_yaw is not None and abs(node.pose.yaw_diff_to(pose)) > max_yaw:
            self.get_logger().info('revisit node %d: 向きが異なる (%.0f deg) ため見直しを飛ばします'
                                   % (nid, math.degrees(abs(node.pose.yaw_diff_to(pose)))))
            self._save()
            self._status('revisit', node=nid, connected_from=prev, skipped=True)
            return
        scan = self._scan_features()
        names = [lm.name for lm in node.landmarks]
        seen, missed = [], []
        if names:
            self._status('detecting', node=nid, prompts=names, trigger='revisit')
            frames, note = self._detect(names)
            agg = labeling.aggregate_detections(frames, names, float(self.p('detect_min_score')))
            if frames:   # SAM3 が動いていないときは「見えなかった」と数えない
                seen = [n for n in names if n in agg]
                missed = [n for n in names if n not in agg]
            elif note:
                self.get_logger().warning('revisit node %d: SAM3: %s' % (nid, note))
        with self.lock:
            self.graph.record_visit(nid, pose, seen, missed, scanfeat.compact(scan))
        self._save()
        self.get_logger().info('revisit node %d (from %s): seen=%s missed=%s scan=%s'
                               % (nid, prev, seen or '-', missed or '-', _scan_text(scan)))
        self._status('revisit', node=nid, connected_from=prev, seen=seen, missed=missed,
                     scan=_scan_text(scan))

    def _undo(self):
        """最後に追加したノードを取り消す。"""
        with self.lock:
            removed, fallback = self.graph.remove_last_node()
            if removed is None:
                self.get_logger().info('undo: 取り消せるノードがありません')
                self._status('ready')
                return
            self.current = fallback
            if fallback is not None and fallback in self.graph.nodes:
                self.last_pose = self.graph.nodes[fallback].pose
                self.last_scan = self.graph.nodes[fallback].scan
            else:
                self.last_pose = None
                self.last_scan = None
            self.seg_dist, self.seg_dyaw = 0.0, 0.0
            self.struct_since = None
        self._save()
        self.get_logger().info('undo: node %d ("%s") を取り消しました (current=%s)'
                               % (removed.id, removed.place, fallback))
        self._status('undone', removed=removed.id, place=removed.place)

    def _save_image(self, nid):
        img = self.image
        if img is None:
            return ''
        try:
            data = to_jpeg(img[0], img[1], int(self.p('llm_max_width')))
        except Exception as e:  # noqa: BLE001
            self.get_logger().warning('image save failed: %s' % e)
            return ''
        rel = os.path.join('images', 'node_%03d.jpg' % nid)
        with open(os.path.join(self.map_root, rel), 'wb') as f:
            f.write(data)
        return rel

    def _label(self, hint):
        """戻り値: (place, description, objects, signs, 生の応答, エラー文 or '')"""
        max_obj = int(self.p('max_objects'))
        max_signs = int(self.p('max_signs'))
        ignore = tuple(labeling.normalize_name(str(x))
                       for x in (self.p('ignore_objects') or [])
                       if labeling.normalize_name(str(x)))
        prompt = labeling.build_label_prompt(max_obj, hint)
        reply, err = '', ''
        for _ in range(1 + int(self.p('llm_retries'))):
            resp = self._ask_vlm(prompt)
            if not resp.get('ok'):
                err = 'request failed: %s' % resp.get('error')
                continue
            reply = resp.get('content', '')
            try:
                place, desc, names, signs = labeling.parse_label(
                    reply, max_obj, ignore=ignore, max_signs=max_signs)
                return place, desc, names, signs, reply, ''
            except labeling.LabelError as e:
                err = 'invalid reply: %s' % e
                prompt = labeling.build_label_prompt(max_obj, hint) + \
                    '\nYour previous reply could not be read (%s). Reply with JSON only.' % e
        self.get_logger().warning('VLM labeling failed: %s (reply: %r)' % (err, reply[:200]))
        return '', '', [], [], reply, err

    def _ask_vlm(self, prompt):
        with self.lock:
            self.llm_seq += 1
            rid = 'vlm_topo_nav-%d-%d' % (os.getpid(), self.llm_seq)
        req = {'id': rid, 'prompt': prompt, 'system': labeling.SYSTEM_PROMPT,
               'max_tokens': int(self.p('llm_max_tokens')),
               'temperature': float(self.p('llm_temperature')),
               'max_width': int(self.p('llm_max_width')),
               'image_topic': str(self.p('image_topic')),
               'image_topic_type': str(self.p('image_topic_type')), 'use_image': True}
        for attempt in range(5):
            ev = threading.Event()
            slot = [ev, None]
            with self.lock:
                self.llm_waiting[rid] = slot
            try:
                self.llm_pub.publish(String(data=json.dumps(req, ensure_ascii=False)))
                if not ev.wait(float(self.p('llm_timeout'))):
                    return {'ok': False, 'error': 'no reply from iphone_llm bridge in %.0fs '
                            '(is it running?)' % float(self.p('llm_timeout'))}
            finally:
                with self.lock:
                    self.llm_waiting.pop(rid, None)
            resp = slot[1] or {}
            if resp.get('ok') or 'busy' not in str(resp.get('error', '')):
                return resp
            time.sleep(1.0 + attempt)   # ブリッジが他の要求 (vlm_agent など) を処理中
        return resp

    def _area_frac(self, area):
        w, h = self.det_size
        if not area or not w or not h:
            return None
        return round(float(area) / float(w * h), 4)

    def _detect(self, prompts):
        """SAM3 にプロンプトを渡して、detect_frames 個の結果を集める。戻り値: (frames, 注記)

        detect_wait_confirmed が有効なら、SAM3 確定済み (confirmed=True) の検出が少なくとも 1 回
        届くまで最大 detect_confirm_timeout 秒まで待つ (プロンプト切替直後の空振り防止)。
        """
        switch = float(self.p('detect_switch_sec'))
        need = max(1, int(self.p('detect_frames')))
        wait_conf = bool(self.p('detect_wait_confirmed'))
        conf_deadline = float(self.p('detect_confirm_timeout'))
        with self.lock:
            self.det_frames = []
        t0 = time.monotonic()
        self.prompts_pub.publish(StringArray(data=prompts))
        deadline = t0 + float(self.p('detect_timeout'))
        try:
            while time.monotonic() < deadline:
                now = time.monotonic()
                with self.lock:
                    got = [objs for t, objs in self.det_frames if t >= t0 + switch]
                if len(got) >= need:
                    has_any = any(got)
                    has_confirmed = any(o.get('confirmed') for objs in got for o in objs)
                    empty_ok = has_any or now >= t0 + float(self.p('detect_empty_wait'))
                    conf_ok = (not wait_conf) or has_confirmed or (now - t0) >= conf_deadline
                    if empty_ok and conf_ok:
                        return got[-need:] if has_any else got, ''
                time.sleep(0.05)
        finally:
            with self.lock:
                self.det_frames = None
        if not got:
            return [], 'no result within %.0fs (is the SAM3 server / bridge running?)' \
                % float(self.p('detect_timeout'))
        return got, 'only %d/%d frames' % (len(got), need)

    # ------------------------------------------------------------ 出力
    def _save(self):
        with self.lock:
            self.graph.save(self.graph_path)
        self._publish_graph()

    def _publish_graph(self):
        with self.lock:
            d = self.graph.to_dict()
            d['current'] = self.current
            d['path'] = self.graph_path
        self.graph_pub.publish(String(data=json.dumps(d, ensure_ascii=False)))
        self.marker_pub.publish(self._markers())

    def _markers(self):
        frame = self.graph.frame
        arr = MarkerArray()
        clear = Marker()
        clear.action = Marker.DELETEALL
        arr.markers.append(clear)
        with self.lock:
            nodes = list(self.graph.nodes.values())
            edges = list(self.graph.edges)
            current = self.current
        for n in nodes:
            m = Marker()
            m.header.frame_id = frame
            m.ns, m.id, m.type, m.action = 'nodes', n.id, Marker.SPHERE, Marker.ADD
            m.pose.position.x, m.pose.position.y, m.pose.orientation.w = n.pose.x, n.pose.y, 1.0
            m.scale.x = m.scale.y = m.scale.z = 0.25
            m.color.a, m.color.g = 1.0, 0.8
            if n.id == current:
                m.color.r = 1.0
            arr.markers.append(m)
            t = Marker()
            t.header.frame_id = frame
            t.ns, t.id, t.type, t.action = 'labels', n.id, Marker.TEXT_VIEW_FACING, Marker.ADD
            t.pose.position.x, t.pose.position.y, t.pose.position.z = n.pose.x, n.pose.y, 0.4
            t.pose.orientation.w = 1.0
            t.scale.z = 0.15
            t.color.a = t.color.r = t.color.g = t.color.b = 1.0
            t.text = '%d: %s' % (n.id, n.place or '?')
            arr.markers.append(t)
            for i, lm in enumerate(n.landmarks):
                if not lm.pos_odom:
                    continue
                o = Marker()
                o.header.frame_id = frame
                o.ns, o.id, o.type, o.action = 'landmarks', n.id * 100 + i, Marker.CUBE, Marker.ADD
                o.pose.position.x, o.pose.position.y = lm.pos_odom[0], lm.pos_odom[1]
                o.pose.position.z, o.pose.orientation.w = 0.1, 1.0
                o.scale.x = o.scale.y = o.scale.z = 0.12
                o.color.a, o.color.b, o.color.r = 0.9, 1.0, 0.3
                arr.markers.append(o)
                ot = Marker()
                ot.header.frame_id = frame
                ot.ns, ot.id = 'landmark_labels', n.id * 100 + i
                ot.type, ot.action = Marker.TEXT_VIEW_FACING, Marker.ADD
                ot.pose.position.x, ot.pose.position.y = lm.pos_odom[0], lm.pos_odom[1]
                ot.pose.position.z, ot.pose.orientation.w = 0.3, 1.0
                ot.scale.z = 0.1
                ot.color.a, ot.color.b, ot.color.g, ot.color.r = 1.0, 1.0, 0.8, 0.6
                ot.text = lm.name
                arr.markers.append(ot)
        if edges:
            e = Marker()
            e.header.frame_id = frame
            e.ns, e.id, e.type, e.action = 'edges', 0, Marker.LINE_LIST, Marker.ADD
            e.pose.orientation.w = 1.0
            e.scale.x = 0.04
            e.color.a, e.color.g, e.color.b = 1.0, 0.6, 1.0
            pos = {n.id: n.pose for n in nodes}
            for ed in edges:
                for nid in (ed.a, ed.b):
                    e.points.append(Point(x=pos[nid].x, y=pos[nid].y, z=0.0))
            arr.markers.append(e)
        return arr

    def _status(self, state, **kw):
        with self.lock:
            kw.update(state=state, auto=self.auto, odom_mode='manual' if self.manual_odom else 'topic', nodes=len(self.graph.nodes),
                      edges=len(self.graph.edges), current=self.current, map=self.graph_path)
        self.status_pub.publish(String(data=json.dumps(kw, ensure_ascii=False, default=str)))


def _scan_text(scan):
    """ログ・状態表示用の短い要約 (前・左・右の空きと開口部の数)。"""
    if not scan:
        return 'none'
    f = scan.get('free', {})
    fmt = lambda v: '-' if v is None else '%.1f' % v  # noqa: E731
    return 'F%s L%s R%s open%d' % (fmt(f.get('front')), fmt(f.get('left')), fmt(f.get('right')),
                                   len(scan.get('openings') or []))


def main(args=None):
    rclpy.init(args=args)
    node = MapBuilder()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
