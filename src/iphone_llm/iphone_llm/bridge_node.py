#!/usr/bin/env python3
"""USB 接続した iPhone (Local_LLM_by_using_MobilePhone) を推論サーバとして使うブリッジ。

/iphone_llm/request (std_msgs/String) を受けて iPhone の OpenAI 互換 API
(/v1/chat/completions) を呼び、結果を /iphone_llm/response (JSON) と
/iphone_llm/content (テキスト) に出す。

request は次のどちらでもよい:
  * プレーンテキスト                      -> そのままユーザープロンプト
  * JSON {"prompt": "...", "system": "...", "max_tokens": 256, "temperature": 0.2,
          "image_topic": "/camera/image_raw", "use_image": true, "max_width": 512,
          "id": "任意の相関ID"}
    image_topic を省略するとパラメータ image_topic(既定の画像トピック)を使う。
    画像トピックが設定されていれば use_image の既定は true。
"""
import base64
import json
import os
import shutil
import subprocess
import threading
import time
from typing import Optional

import requests
import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rcl_interfaces.msg import SetParametersResult
from rclpy.qos import (DurabilityPolicy, QoSProfile, ReliabilityPolicy,
                       qos_profile_sensor_data)
from sensor_msgs.msg import CompressedImage, Image
from std_msgs.msg import String


