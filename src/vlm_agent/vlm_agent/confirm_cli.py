#!/usr/bin/env python3
"""confirm モード用の承認端末。VLM の提案を表示し、Enter/y で実行、n で却下、s で停止。

ros2 run vlm_agent confirm_cli
"""
import json
import queue
import threading

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Empty, String
from std_srvs.srv import SetBool


class ConfirmCli(Node):
    def __init__(self):
        super().__init__('vlm_agent_confirm_cli')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.proposals = queue.Queue()
        self.create_subscription(String, '/vlm_agent/proposal',
                                 lambda m: self.proposals.put(m.data), latched)
        self.create_subscription(String, '/vlm_agent/status', self._on_status, latched)
        self.approve = self.create_client(SetBool, '/vlm_agent/approve')
        self.stop_pub = self.create_publisher(Empty, '/vlm_agent/stop', 10)
        self.last_state = None

    def _on_status(self, msg):
        try:
            st = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        if st.get('state') == 'idle' and st.get('last_outcome') and \
                st.get('episode') != self.last_state:
            self.last_state = st.get('episode')
            print('\n[episode %s finished] %s: %s' % (st.get('episode'), st.get('last_outcome'),
                                                      st.get('reason', '')), flush=True)


def main(args=None):
    rclpy.init(args=args)
    node = ConfirmCli()
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    print('waiting for proposals on /vlm_agent/proposal ... (Ctrl-C to quit)')
    try:
        while rclpy.ok():
            raw = node.proposals.get()
            try:
                p = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not p.get('skill'):
                continue   # 提案の取り消し ({}): 他の端末で承認済み等
            print('\n=== episode %s step %s: %s' % (p.get('episode'), p.get('step'), p.get('task')))
            print('  thought : %s' % p.get('thought', ''))
            print('  action  : %s %s' % (p['skill'], json.dumps(p.get('args', {}),
                                                              ensure_ascii=False)))
            for w in p.get('warnings', []):
                print('  warning : %s' % w)
            ans = input('  execute? [Y/n/s(top)] ').strip().lower()
            if ans == 's':
                node.stop_pub.publish(Empty())
                print('  -> stop sent')
                continue
            req = SetBool.Request()
            req.data = ans in ('', 'y', 'yes')
            if not node.approve.wait_for_service(timeout_sec=2.0):
                print('  /vlm_agent/approve is not available')
                continue
            fut = node.approve.call_async(req)
            ev = threading.Event()
            fut.add_done_callback(lambda _f: ev.set())
            ev.wait(5.0)
            print('  -> %s' % (fut.result().message if fut.done() else 'no response'))
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
