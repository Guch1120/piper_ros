#!/usr/bin/env python3
"""上位層: iPhone 上の VLM に「次の 1 動作」を判断させ、下位層 (skill_server) に実行させる。

1 ステップ = 画像付きで iphone_llm ブリッジに問い合わせ -> 応答を検証・クランプ
           -> (mode に応じて承認) -> /vlm_agent/execute_skill -> 結果を履歴に積む。
VLM が done / fail を返すか、max_steps に達するか、/vlm_agent/stop で終了。
ただし fail は早すぎる諦めを防ぐため、
  - min_steps_before_fail 手より前の fail は受け付けず、「まず周りを見て」と返して続行 (全モード)
  - confirm モードで confirm_fail=true なら fail も承認を求め、却下されたら理由を返して続行

入力:  /vlm_agent/task (std_msgs/String)  タスク文。実行中は受け付けない
       /vlm_agent/stop (std_msgs/Empty)   即停止 (実行中のスキルもキャンセル)
       /vlm_agent/approve (std_srvs/SetBool)  confirm モードの承認 (true=実行, false=却下)
出力:  /vlm_agent/status   (String JSON, latched)  状態
       /vlm_agent/proposal (String JSON, latched)  承認待ちの提案 (confirm モード)
mode:  dry_run  判断して記録するだけ (動かさない。結果は "not executed" として履歴に積む)
       confirm  1 動作ごとに承認を待つ (既定)
       auto     判断したら即実行
"""
import json
import os
import threading
import time
from datetime import datetime

import rclpy
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage, Image
from std_msgs.msg import Empty, String
from std_srvs.srv import SetBool

from vlm_agent_interfaces.action import ExecuteSkill

from vlm_agent import core
from vlm_agent.imageutil import to_jpeg

MODES = ('dry_run', 'confirm', 'auto')


class Stopped(Exception):
    pass