class IphoneLlmBridge(Node):
    def __init__(self):
        super().__init__('iphone_llm_bridge')
        defaults = {
            'manage_usb_forward': True,
            'local_port': 8080,
            'device_port': 8080,
            'base_url': '',
            'api_key': '',
            'api_key_file': '~/.config/iphone-local-ai/api-key',
            'model': '',
            'system_prompt': '',
            'max_tokens': 512,
            'temperature': 0.2,
            'timeout': 180.0,
            'request_topic': '/iphone_llm/request',
            'response_topic': '/iphone_llm/response',
            'content_topic': '/iphone_llm/content',
            'status_topic': '/iphone_llm/status',
            'image_topic': '',
            'image_topic_type': 'raw',
            'max_width': 768,
            'jpeg_quality': 85,
            'image_wait_timeout': 5.0,   # 初めて購読するトピックの最初のフレームを待つ秒数
            'image_max_age': 0.0,        # >0 なら、これより古いフレームは拒否 (秒, 0=無制限)
        }
        for k, v in defaults.items():
            self.declare_parameter(k, v)
        p = lambda k: self.get_parameter(k).value

        self.local_port = int(p('local_port'))
        self.device_port = int(p('device_port'))
        self.base_url = (str(p('base_url')) or
                         'http://127.0.0.1:%d/v1' % self.local_port).rstrip('/')
        self.api_key = self._load_api_key(str(p('api_key')), str(p('api_key_file')))
        self.model = str(p('model'))
        self.system_prompt = str(p('system_prompt'))
        self.max_tokens = int(p('max_tokens'))
        self.temperature = float(p('temperature'))
        self.timeout = float(p('timeout'))
        self.max_width = int(p('max_width'))
        self.jpeg_quality = int(p('jpeg_quality'))

        self.forward_proc: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.images = {}   # topic -> (msg, compressed, receive_time)
        self.image_subs = {}
        self.cb_img = ReentrantCallbackGroup()
        self.last_status = None
        self.image_topic = str(p('image_topic'))
        self.image_topic_type = str(p('image_topic_type'))
        self.image_wait_timeout = float(p('image_wait_timeout'))
        self.image_max_age = float(p('image_max_age'))

        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.response_pub = self.create_publisher(String, str(p('response_topic')), 10)
        self.content_pub = self.create_publisher(String, str(p('content_topic')), 10)
        self.status_pub = self.create_publisher(String, str(p('status_topic')), latched)

        cb_req = MutuallyExclusiveCallbackGroup()
        cb_tmr = MutuallyExclusiveCallbackGroup()
        if self.image_topic:
            self._ensure_image_sub(self.image_topic, self.image_topic_type)
        self.create_subscription(String, str(p('request_topic')), self._request_cb, 10,
                                 callback_group=cb_req)
        self.create_timer(3.0, self._watchdog, callback_group=cb_tmr)
        self.add_on_set_parameters_callback(self._on_params)

        if bool(p('manage_usb_forward')):
            self._start_forward()
        self.get_logger().info('iPhone LLM bridge ready: %s (request: %s)' %
                               (self.base_url, str(p('request_topic'))))

    # ---------- 認証 / USB ----------
    def _load_api_key(self, param: str, path: str) -> str:
        if param:
            return param
        env = os.environ.get('IPHONE_LLM_API_KEY', '')
        if env:
            return env
        path = os.path.expanduser(path)
        if path and os.path.isfile(path):
            with open(path, encoding='utf-8') as f:
                return f.read().strip()
        self.get_logger().warning(
            'API キー未設定。/health 以外は 401 になります '
            '(api_key / IPHONE_LLM_API_KEY / api_key_file のいずれかで指定)')
        return ''

    def _start_forward(self) -> None:
        exe = shutil.which('iproxy') or shutil.which('pymobiledevice3')
        if exe is None:
            self.get_logger().error('iproxy / pymobiledevice3 が見つかりません。USB 転送は手動で行ってください。')
            return
        if os.path.basename(exe) == 'iproxy':
            cmd = [exe, str(self.local_port), str(self.device_port)]
        else:
            cmd = [exe, 'usbmux', 'forward', str(self.local_port), str(self.device_port)]
        try:
            self.forward_proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.get_logger().info('USB forward: 127.0.0.1:%d -> iPhone:%d (%s)' %
                                   (self.local_port, self.device_port, os.path.basename(exe)))
        except OSError as e:
            self.get_logger().error('USB forward 起動失敗: %s' % e)

    def _watchdog(self) -> None:
        # 転送プロセスが落ちていたら張り直す(iPhone 抜き差し対策)
        if self.forward_proc is not None and self.forward_proc.poll() is not None:
            self.get_logger().warning('USB forward が終了しました。再接続します。')
            self._start_forward()
        status = self._check_health()
        if status != self.last_status:
            self.last_status = status
            self.status_pub.publish(String(data=json.dumps(status, ensure_ascii=False)))
            self.get_logger().info('status: %s' % status)

    def _headers(self) -> dict:
        return {'Authorization': 'Bearer ' + self.api_key} if self.api_key else {}

    def _check_health(self) -> dict:
        try:
            r = requests.get(self.base_url[:-3] + '/health' if self.base_url.endswith('/v1')
                             else self.base_url + '/health', timeout=2.0)
            return {'connected': r.ok, 'http_status': r.status_code}
        except requests.RequestException as e:
            return {'connected': False, 'error': type(e).__name__}

    def _resolve_model(self) -> str:
        if self.model:
            return self.model
        r = requests.get(self.base_url + '/models', headers=self._headers(), timeout=5.0)
        r.raise_for_status()
        data = r.json().get('data', [])
        if not data:
            raise RuntimeError('iPhone 側でモデルがロードされていません')
        return data[0]['id']  # 毎回問い合わせる: アプリでモデルを切り替えても追従する

    # ---------- パラメータの実行時変更 ----------
    # 例: ros2 param set /iphone_llm_bridge max_tokens 1024
    #     ros2 param set /iphone_llm_bridge image_topic /other/image
    def _on_params(self, params):
        for prm in params:
            n, v = prm.name, prm.value
            if n in ('max_tokens', 'max_width', 'jpeg_quality'):
                setattr(self, n, int(v))
            elif n in ('temperature', 'timeout', 'image_wait_timeout', 'image_max_age'):
                setattr(self, n, float(v))
            elif n in ('model', 'system_prompt', 'image_topic_type'):
                setattr(self, n, str(v))
            elif n == 'image_topic':
                self.image_topic = str(v)
                if self.image_topic:
                    self._ensure_image_sub(self.image_topic, self.image_topic_type)
        return SetParametersResult(successful=True)

    # ---------- 画像 ----------
    def _detect_type(self, topic: str, wanted: str) -> str:
        if wanted in ('raw', 'compressed'):
            return wanted
        types = dict(self.get_topic_names_and_types()).get(topic, [])
        if 'sensor_msgs/msg/CompressedImage' in types:
            return 'compressed'
        if 'sensor_msgs/msg/Image' in types:
            return 'raw'
        # 型不明 (まだ publisher がいない): トピック名の接尾辞で推測
        return 'compressed' if topic.rstrip('/').endswith('compressed') else 'raw'

    def _ensure_image_sub(self, topic: str, wanted: str = 'auto') -> None:
        with self.lock:
            if topic in self.image_subs:
                return
            kind = self._detect_type(topic, wanted)
            msg_type = CompressedImage if kind == 'compressed' else Image
            self.image_subs[topic] = self.create_subscription(
                msg_type, topic,
                lambda m, t=topic, c=(kind == 'compressed'): self._store_image(t, m, c),
                qos_profile_sensor_data, callback_group=self.cb_img)
        self.get_logger().info('画像トピックを購読: %s (%s)' % (topic, kind))

    def _store_image(self, topic: str, msg, compressed: bool) -> None:
        with self.lock:
            self.images[topic] = (msg, compressed, time.time())

    def _latest_jpeg(self, topic: str, wanted_type: str, max_width: int) -> bytes:
        if not topic:
            raise RuntimeError('画像トピック未指定 (パラメータ image_topic か request の image_topic)')
        self._ensure_image_sub(topic, wanted_type)
        deadline = time.time() + self.image_wait_timeout
        while True:
            with self.lock:
                snap = self.images.get(topic)
            if snap is not None or time.time() >= deadline:
                break
            time.sleep(0.05)
        if snap is None:
            raise RuntimeError('画像を受信できません: %s' % topic)
        msg, compressed, rx = snap
        if self.image_max_age > 0 and time.time() - rx > self.image_max_age:
            raise RuntimeError('画像が古すぎます (%.1fs): %s' % (time.time() - rx, topic))
        # cv2 は使わない: piper-humble-dev の cv2 4.5.4 は pip の numpy 2.x と噛み合わず
        # cv_bridge の cvtColor / cv2.imencode が失敗する。Pillow で変換する。
        try:
            return _to_jpeg(msg, compressed, max_width, self.jpeg_quality)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError('画像の変換に失敗: %s' % e) from e

    # ---------- 推論 ----------
    def _request_cb(self, msg: String) -> None:
        if not self.busy.acquire(blocking=False):
            # 要求側が対応付けられるよう id は返す
            rid = None
            if msg.data.strip().startswith('{'):
                try:
                    rid = json.loads(msg.data).get('id')
                except (json.JSONDecodeError, AttributeError):
                    pass
            self._publish({'ok': False, 'id': rid, 'error': 'busy: 推論実行中のため要求を破棄'}, '')
            return
        try:
            self._handle(msg.data)
        finally:
            self.busy.release()

    def _handle(self, raw: str) -> None:
        req = {'prompt': raw}
        raw_s = raw.strip()
        if raw_s.startswith('{'):
            try:
                req = json.loads(raw_s)
            except json.JSONDecodeError:
                pass  # JSON でなければプレーンテキスト扱い
        prompt = str(req.get('prompt', '')).strip()
        rid = req.get('id')
        t0 = time.time()
        if not prompt:
            self._publish({'ok': False, 'error': 'empty prompt', 'id': rid}, '')
            return
        try:
            content = [{'type': 'text', 'text': prompt}]
            topic = str(req.get('image_topic') or self.image_topic)
            if req.get('use_image', bool(topic)):
                b64 = base64.b64encode(self._latest_jpeg(
                    topic, str(req.get('image_topic_type', self.image_topic_type)),
                    int(req.get('max_width', self.max_width)))).decode()
                content.append({'type': 'image_url',
                                'image_url': {'url': 'data:image/jpeg;base64,' + b64}})
            messages = []
            system = req.get('system', self.system_prompt)
            if system:
                messages.append({'role': 'system', 'content': system})
            messages.append({'role': 'user',
                             'content': content if len(content) > 1 else prompt})
            payload = {
                'model': self._resolve_model(),
                'messages': messages,
                'max_tokens': int(req.get('max_tokens', self.max_tokens)),
                'temperature': float(req.get('temperature', self.temperature)),
            }
            r = requests.post(self.base_url + '/chat/completions', json=payload,
                              headers=self._headers(), timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
            choice = data['choices'][0]
            text = choice.get('message', {}).get('content', '') or ''
            self._publish({
                'ok': True, 'id': rid, 'prompt': prompt, 'content': text,
                'model': payload['model'], 'image_topic': topic if len(content) > 1 else '',
                'max_tokens': payload['max_tokens'],
                'finish_reason': choice.get('finish_reason', ''),
                'usage': data.get('usage', {}),
                'elapsed_sec': time.time() - t0,
            }, text)
        except Exception as e:  # noqa: BLE001 - 失敗も必ず応答として返す
            self.get_logger().error('推論失敗: %s' % e)
            self._publish({'ok': False, 'id': rid, 'prompt': prompt, 'error': str(e),
                           'elapsed_sec': time.time() - t0}, '')

    def _publish(self, response: dict, text: str) -> None:
        self.response_pub.publish(String(data=json.dumps(response, ensure_ascii=False)))
        self.content_pub.publish(String(data=text))

    def destroy_node(self):
        if self.forward_proc is not None and self.forward_proc.poll() is None:
            self.forward_proc.terminate()
        super().destroy_node()


_PIL_MODES = {
    'rgb8': ('RGB', 'RGB'), 'bgr8': ('RGB', 'BGR'),
    'rgba8': ('RGBA', 'RGBA'), 'bgra8': ('RGBA', 'BGRA'),
    'mono8': ('L', 'L'), '8UC1': ('L', 'L'), '8UC3': ('RGB', 'BGR'),
}


def _to_jpeg(msg, compressed: bool, max_width: int, quality: int) -> bytes:
    import io
    from PIL import Image as PILImage
    if compressed:
        img = PILImage.open(io.BytesIO(bytes(msg.data)))
    else:
        if msg.encoding not in _PIL_MODES:
            raise ValueError('未対応の encoding: %s' % msg.encoding)
        mode, raw_mode = _PIL_MODES[msg.encoding]
        img = PILImage.frombuffer(mode, (msg.width, msg.height), bytes(msg.data), 'raw',
                                  raw_mode, int(msg.step), 1)
    img = img.convert('RGB')
    if 0 < max_width < img.width:
        img = img.resize((max_width, max(1, round(img.height * max_width / img.width))),
                         PILImage.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=int(quality))
    return buf.getvalue()


def main(args=None):
    rclpy.init(args=args)
    node = IphoneLlmBridge()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
