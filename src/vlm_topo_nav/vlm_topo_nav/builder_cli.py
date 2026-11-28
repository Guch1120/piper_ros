#!/usr/bin/env python3
"""地図作りの操作端末。keyop と並べて使う。

  Enter            いまの場所を記録 (手動。ロボットが止まってから撮る)
  文章 + Enter     VLM へのヒントを付けて記録 (例: "lab entrance")
  a + Enter        距離による自動記録の 有効/無効 を切り替え
  Ctrl-C           終了 (地図は記録のたびに保存済み)
"""
import json
import sys
import threading

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String

MESSAGES = {
    'waiting_stop': '>>> 停止待ち: ロボットを止めてください (止まると撮影します)',
    'labeling': '... VLM がラベルを付けています (止まったままで)',
    'detecting': '... SAM3 で位置を測っています (止まったままで)',
}


class BuilderCli(Node):
    def __init__(self):
        super().__init__('vlm_topo_builder_cli')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.capture_pub = self.create_publisher(String, '/vlm_topo_nav/capture', 10)
        self.auto_pub = self.create_publisher(Bool, '/vlm_topo_nav/auto', 10)
        self.auto = None
        self.create_subscription(String, '/vlm_topo_nav/status', self._on_status, latched)

    def _on_status(self, msg):
        try:
            st = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        self.auto = st.get('auto')
        state = st.get('state')
        if state in MESSAGES:
            line = MESSAGES[state]
            if state == 'detecting':
                line += ' %s' % ', '.join(st.get('prompts', []))
            print('\a' + line if state == 'waiting_stop' else line, flush=True)
        elif state == 'saved':
            print('[node %s] %s  目印: %s  見つからず: %s  床: %s  (つながり: %s -> %s, 計 %s ノード)'
                  % (st.get('node'), st.get('place') or '?',
                     ', '.join(st.get('landmarks') or []) or '-',
                     ', '.join(st.get('not_found') or []) or '-', st.get('floor_ratio'),
                     st.get('connected_to'), st.get('node'), st.get('nodes')), flush=True)
            print('>>> 動かして大丈夫です', flush=True)
        elif state == 'revisit':
            print('[revisit] node %s に戻ってきました (つないで記録)' % st.get('node'), flush=True)
        elif state == 'error':
            print('[error] %s' % st.get('reason'), flush=True)
        elif state == 'ready':
            print('[ready] 地図: %s  ノード %s  自動記録: %s'
                  % (st.get('map'), st.get('nodes'), 'ON' if st.get('auto') else 'OFF'),
                  flush=True)


def main(args=None):
    rclpy.init(args=args)
    node = BuilderCli()
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    print(__doc__, flush=True)
    try:
        for line in sys.stdin:
            text = line.strip()
            if text == 'a':
                new = not bool(node.auto)
                node.auto_pub.publish(Bool(data=new))
                print('自動記録: %s' % ('ON' if new else 'OFF'), flush=True)
                continue
            node.capture_pub.publish(String(data=text))
            print('記録を要求しました%s' % (' (ヒント: %s)' % text if text else ''), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
