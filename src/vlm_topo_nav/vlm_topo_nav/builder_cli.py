#!/usr/bin/env python3
"""地図作りの操作端末。keyop と並べて使う。

  Enter            いまの場所を記録 (手動。ロボットが止まってから撮る)
  文章 + Enter     VLM へのヒントを付けて記録 (例: "lab entrance")
  a + Enter        距離・旋回・構造変化による自動記録の 有効/無効 を切り替え
  u + Enter        最後に記録したノードを取り消し (undo)

人力 odom (map_builder を odom_mode:=manual で起動したとき。台車で運びながら、測った距離を入れる):
  d 5 + Enter            前へ 5 m 進んだ。その地点で記録する
  t 90 + Enter           左へ 90° 回った (右は t -90)。回っただけなので記録しない
  l 45 / r 45 + Enter    左へ 45° / 右へ 45° (符号を間違えないように。t 45 = l 45、t -45 = r 45)
  t 90 d 5 入口 + Enter   操作は書いた順に適用する。残りの文章は VLM へのヒント
  Ctrl-C           終了 (地図は記録のたびに保存済み)
"""
import json
import sys
import threading

import rclpy
import rclpy.executors
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, Empty, String

from vlm_topo_nav import handodom

RED, GREEN, YELLOW, RESET = '\033[1;97;41m', '\033[1;30;42m', '\033[1;30;43m', '\033[0m'
# 止めておく必要がある状態 (この間は赤い帯を出し、Kobuki の LED も赤にする: kobuki_signal.py)
STOP_STATES = {
    'waiting_stop': '停止してください (止まると撮影します)',
    'labeling': '止まったままで: VLM がラベルを付けています',
    'detecting': '止まったままで: SAM3 で位置を測っています',
}


def banner(color, text):
    """端末幅いっぱいの色付きの帯 (3 行)。スピーカが無くても目で分かるように。"""
    try:
        import shutil
        width = max(40, shutil.get_terminal_size().columns)
    except Exception:  # noqa: BLE001
        width = 80
    # 全角文字は 2 桁分。帯の幅を揃えるため、表示幅で埋める
    disp = sum(2 if ord(c) > 0x2E7F else 1 for c in text)
    pad = max(0, width - disp - 4)
    line = '  ' + text + ' ' * (pad + 2)
    blank = ' ' * width
    return '%s%s\n%s\n%s%s' % (color, blank, line, blank, RESET)