class VlmAgent(Node):
    def __init__(self):
        super().__init__('vlm_agent')
        defaults = {
            'mode': 'confirm',
            'image_topic': '/camera/camera/color/image_raw',
            'image_topic_type': 'auto',        # auto | raw | compressed (ブリッジに渡す)
            'robot_description': (
                'The robot is a 6-DoF arm with a parallel gripper mounted on a mobile base. '
                'The camera is mounted on the gripper (wrist camera), so the view moves with '
                'the hand; the gripper fingers point roughly in the viewing direction.'),
            'max_steps': 20,
            'history_len': 6,
            'max_invalid_replies': 3,          # 連続して不正な応答がこの回数続いたら fail
            'max_repeat_same': 3,              # move_hand 等の同じ行動がこの回数続いたら止める
            'max_repeat_blocks': 3,            # 繰り返しを止めても直らずこの回数続いたら fail
            'min_steps_before_fail': 5,        # これより少ない手数での fail は受け付けない (0 = 無効)
            'confirm_fail': True,              # confirm モードで fail も承認を求める
            'settle_sec': 0.7,                 # 動作後、新しいフレームが届くまで待つ
            'llm_request_topic': '/iphone_llm/request',
            'llm_response_topic': '/iphone_llm/response',
            'llm_timeout': 120.0,
            'llm_max_tokens': 200,
            'llm_temperature': 0.1,
            'llm_max_width': 640,
            'skill_timeout': 90.0,
            'confirm_timeout': 0.0,            # 0 = 無期限に待つ
            'limits.hand_translation_m': 0.05,
            'limits.hand_rotation_deg': 15.0,
            'limits.base_forward_m': 0.30,
            'limits.base_turn_deg': 45.0,
            'limits.approach_distance_m': 0.15,
            'log_dir': '/ros2_ws/logs/vlm_agent',
            'save_images': True,
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        self.p = lambda k: self.get_parameter(k).value
        if str(self.p('mode')) not in MODES:
            raise ValueError('mode must be one of %s' % (MODES,))
        self.limits = core.Limits(
            hand_translation_m=float(self.p('limits.hand_translation_m')),
            hand_rotation_deg=float(self.p('limits.hand_rotation_deg')),
            base_forward_m=float(self.p('limits.base_forward_m')),
            base_turn_deg=float(self.p('limits.base_turn_deg')),
            approach_distance_m=float(self.p('limits.approach_distance_m')))

        self.cb = ReentrantCallbackGroup()
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.status_pub = self.create_publisher(String, '/vlm_agent/status', latched)
        self.proposal_pub = self.create_publisher(String, '/vlm_agent/proposal', latched)
        self.llm_pub = self.create_publisher(String, str(self.p('llm_request_topic')), 10)
        self.create_subscription(String, str(self.p('llm_response_topic')), self._on_llm, 10,
                                 callback_group=self.cb)
        self.create_subscription(String, '/vlm_agent/task', self._on_task, 10,
                                 callback_group=self.cb)
        self.create_subscription(Empty, '/vlm_agent/stop', self._on_stop, 10,
                                 callback_group=self.cb)
        self.create_service(SetBool, '/vlm_agent/approve', self._on_approve,
                            callback_group=self.cb)
        self.reject_reason = None  # (text, monotonic)。operator_cli が却下の直前に送る
        self.create_subscription(String, '/vlm_agent/reject_reason', self._on_reject_reason, 10,
                                 callback_group=self.cb)
        self.skill_cli = ActionClient(self, ExecuteSkill, '/vlm_agent/execute_skill',
                                      callback_group=self.cb)

        self.lock = threading.Lock()
        self.llm_waiting = {}      # request id -> [Event, response dict]
        self.approval = None       # [Event, bool]
        self.stop_event = threading.Event()
        self.active_goal = None
        self.worker = None
        self.episode_seq = 0

        self.image = None          # (msg, compressed)
        if bool(self.p('save_images')) and str(self.p('image_topic')):
            topic = str(self.p('image_topic'))
            compressed = (str(self.p('image_topic_type')) == 'compressed' or
                          (str(self.p('image_topic_type')) == 'auto' and
                           topic.rstrip('/').endswith('compressed')))
            self.create_subscription(
                CompressedImage if compressed else Image, topic,
                lambda m, c=compressed: self._on_image(m, c), qos_profile_sensor_data,
                callback_group=self.cb)

        self._status('idle')
        self.get_logger().info('VLM agent ready (mode=%s). Send a task: ros2 topic pub --once '
                               '/vlm_agent/task std_msgs/msg/String "{data: \'...\'}"'
                               % self.p('mode'))

    # ------------------------------------------------------------ callbacks
    def _on_image(self, msg, compressed):
        with self.lock:
            self.image = (msg, compressed)

    def _on_task(self, msg):
        task = msg.data.strip()
        if not task:
            return
        if self.worker is not None and self.worker.is_alive():
            self.get_logger().warning('task ignored: an episode is already running '
                                      '(publish /vlm_agent/stop first)')
            return
        self.stop_event.clear()
        self.episode_seq += 1
        self.worker = threading.Thread(target=self._run_episode, args=(task, self.episode_seq),
                                       daemon=True)
        self.worker.start()

    def _on_stop(self, _msg):
        self.get_logger().warning('STOP requested')
        self.stop_event.set()
        with self.lock:
            gh = self.active_goal
            appr = self.approval
        if gh is not None:
            gh.cancel_goal_async()
        if appr is not None:
            appr[0].set()

    def _on_reject_reason(self, msg):
        with self.lock:
            self.reject_reason = (msg.data.strip(), time.monotonic())

    def _take_reject_reason(self, since, wait=0.5):
        """since 以降に届いた却下理由を返す (トピックとサービスの到着順は保証されないので少し待つ)。"""
        deadline = time.monotonic() + wait
        while True:
            with self.lock:
                r = self.reject_reason
                if r is not None and r[1] >= since:
                    self.reject_reason = None
                    return r[0]
            if time.monotonic() > deadline:
                return ''
            time.sleep(0.05)

    def _on_approve(self, req, res):
        with self.lock:
            appr = self.approval
        if appr is None:
            res.success, res.message = False, 'nothing is waiting for approval'
            return res
        appr[1] = bool(req.data)
        appr[0].set()
        res.success, res.message = True, 'approved' if req.data else 'rejected'
        return res

    def _on_llm(self, msg):
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        with self.lock:
            slot = self.llm_waiting.get(data.get('id'))
        if slot is not None:
            slot[1] = data
            slot[0].set()

    # ------------------------------------------------------------ episode
    def _run_episode(self, task, seq):
        run_dir = self._open_log(task, seq)
        history, step, invalid, feedback, blocked = [], 0, 0, '', 0
        outcome, reason = 'max_steps', 'reached max_steps'
        max_steps = int(self.p('max_steps'))
        self.get_logger().info('episode %d start: %s (log: %s)' % (seq, task, run_dir))
        try:
            while step < max_steps:
                self._check_stop()
                step += 1
                self._status('thinking', episode=seq, step=step, task=task)
                prompt = core.build_user_prompt(task, history[-int(self.p('history_len')):],
                                                step, max_steps, feedback)
                image_file = self._save_image(run_dir, step)
                reply = self._ask_vlm(prompt, '%d-%d-%d' % (seq, step, invalid))
                rec = {'step': step, 'prompt': prompt, 'reply': reply.get('content', ''),
                       'llm_elapsed_sec': reply.get('elapsed_sec'), 'image': image_file}
                if not reply.get('ok'):
                    raise RuntimeError('VLM request failed: %s' % reply.get('error'))
                try:
                    dec = core.parse_decision(reply.get('content', ''), self.limits)
                except core.DecisionError as e:
                    invalid += 1
                    feedback = str(e)
                    rec['error'] = feedback
                    self._log(run_dir, rec)
                    self.get_logger().warning('step %d: invalid reply (%s): %r'
                                              % (step, e, reply.get('content', '')[:200]))
                    step -= 1   # 不正応答は動作ステップとして数えない (回数は invalid で制限)
                    if invalid >= int(self.p('max_invalid_replies')):
                        outcome, reason = 'fail', 'too many invalid VLM replies: ' + feedback
                        break
                    continue
                invalid, feedback = 0, ''
                rec['decision'] = dec.to_dict()
                if not dec.terminal:
                    # 小さい VLM は結果を読まずに同じ行動を繰り返しがちなので、実行せず理由を返す
                    again = core.repeat_feedback(history, dec.skill, dec.args,
                                                 int(self.p('max_repeat_same')))
                    if again:
                        blocked += 1
                        feedback = again
                        rec['blocked_repeat'] = again
                        self._log(run_dir, rec)
                        self.get_logger().warning('step %d: repeated %s blocked: %s'
                                                  % (step, dec.skill, again))
                        self._status('blocked_repeat', episode=seq, step=step, task=task,
                                     skill=dec.skill, args=dec.args, reason=again)
                        step -= 1   # 実行していないので手数に数えない
                        if blocked >= int(self.p('max_repeat_blocks')):
                            prev = [h for h in history if h.get('skill') not in core.TERMINAL_SKILLS]
                            if prev and prev[-1].get('success'):
                                # 直前の行動は成功している (例: go home の home)。失敗ではないので
                                # 'stalled' として終え、done と判断するかはオペレータに任せる
                                outcome = 'stalled'
                                reason = ('the last action succeeded (%s: %s), but the VLM kept '
                                          'proposing it instead of done' % (
                                              prev[-1].get('skill'), prev[-1].get('message', '')))
                            else:
                                outcome, reason = 'fail', 'stuck repeating the same action: ' + again
                            break
                        continue
                    blocked = 0
                self.get_logger().info('step %d: %s %s  (%s)' % (
                    step, dec.skill, json.dumps(dec.args, ensure_ascii=False), dec.thought))
                if dec.skill == 'fail':
                    rejected = self._review_fail(seq, step, task, dec)
                    if rejected:
                        # 諦めさせずに続行する。fail も 1 手として数え、理由を履歴で VLM に見せる
                        self.get_logger().info('step %d: fail not accepted: %s' % (step, rejected))
                        entry = {'step': step, 'skill': 'fail', 'args': dec.args,
                                 'success': False, 'message': rejected}
                        history.append(entry)
                        rec['result'] = entry
                        self._log(run_dir, rec)
                        continue
                if dec.terminal:
                    self._log(run_dir, rec)
                    outcome, reason = dec.skill, dec.args.get('reason', '')
                    break
                ok, message, data = self._act(seq, step, task, dec)
                if dec.warnings:
                    message += ' (' + '; '.join(dec.warnings) + ')'
                entry = {'step': step, 'skill': dec.skill, 'args': dec.args, 'success': ok,
                         'message': message}
                history.append(entry)
                rec.update({'result': entry, 'result_data': data})
                self._log(run_dir, rec)
                time.sleep(float(self.p('settle_sec')))
        except Stopped:
            outcome, reason = 'stopped', 'stopped by operator'
        except Exception as e:  # noqa: BLE001
            outcome, reason = 'error', '%s: %s' % (type(e).__name__, e)
            self.get_logger().error('episode %d error: %s' % (seq, reason))
        self._log(run_dir, {'end': outcome, 'reason': reason, 'steps': step})
        self._status('idle', episode=seq, last_outcome=outcome, reason=reason)
        self.get_logger().info('episode %d end: %s (%s)' % (seq, outcome, reason))

    def _review_fail(self, seq, step, task, dec):
        """fail を受け付けないなら VLM に返す理由、受け付けるなら None。"""
        early = core.early_fail_feedback(step, int(self.p('min_steps_before_fail')))
        if early:
            return early
        if str(self.p('mode')) == 'confirm' and bool(self.p('confirm_fail')):
            t_ask = time.monotonic()
            if not self._wait_approval(seq, step, task, dec):
                why = self._take_reject_reason(t_ask)
                return core.OPERATOR_REJECTED_FAIL_MESSAGE + (
                    ' The operator said: "%s"' % why if why else '')
        return None

    def _act(self, seq, step, task, dec):
        mode = str(self.p('mode'))
        if mode == 'dry_run':
            return False, 'not executed (dry run)', {}
        if mode == 'confirm':
            t_ask = time.monotonic()
            approved = self._wait_approval(seq, step, task, dec)
            if not approved:
                why = self._take_reject_reason(t_ask)
                if why:
                    return False, 'rejected by the operator, who said: "%s". Follow this and ' \
                        'choose a different action' % why, {}
                return False, 'rejected by the operator; choose a different action', {}
        return self._execute_skill(dec)

    def _wait_approval(self, seq, step, task, dec):
        ev = threading.Event()
        slot = [ev, False]
        with self.lock:
            self.approval = slot
        proposal = {'episode': seq, 'step': step, 'task': task, **dec.to_dict()}
        self.proposal_pub.publish(String(data=json.dumps(proposal, ensure_ascii=False)))
        self._status('waiting_approval', **proposal)
        self.get_logger().info('waiting for approval: ros2 service call /vlm_agent/approve '
                               'std_srvs/srv/SetBool "{data: true}"  (or use operator_cli)')
        timeout = float(self.p('confirm_timeout'))
        try:
            got = ev.wait(timeout if timeout > 0 else None)
        finally:
            with self.lock:
                self.approval = None
            self.proposal_pub.publish(String(data='{}'))
        self._check_stop()
        return bool(got and slot[1])

    def _execute_skill(self, dec):
        self._status('executing', skill=dec.skill, args=dec.args)
        if not self.skill_cli.wait_for_server(timeout_sec=3.0):
            return False, 'skill server is not running', {}
        goal = ExecuteSkill.Goal()
        goal.skill = dec.skill
        goal.args_json = json.dumps(dec.args)
        gh = self._wait(self.skill_cli.send_goal_async(goal), 5.0)
        if not gh.accepted:
            return False, 'skill server rejected the goal (busy)', {}
        with self.lock:
            self.active_goal = gh
        try:
            res = self._wait(gh.get_result_async(), float(self.p('skill_timeout')),
                             on_timeout=gh.cancel_goal_async)
        finally:
            with self.lock:
                self.active_goal = None
        if res.status == GoalStatus.STATUS_CANCELED:
            self._check_stop()
        r = res.result
        try:
            data = json.loads(r.result_json) if r.result_json else {}
        except json.JSONDecodeError:
            data = {}
        return bool(r.success), r.message, data

    def _ask_vlm(self, prompt, rid):
        req = {
            'id': 'vlm_agent-' + rid,
            'prompt': prompt,
            'system': core.build_system_prompt(self.limits, str(self.p('robot_description'))),
            'max_tokens': int(self.p('llm_max_tokens')),
            'temperature': float(self.p('llm_temperature')),
            'max_width': int(self.p('llm_max_width')),
        }
        if str(self.p('image_topic')):
            req['image_topic'] = str(self.p('image_topic'))
            req['image_topic_type'] = str(self.p('image_topic_type'))
            req['use_image'] = True
        for attempt in range(5):
            ev = threading.Event()
            slot = [ev, None]
            with self.lock:
                self.llm_waiting[req['id']] = slot
            try:
                self.llm_pub.publish(String(data=json.dumps(req, ensure_ascii=False)))
                deadline = time.monotonic() + float(self.p('llm_timeout'))
                while not ev.wait(0.1):
                    self._check_stop()
                    if time.monotonic() > deadline:
                        raise TimeoutError('no reply from iphone_llm bridge in %.0fs (is it '
                                           'running?)' % float(self.p('llm_timeout')))
            finally:
                with self.lock:
                    self.llm_waiting.pop(req['id'], None)
            resp = slot[1]
            if resp.get('ok') or 'busy' not in str(resp.get('error', '')):
                return resp
            time.sleep(1.0 + attempt)   # ブリッジが他の要求を処理中
        return resp

    # ------------------------------------------------------------ helpers
    def _wait(self, future, timeout, on_timeout=None):
        ev = threading.Event()
        future.add_done_callback(lambda _f: ev.set())
        deadline = time.monotonic() + timeout
        while not ev.wait(0.05):
            if time.monotonic() > deadline:
                if on_timeout is not None:
                    on_timeout()
                raise TimeoutError('timed out after %.0fs' % timeout)
        return future.result()

    def _check_stop(self):
        if self.stop_event.is_set():
            raise Stopped()

    def _status(self, state, **kw):
        kw.update({'state': state, 'mode': str(self.p('mode'))})
        self.status_pub.publish(String(data=json.dumps(kw, ensure_ascii=False, default=str)))

    def _open_log(self, task, seq):
        base = os.path.expanduser(str(self.p('log_dir')))
        run_dir = os.path.join(base, datetime.now().strftime('%Y%m%d_%H%M%S') + '_ep%d' % seq)
        old = os.umask(0)   # コンテナ (root) で作ってもホストのユーザーが消せるように
        try:
            os.makedirs(run_dir, exist_ok=True)
            latest = os.path.join(base, 'latest')
            if os.path.islink(latest):
                os.remove(latest)
            if not os.path.exists(latest):
                os.symlink(os.path.basename(run_dir), latest)
        finally:
            os.umask(old)
        self._log(run_dir, {'task': task, 'episode': seq, 'mode': str(self.p('mode')),
                            'system_prompt': core.build_system_prompt(
                                self.limits, str(self.p('robot_description'))),
                            'started': datetime.now().isoformat()})
        return run_dir

    def _log(self, run_dir, rec):
        rec = dict(rec, t=time.time())
        with open(os.path.join(run_dir, 'steps.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + '\n')

    def _save_image(self, run_dir, step):
        with self.lock:
            snap = self.image
        if snap is None:
            return ''
        name = 'step_%02d.jpg' % step
        try:
            data = to_jpeg(snap[0], snap[1], int(self.p('llm_max_width')))
            with open(os.path.join(run_dir, name), 'wb') as f:
                f.write(data)
            return name
        except Exception as e:  # noqa: BLE001 - 記録用なので失敗しても続行
            self.get_logger().warning('image save failed: %s' % e)
            return ''


def main(args=None):
    rclpy.init(args=args)
    node = VlmAgent()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        node._on_stop(None)
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
