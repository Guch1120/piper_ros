#!/usr/bin/env python3
"""vlm_topo_nav の状態を Kobuki 本体の LED とブザーで知らせる (NUC にスピーカが無いため)。

kobuki_ros_interfaces が要るので、piper のコンテナではなく Kobuki のコンテナ (oit-kobuki-ws-ros2)
で動かす。ホストから: bash docker/scripts/kobuki-signal.bash

  /vlm_topo_nav/status の state          LED1        ブザー
  waiting_stop (止めてほしい)            赤 (点滅)    ERROR 音 (1 回)
  labeling / detecting (止めたまま)      赤           -
  saved / revisit (動かしてよい)         緑           CLEANINGEND 音
  error                                  橙 -> 緑     BUTTON 音
  ready                                  緑
  終了時                                 消灯
"""
import json
import sys
import threading

import rclpy
from kobuki_ros_interfaces.msg import Led, Sound
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

STOP = ('waiting_stop', 'labeling', 'detecting')


class KobukiSignal(Node):
    def __init__(self, sound=True):
        super().__init__('vlm_topo_kobuki_signal')
        self.sound_on = sound
        self.led_pub = self.create_publisher(Led, '/commands/led1', 10)
        self.sound_pub = self.create_publisher(Sound, '/commands/sound', 10)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(String, '/vlm_topo_nav/status', self._on_status, latched)
        self.state = None
        self.last_key = None
        self.error_timer = None
        self.blink = False
        self.create_timer(0.4, self._tick)
        self.get_logger().info('Kobuki LED1/ブザーで vlm_topo_nav の状態を表示します (sound=%s)'
                               % sound)

    def _led(self, value):
        self.led_pub.publish(Led(value=value))

    def _beep(self, value):
        if self.sound_on:
            self.sound_pub.publish(Sound(value=value))

    def _on_status(self, msg):
        try:
            st = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        state = st.get('state')
        key = (state, st.get('node'), st.get('nodes'), st.get('reason'))
        if key == self.last_key:
            return
        self.last_key = key
        self.state = state
        if self.error_timer is not None:
            self.error_timer.cancel()
            self.error_timer = None
        self.get_logger().info('state: %s' % state)
        if state == 'waiting_stop':
            self._beep(Sound.ERROR)
        elif state in ('saved', 'revisit'):
            self._beep(Sound.CLEANINGEND)
        elif state == 'error':
            self._beep(Sound.BUTTON)
            self._led(Led.ORANGE)
            self.error_timer = threading.Timer(1.5, lambda: self._led(Led.GREEN))
            self.error_timer.start()
            return
        self._tick()

    def _tick(self):
        # Kobuki の LED は指令を出し続けなくても保持されるが、kobuki_node の再起動に備えて出し直す
        if self.state == 'waiting_stop':
            self.blink = not self.blink
            self._led(Led.RED if self.blink else Led.BLACK)
        elif self.state in STOP:
            self._led(Led.RED)
        elif self.state in ('saved', 'revisit', 'ready'):
            self._led(Led.GREEN)

    def off(self):
        self._led(Led.BLACK)


def main():
    rclpy.init()
    node = KobukiSignal(sound='--no-sound' not in sys.argv)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            node.off()
            rclpy.spin_once(node, timeout_sec=0.2)
        except Exception:  # noqa: BLE001
            pass
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
