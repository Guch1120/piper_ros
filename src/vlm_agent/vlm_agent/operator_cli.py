#!/usr/bin/env python3
"""vlm_agent の操作端末 (terminator の 1 ペインで使う)。

  待機中      : 1 行入力するとタスクとして /vlm_agent/task に送る
  承認待ち中  : Enter/y で実行、n で却下 (confirm モード)
  いつでも    : s で停止 (/vlm_agent/stop)

ros2 run vlm_agent operator_cli
"""
import json
import queue
import select
import sys
import threading
import unicodedata

import rclpy
import rclpy.executors
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Empty, String
from std_srvs.srv import SetBool


class OperatorCli(Node):
    def __init__(self):
        super().__init__('vlm_agent_operator_cli')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.events = queue.Queue()
        self.create_subscription(String, '/vlm_agent/proposal',
                                 lambda m: self.events.put(('proposal', m.data)), latched)
        self.create_subscription(String, '/vlm_agent/status',
                                 lambda m: self.events.put(('status', m.data)), latched)
        self.approve = self.create_client(SetBool, '/vlm_agent/approve')
        self.task_pub = self.create_publisher(String, '/vlm_agent/task', 10)
        self.stop_pub = self.create_publisher(Empty, '/vlm_agent/stop', 10)
        # 却下の理由 (承認サービスは bool だけなので、却下の直前にトピックで送る)
        self.reason_pub = self.create_publisher(String, '/vlm_agent/reject_reason', 10)

    def send_approval(self, ok: bool, reason: str = '') -> str:
        if not self.approve.wait_for_service(timeout_sec=2.0):
            return '/vlm_agent/approve is not available'
        if not ok and reason:
            self.reason_pub.publish(String(data=reason))
        req = SetBool.Request()
        req.data = ok
        fut = self.approve.call_async(req)
        ev = threading.Event()
        fut.add_done_callback(lambda _f: ev.set())
        ev.wait(5.0)
        return fut.result().message if fut.done() else 'no response'


def _show_proposal(p):
    print('\n=== episode %s step %s: %s' % (p.get('episode'), p.get('step'), p.get('task')))
    print('  thought : %s' % p.get('thought', ''))
    print('  action  : %s %s' % (p['skill'], json.dumps(p.get('args', {}), ensure_ascii=False)))
    for w in p.get('warnings', []):
        print('  warning : %s' % w)
    if p['skill'] == 'fail':
        print('  VLM が諦めようとしています。y = 終了を認める / n = 却下して続けさせる')
        print('  accept fail? [Y/n/s(top)] ', end='', flush=True)
        return
    print('  execute? [Y/n/s(top)] ', end='', flush=True)


def main(args=None):
    rclpy.init(args=args)
    node = OperatorCli()
    executor = rclpy.executors.SingleThreadedExecutor()
    executor.add_node(node)
    spin_thread = threading.Thread(target=executor.spin, daemon=True)
    spin_thread.start()
    print('vlm_agent operator: type a task and Enter to start. "s" = stop. Ctrl-C to quit.')
    pending = None       # 承認待ちの提案
    last_status = {}
    reported = set()     # 終了を表示済みのエピソード番号
    prompt_shown = False
    try:
        while rclpy.ok():
            # ROS 側のイベント (提案・状態変化)
            try:
                kind, raw = node.events.get_nowait()
            except queue.Empty:
                kind = None
            if kind == 'proposal':
                try:
                    p = json.loads(raw)
                except json.JSONDecodeError:
                    p = {}
                if p.get('skill'):
                    pending = p
                    _show_proposal(p)
                elif pending is not None:   # 取り消し (停止・他端末で承認)
                    pending = None
                    prompt_shown = False
                continue
            if kind == 'status':
                try:
                    st = json.loads(raw)
                except json.JSONDecodeError:
                    st = {}
                if st.get('state') == 'idle' and st.get('last_outcome') and \
                        st.get('episode') not in reported:
                    reported.add(st.get('episode'))
                    print('\n[episode %s finished] %s: %s' % (
                        st.get('episode'), st.get('last_outcome'), st.get('reason', '')))
                    prompt_shown = False
                elif st.get('state') == 'executing':
                    print('  executing %s ...' % st.get('skill'), flush=True)
                elif st.get('state') == 'blocked_repeat':
                    print('\n  [blocked repeat] %s %s was not executed: %s' % (
                        st.get('skill'), json.dumps(st.get('args', {}), ensure_ascii=False),
                        st.get('reason', '')), flush=True)
                last_status = st
                continue

            if pending is None and not prompt_shown:
                busy = last_status.get('state') not in (None, 'idle')
                print('%s> ' % ('(running, s=stop)' if busy else 'task'), end='', flush=True)
                prompt_shown = True

            ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            if not ready:
                continue
            # 日本語入力がオンのまま打つと全角文字 (ｙ や全角スペース) が来る。
            # 不正なバイトでも落ちないよう bytes で読んで置換デコードし、NFKC で半角に寄せる (ｙ -> y)
            raw_line = sys.stdin.buffer.readline()
            if raw_line == b'':
                break    # EOF
            line = unicodedata.normalize(
                'NFKC', raw_line.decode('utf-8', errors='replace')).strip()
            prompt_shown = False
            if line.lower() in ('s', 'stop'):
                node.stop_pub.publish(Empty())
                print('  -> stop sent')
                pending = None
            elif pending is not None:
                # 承認は Enter / y / yes、却下は n / no だけ。それ以外 (打ち間違い等) は却下にせず聞き直す
                ans = line.lower()
                reason = ''
                if ans in ('', 'y', 'yes'):
                    ok = True
                elif ans in ('n', 'no') or ans.startswith(('n ', 'no ')):
                    # 「n 理由」で一度に、「n」だけなら続けて理由を聞く (Enter で省略)
                    ok = False
                    reason = line.split(None, 1)[1].strip() if ' ' in line else ''
                    if not reason:
                        print('  reason (Enter to skip)> ', end='', flush=True)
                        raw_reason = sys.stdin.buffer.readline()
                        reason = unicodedata.normalize(
                            'NFC', raw_reason.decode('utf-8', errors='replace')).strip()
                else:
                    print('  -> unrecognized input %r: type y (or Enter) to approve, n to reject, '
                          's to stop' % line)
                    print('  execute? [Y/n/s(top)] ', end='', flush=True)
                    prompt_shown = True
                    continue
                print('  -> %s%s' % (node.send_approval(ok, reason),
                                      (': ' + reason) if reason else ''))
                pending = None
            elif line:
                node.task_pub.publish(String(data=line))
                print('  -> task sent: %s' % line)
    except KeyboardInterrupt:
        pass
    finally:
        # spin スレッドを止めてからノードを破棄する (逆順だと C++ 側が terminate する)
        executor.shutdown(timeout_sec=1.0)
        spin_thread.join(timeout=2.0)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
