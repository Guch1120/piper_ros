#!/usr/bin/env python3
"""巡回走行の操作端末。

  go 3 10 22          サブゴール (ノード番号) を順に走る。名前でもよい: go kitchen door
  loop on / loop off  最後まで行ったら、また最初のサブゴールへ向かう
  speed 0.3           走る速さ [m/s] (走行中でも変えられる)
  pause               一時停止 (keyop で動かしても一時停止になる)
  resume              今の位置から経路を引き直して再開 (keyop で動かした後でもよい)
  stop                中止
  list [文字]         ノードの一覧 (場所・目印の名前に「文字」を含むものだけ)
  Ctrl-C              終了 (走行中なら patrol 側が止まる指令を出すので、先に stop を)
"""
import json
import shutil
import sys
import threading

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from vlm_topo_nav.graph import TopoGraph

RED, GREEN, YELLOW, RESET = '\033[1;97;41m', '\033[1;30;42m', '\033[1;30;43m', '\033[0m'


def banner(color, text):
    width = max(40, shutil.get_terminal_size().columns)
    disp = sum(2 if ord(c) > 0x2E7F else 1 for c in text)
    return '%s%s\n  %s%s\n%s%s' % (color, ' ' * width, text, ' ' * max(0, width - disp - 2),
                                   ' ' * width, RESET)


class PatrolCli(Node):
    def __init__(self):
        super().__init__('vlm_topo_patrol_cli')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(String, '/vlm_topo_nav/nav_cmd', 10)
        self.create_subscription(String, '/vlm_topo_nav/nav_status', self._on_status, latched)
        self.map = None
        self.graph = None
        self.last = {}

    def _on_status(self, msg):
        try:
            st = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        self.map = st.get('map')
        state, prev = st.get('state'), self.last.get('state')
        key = (state, st.get('target'), st.get('reason'))
        if key == (prev, self.last.get('target'), self.last.get('reason')):
            self.last = st
            return
        self.last = st
        line = '[%s] 目標ノード %s / 速さ %.2f m/s / 前方 %s m / 経路 %s' % (
            state, st.get('target'), st.get('speed', 0), st.get('front_min'),
            ' -> '.join(str(n) for n in st.get('route', [])[st.get('idx', 0):][:8]) or '-')
        if state == 'blocked':
            print(banner(YELLOW, '! 前方に障害物: 停止中 (%s)' % st.get('reason')), flush=True)
        elif state == 'paused':
            print(banner(YELLOW, '! 一時停止: %s   (再開は resume)' % st.get('reason')), flush=True)
        elif state == 'done':
            print(banner(GREEN, '▶ 完了: %s' % st.get('reason')), flush=True)
        elif state in ('error', 'stopped'):
            print(banner(RED, '■ %s: %s' % (state, st.get('reason'))), flush=True)
        else:
            print(line, flush=True)

    def list_nodes(self, text=''):
        if self.map is None:
            print('patrol からの状態がまだ来ていません', flush=True)
            return
        try:
            g = TopoGraph.load(self.map)
        except (OSError, ValueError) as e:
            print('地図を読めません: %s' % e, flush=True)
            return
        q = text.lower()
        n = 0
        for nid in sorted(g.nodes):
            node = g.nodes[nid]
            names = [lm.name for lm in node.landmarks]
            words = ' '.join([node.place, node.description] + names).lower()
            if q and q not in words:
                continue
            print('%4d  (%6.1f, %6.1f)  %-22s  %s' % (nid, node.pose.x, node.pose.y,
                                                      node.place[:22] or '?', ', '.join(names)))
            n += 1
            if n >= 60:
                print('... (60 件まで。絞るには list <文字>)', flush=True)
                break
        print('%d / %d ノード' % (n, len(g.nodes)), flush=True)


def main(args=None):
    rclpy.init(args=args)
    node = PatrolCli()
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    print(__doc__, flush=True)
    try:
        for line in sys.stdin:
            text = line.strip()
            if not text:
                continue
            if text.split()[0] == 'list':
                node.list_nodes(text[4:].strip())
                continue
            node.pub.publish(String(data=text))
            print('送信: %s' % text, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
