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

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rcl_interfaces.msg import SetParametersResult
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sam3_bridge.msg import StringArray
from sensor_msgs.msg import LaserScan
from std_msgs.msg import String

from vlm_topo_nav import patrol_core as pc
from vlm_topo_nav.graph import Pose2D, TopoGraph, yaw_from_quat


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
            'arm_base_offset': [0.0, 0.0, 0.0],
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
        self.create_subscription(String, '/vlm_topo_nav/nav_cmd', self._on_nav_cmd, 10)

        self.pose = None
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
        self.pose = (Pose2D(msg.pose.pose.position.x, msg.pose.pose.position.y,
                            yaw_from_quat(q.x, q.y, q.z, q.w)), time.monotonic())

    def _on_scan(self, msg):
        res = self.guard_cfg.evaluate(msg.ranges, msg.angle_min, msg.angle_increment,
                                      msg.range_min, msg.range_max)
        self.guard = (res, time.monotonic())

    def _on_cmd_vel(self, msg):
        if self.state not in ('running', 'blocked', 'checking'):
            return
        if not self.tracker.is_own(msg.linear.x, msg.angular.z, time.monotonic()):
            self._pause('keyop の操作を検出しました', publish_zero=True)

    def _on_sam3(self, msg):
        c = self.check
        if c is None or self.pose is None:
            return
        now = time.monotonic()
        if now < c['t_from']:
            return
        try:
            objs = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        if isinstance(objs, list):
            c['frames'].append((self.pose[0], objs))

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
        elif cmd == 'pause':
            if self.state in ('running', 'blocked', 'checking'):
                self._pause('操作で一時停止', publish_zero=True)
        elif cmd == 'resume':
            self._resume()
        elif cmd == 'stop':
            self._finish('stopped', '操作で中止')
        else:
            self.get_logger().warning('不明なコマンド: %s (go / loop / speed / pause / resume / stop)' % cmd)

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
        if self.state in ('running', 'blocked', 'checking'):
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

    def _begin(self, route, event, goals):
        self.route, self.idx = route, 0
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
        if self.state not in ('running', 'blocked', 'checking', 'paused'):
            self.state = 'error'
        self._status(force=True)

    def _finish(self, state, reason):
        if self.state in ('running', 'blocked', 'checking'):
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
        if self.state not in ('running', 'blocked', 'checking'):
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
        pose = self.pose[0]
        node_id, is_sub = self.route[self.idx]
        node = self.graph.nodes[node_id]
        target = (node.pose.x, node.pose.y)
        prev = None
        if self.idx > 0:
            pn = self.graph.nodes[self.route[self.idx - 1][0]].pose
            prev = (pn.x, pn.y)
        v, w, dist, err = pc.follow_cmd(pose, target, float(self.p('speed')), is_sub, self.follow_cfg)
        self.dist, self.target = dist, node_id
        radius = float(self.p('arrive_radius_subgoal' if is_sub else 'arrive_radius'))
        if dist < radius or (not is_sub and pc.passed_node(pose, target, prev)):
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
        # 加速は緩やかに、減速・停止は即時
        v = min(v, self.v_prev + float(self.p('accel')) * dt)
        self.v_prev = v
        self._publish(v, w)
        self._status()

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
        self._finish_check(node, 'stopped', c.get('arrival_error', 0.0))
        self.state = 'running'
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
        if str(self.p('check_landmarks')) == 'off' or not names:
            self.check = None
            return
        self.prompts_pub.publish(StringArray(data=names))
        self.check = {'node': node_id, 't_from': time.monotonic() + float(self.p('detect_switch_sec')),
                      'frames': [], 'names': names}

    def _finish_check(self, node, mode, arrival_error):
        c = self.check
        offset = tuple(float(v) for v in self.p('arm_base_offset'))
        res = pc.evaluate_landmarks(node, c['frames'], offset, float(self.p('detect_min_score')))
        self._log('node_reached', node=node.id, subgoal=(mode == 'stopped'), mode=mode,
                  arrival_error=round(arrival_error, 3), pose=self._pose_dict(), **res)
        text = '目印 [%s] 見えた: %s / 見えず: %s / 不明: %s' % (
            mode, ', '.join(res['seen']) or '-', ', '.join(res['not_seen']) or '-',
            ', '.join(res['unknown']) or '-')
        if res['deltas']:
            text += ' / 位置のずれ: ' + ', '.join('%s %.2f m' % (n, d[2]) for n, d in res['deltas'].items())
        self.get_logger().info('ノード %d: %s (フレーム %d)' % (node.id, text, res['frames']))
        self.check = None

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
              'target': self.target if self.state in ('running', 'blocked', 'checking') else None,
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
        if node.state in ('running', 'blocked', 'checking') and rclpy.ok():
            node._publish(0.0, 0.0)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