class BuilderCli(Node):
    def __init__(self):
        super().__init__('vlm_topo_builder_cli')
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.capture_pub = self.create_publisher(String, '/vlm_topo_nav/capture', 10)
        self.auto_pub = self.create_publisher(Bool, '/vlm_topo_nav/auto', 10)
        self.undo_pub = self.create_publisher(Empty, '/vlm_topo_nav/undo', 10)
        self.auto = None
        self.create_subscription(String, '/vlm_topo_nav/status', self._on_status, latched)

    def _on_status(self, msg):
        try:
            st = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        self.auto = st.get('auto')
        state = st.get('state')
        if state in STOP_STATES:
            text = STOP_STATES[state]
            if st.get('trigger') == 'revisit':
                text = {'waiting_stop': '停止してください (node %s の目印を見直します。'
                                        '止まらずに離れれば飛ばします)' % st.get('node'),
                        'detecting': '止まったままで: node %s の目印を探し直しています'
                                     % st.get('node')}.get(state, text)
            elif state == 'waiting_stop' and st.get('trigger') in ('turn', 'structure'):
                trig_ja = {'turn': '曲がり角', 'structure': '空間の変化'}[st.get('trigger')]
                text = '停止してください (%s を検出しました)' % trig_ja
            if state == 'detecting':
                text += ' (%s)' % ', '.join(st.get('prompts', []))
            print(banner(RED, '■ ' + text), flush=True)
        elif state == 'saved':
            print('[node %s] %s  目印: %s  見つからず: %s  床: %s  (つながり: %s -> %s, 計 %s ノード)'
                  % (st.get('node'), st.get('place') or '?',
                     ', '.join(st.get('landmarks') or []) or '-',
                     ', '.join(st.get('not_found') or []) or '-', st.get('floor_ratio'),
                     st.get('connected_to'), st.get('node'), st.get('nodes')), flush=True)
            print('         表示の文字: %s  LiDAR: %s'
                  % (' / '.join(st.get('signs') or []) or '-', st.get('scan')), flush=True)
            if st.get('same_pose'):
                print(banner(YELLOW, '! 前のノードと同じ位置です。距離を入力し忘れていませんか? (例: d 5)'), flush=True)
            print(banner(GREEN, '▶ 動かして大丈夫です'), flush=True)
        elif state == 'revisit':
            if st.get('skipped'):
                print('[revisit] node %s を通過 (つないだだけ。止まらなかったので見直しなし)'
                      % st.get('node'), flush=True)
            elif 'seen' in st:
                print('[revisit] node %s を見直し: 見えた %s / 見えなかった %s  LiDAR: %s'
                      % (st.get('node'), ', '.join(st.get('seen') or []) or '-',
                         ', '.join(st.get('missed') or []) or '-', st.get('scan')), flush=True)
                print(banner(GREEN, '▶ 動かして大丈夫です'), flush=True)
            else:
                print('[revisit] node %s に戻ってきました (つないで記録)' % st.get('node'),
                      flush=True)
        elif state == 'error':
            print(banner(YELLOW, '! エラー: %s' % st.get('reason')), flush=True)
            print(banner(GREEN, '▶ 動かして大丈夫です (この地点は記録されていません)'), flush=True)
        elif state == 'moved':
            print('[人力 odom] 姿勢 x=%.2f y=%.2f 向き=%.0f° (記録はしていません。距離 d を入れると記録します)'
                  % tuple(st.get('pose', [0, 0, 0])), flush=True)
        elif state == 'undone':
            print('[undo] node %s (%s) を取り消しました (残り %s ノード, 現在: %s)'
                  % (st.get('removed'), st.get('place') or '?', st.get('nodes'),
                     st.get('current')), flush=True)
        elif state == 'ready':
            print('[ready] 地図: %s  ノード %s  自動記録: %s'
                  % (st.get('map'), st.get('nodes'), 'ON' if st.get('auto') else 'OFF'),
                  flush=True)


def main(args=None):
    rclpy.init(args=args)
    node = BuilderCli()
    executor = rclpy.executors.SingleThreadedExecutor()
    executor.add_node(node)
    spin = threading.Thread(target=executor.spin, daemon=True)
    spin.start()
    print(__doc__, flush=True)
    try:
        for line in sys.stdin:
            text = line.strip()
            if text == 'a':
                new = not bool(node.auto)
                node.auto_pub.publish(Bool(data=new))
                print('自動記録: %s' % ('ON' if new else 'OFF'), flush=True)
                continue
            if text == 'u':
                node.undo_pub.publish(Empty())
                print('直前ノードの取り消しを要求しました', flush=True)
                continue
            ops, capture, hint, err = handodom.parse_line(text)
            if err:
                print('! ' + err, flush=True)
                continue
            if ops:
                node.capture_pub.publish(String(data=json.dumps(
                    {'hint': hint, 'ops': ops, 'capture': capture}, ensure_ascii=False)))
                print('人力 odom: %s%s' % (handodom.ops_text(ops), ' -> 記録を要求しました' if capture else ''),
                      flush=True)
                continue
            node.capture_pub.publish(String(data=text))
            print('記録を要求しました%s' % (' (ヒント: %s)' % text if text else ''), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        # spin を止めてからノードを壊す (逆だと C++ 側で terminate する)
        executor.shutdown()
        spin.join(timeout=2.0)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
