"""モカ向けの ROS・プレゼンス HTTP ゲートウェイ。"""

import hmac
import ipaddress
import json
import math
import os
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock, Thread
from uuid import uuid4

from PIL import Image

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from moveit_msgs.action import MoveGroup
from tf2_ros import Buffer, TransformException, TransformListener
from rclpy.time import Time
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage, JointState
from std_msgs.msg import Bool
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry

from .moka_motion import make_goal, vector
from .moka_vision import create_detectors, detection_result
from .presence import MAX_MEDIA, Presence


JOINTS = {f'joint{i}' for i in range(1, 8)}
MAX_AGE = 2.0
LEASE_SECONDS = 60.0
MOTION_HEARTBEAT = 8.0
MOTION_TIMEOUT = 30.0
MOTION_FIELDS = {
    '/arm/move': ('delta_rad',),
    '/arm/pose': ('translation_m', 'rotation_xyzw'),
    '/arm/gripper': ('opening',),
}
SKILLS = {
    'GET /state': {},
    'GET /camera/color': {},
    'POST /motion/enable': {},
    'POST /motion/disable': {},
    'POST /arm/move': {'delta_rad': 'joint1〜joint6 の実測値からの差分 [rad]'},
    'POST /arm/pose': {'translation_m': '現在の link6 座標系の相対 xyz [m]',
                       'rotation_xyzw': '相対回転の単位クォータニオン。省略時は姿勢維持'},
    'POST /arm/gripper': {'opening': '0 が閉、1 が開'},
    'POST /arm/stop': {},
    'POST /base/velocity': {'linear_mps': '前進速度 [m/s]', 'angular_radps': '左旋回速度 [rad/s]',
                            'duration_sec': '指令の継続時間（0超5秒以下）'},
    'POST /base/stop': {},
    'POST /vision/recognize': {'labels': '検出対象の名前の配列（最大8件）',
                               'model': 'hybrid（既定）、sam3、yoloe'},
    'GET /results/{id}': {},
    'POST /display/image': {'body': 'JPEG または PNG'},
    'POST /display/avatar': {'state': '登録済みアバターの状態'},
    'POST /display/avatar/files/{state}': {'body': 'MP4'},
    'POST /speaker/say': {'body': 'WAV または MP3'},
    'GET /microphone/transcripts': {},
}



def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Gateway(Node):
    def __init__(self, audit):
        super().__init__('moka_gateway')
        self.audit = audit
        self.lock = RLock()
        self.move = ActionClient(self, MoveGroup, '/move_action')
        self.tf = Buffer()
        self.tf_listener = TransformListener(self.tf, self)
        self.active = None
        self.results = {}
        self.vision = None
        self.detectors = create_detectors()
        self.presence = Presence()
        self.base_pub = self.create_publisher(Twist, '/commands/velocity', 1)
        self.create_subscription(Odometry, '/odom', self.on_odom, qos_profile_sensor_data)
        self.create_timer(0.05, self.watchdog)
        self.deadline = 0.0
        self.samples = {}
        self.create_subscription(JointState, '/joint_states', self.on_joints, qos_profile_sensor_data)
        self.create_subscription(
            Bool, '/piper/driver_enabled', self.on_enabled, qos_profile_sensor_data
        )
        self.create_subscription(
            CompressedImage, '/camera/camera/color/image_raw/compressed',
            self.on_camera, qos_profile_sensor_data,
        )

    def store(self, key, value, stamp=None):
        with self.lock:
            previous = self.samples.get(key)
            if stamp is not None and previous and previous[3] == stamp:
                return
            self.samples[key] = (time.monotonic(), utc_now(), value, stamp)

    def on_joints(self, msg):
        positions = dict(zip(msg.name, msg.position))
        if JOINTS <= positions.keys() and all(math.isfinite(positions[name]) for name in JOINTS):
            self.store('joint_positions', {name: positions[name] for name in sorted(JOINTS)},
                       (msg.header.stamp.sec, msg.header.stamp.nanosec))

    def on_odom(self, msg):
        pose = msg.pose.pose
        values = [pose.position.x, pose.position.y, pose.orientation.z, pose.orientation.w]
        if all(math.isfinite(value) for value in values):
            self.store('odom', dict(x=values[0], y=values[1],
                                    yaw_rad=2 * math.atan2(values[2], values[3])),
                       (msg.header.stamp.sec, msg.header.stamp.nanosec))

    def on_enabled(self, msg):
        self.store('driver_enabled', msg.data)

    def on_camera(self, msg):
        if 'jpeg' in msg.format.lower() and msg.data:
            self.store('camera', bytes(msg.data), (msg.header.stamp.sec, msg.header.stamp.nanosec))

    def sample(self, key, now):
        sample = self.samples.get(key)
        return sample if sample and now - sample[0] < MAX_AGE else None

    def snapshot(self, now):
        joints = self.sample('joint_positions', now)
        enabled = self.sample('driver_enabled', now)
        odom = self.sample('odom', now)
        return dict(
            motion_permitted=now < self.deadline,
            motion_available=bool(joints and enabled and enabled[2] and self.move.server_is_ready()),
            joint_positions=joints[2] if joints else None,
            joint_received_at=joints[1] if joints else None,
            driver_enabled=enabled[2] if enabled else None,
            base_available=bool(odom and self.base_pub.get_subscription_count()),
            odom=odom[2] if odom else None,
            recognition_available=bool(self.sample('camera', now)
                                       and any(detector.ready for detector in self.detectors.values())),
            recognition_models={name: detector.ready for name, detector in self.detectors.items()},
        )

    def save(self, record):
        try:
            self.audit.write(json.dumps(record, allow_nan=False) + '\n')
            self.audit.flush()
            os.fsync(self.audit.fileno())
            return True
        except OSError:
            self.get_logger().error('監査ログの保存に失敗したため動作を停止します')
            self.deadline = 0.0
            if self.active and self.active['command'] == '/base/velocity':
                self.active = None
                self.base_pub.publish(Twist())
            else:
                self.cancel_motion()
            return False

    def finish(self, job, reason, **details):
        record = dict(id=job['id'], time=utc_now(), command=job['command'],
                      reason=reason, **details, **self.snapshot(time.monotonic()))
        if not self.save(record):
            record = dict(id=job['id'], reason='audit_unavailable')
        self.results[job['id']] = record
        if len(self.results) > 128:
            self.results.pop(next(iter(self.results)))

    def cancel_motion(self):
        job = self.active
        if job and job['command'] == '/base/velocity':
            self.stop_base('canceled')
        elif job and not job.get('cancel'):
            job['cancel'] = True
            if 'handle' in job:
                job['handle'].cancel_goal_async()

    def stop_base(self, reason):
        job, self.active = self.active, None
        self.base_pub.publish(Twist())
        self.finish(job, reason)

    def watchdog(self):
        with self.lock:
            now = time.monotonic()
            if self.active:
                job = self.active
                expired = now >= min(job['heartbeat'], self.deadline)
                if job['command'] == '/base/velocity':
                    if expired or not self.snapshot(now)['base_available']:
                        self.deadline = 0.0
                        self.stop_base('canceled')
                    elif now >= job['timeout']:
                        self.stop_base('succeeded')
                    else:
                        self.base_pub.publish(job['twist'])
                elif expired or now >= job['timeout'] or not self.snapshot(now)['motion_available']:
                    self.deadline = 0.0
                    self.cancel_motion()
            if self.vision and now >= self.vision['timeout']:
                job, self.vision = self.vision, None
                job['future'].cancel()
                self.finish(job, 'recognition_timeout', model=job['model'])

    def goal_response(self, future):
        with self.lock:
            try:
                handle = future.result()
            except Exception:
                self.deadline = 0.0
                self.finish(self.active, 'goal_response_error')
                return
            if not handle.accepted:
                job, self.active = self.active, None
                self.finish(job, 'goal_rejected')
                return
            self.active['handle'] = handle
            handle.get_result_async().add_done_callback(self.goal_result)
            if self.active.get('cancel'):
                handle.cancel_goal_async()

    def goal_result(self, future):
        with self.lock:
            try:
                result = future.result()
            except Exception:
                self.deadline = 0.0
                self.finish(self.active, 'goal_result_error')
                return
            job, self.active = self.active, None
            code = result.result.error_code.val
            reason = 'succeeded' if result.status == 4 and code == 1 else (
                'canceled' if result.status == 5 else 'motion_failed'
            )
            self.finish(job, reason, moveit_code=code, action_status=result.status)

    def on_vision(self, future):
        with self.lock:
            if not self.vision or future is not self.vision['future']:
                return
            job, self.vision = self.vision, None
            details = dict(model=job['model'], frame_stamp=job['frame_stamp'],
                           frame_received_at=job['frame_received_at'])
            try:
                details.update(detection_result(future.result()))
            except Exception:
                self.finish(job, 'recognition_failed', **details)
                return
            self.finish(job, 'recognized', **details)

    def handle_presence(self, method, path, authorized, payload, mime):
        with self.lock:
            status, reason, extra, media = 401, 'unauthorized', {}, None
            if authorized:
                status, reason = 404, 'unknown_route'
                if method == 'GET' and path == '/presence/state':
                    status, reason = 200, 'ok'
                    extra['media'] = self.presence.state()
                elif method == 'GET' and path == '/microphone/transcripts':
                    status, reason = 200, 'ok'
                    extra['transcripts'] = list(self.presence.transcripts)
                elif method == 'GET' and path.startswith('/presence/media/'):
                    identifier = path.rsplit('/', 1)[1]
                    media = next((item for item in self.presence.items.values()
                                  if item['id'] == identifier), None)
                    if media:
                        status, reason = 200, 'ok'
                elif method == 'POST' and payload is not None and (
                    path in {'/display/image', '/display/avatar', '/speaker/say',
                             '/microphone/transcripts'}
                    or path.startswith('/display/avatar/files/')
                ):
                    try:
                        self.presence.apply(path, payload, mime)
                        status, reason = 200, 'accepted'
                    except (ValueError, OSError, Image.DecompressionBombError):
                        status, reason = 400, 'invalid_media_or_text'
                elif method == 'POST':
                    status, reason = 400, 'invalid_body'
            record = dict(id=uuid4().hex, time=utc_now(), command=path.split('/')[1],
                          method=method, status=status, reason=reason)
            # 頻繁なプレゼンス状態ポーリングを監査ファイルへ書かない。
            if (method == 'POST' or not authorized) and not self.save(record):
                return 503, {'reason': 'audit_unavailable'}, None
            return status, {**record, **extra}, media

    def handle_http(self, method, path, authorized, data=None):
        with self.lock:
            self.watchdog()
            now = time.monotonic()
            permitted = now < self.deadline
            status, reason, frame, goal = 404, 'unknown_route', None, None
            job = dict(id=uuid4().hex, command=path)
            result = None
            vision_frame = None
            base = None
            if not authorized:
                status, reason = 401, 'unauthorized'
            elif data is None and method == 'POST':
                status, reason = 400, 'invalid_json'
            elif method == 'GET' and path in {'/state', '/skills'}:
                status, reason = 200, 'ok'
            elif method == 'GET' and path.startswith('/results/'):
                job_id = path.removeprefix('/results/')
                result = self.results.get(job_id)
                if result:
                    status, reason = 200, 'result'
                elif any(item and item['id'] == job_id for item in (self.active, self.vision)):
                    status, reason = 202, 'pending'
            elif method == 'GET' and path == '/camera/color':
                frame = self.sample('camera', now)
                status, reason = (200, 'ok') if frame else (503, 'camera_stale_or_missing')
            elif method == 'POST' and path == '/motion/enable':
                permitted = True
                status, reason = 200, 'permission_enabled'
            elif method == 'POST' and path in {'/motion/disable', '/arm/stop', '/base/stop'}:
                permitted = False
                active_id = self.active['id'] if self.active else None
                self.cancel_motion()
                status, reason = (202, 'cancel_requested') if active_id else (200, 'idle')
                job['active_id'] = active_id
            elif method == 'POST' and path == '/base/velocity':
                if not permitted:
                    status, reason = 403, 'motion_disabled'
                elif self.active:
                    status, reason = 409, 'busy'
                elif not self.snapshot(now)['base_available']:
                    status, reason = 503, 'base_backend_unavailable'
                else:
                    try:
                        linear, angular, duration = vector(
                            [data['linear_mps'], data['angular_radps'], data['duration_sec']], 3
                        )
                        if not (0 < duration <= 5 and abs(linear) <= 0.7 and abs(angular) <= 3.14):
                            raise ValueError('invalid_velocity')
                        twist = Twist()
                        twist.linear.x, twist.angular.z = float(linear), float(angular)
                        base = dict(twist=twist, timeout=now + duration)
                        status, reason = 202, 'accepted'
                    except (KeyError, ValueError, OverflowError):
                        status, reason = 400, 'invalid_base_target'
            elif method == 'POST' and path in MOTION_FIELDS:
                if not permitted:
                    status, reason = 403, 'motion_disabled'
                elif self.active:
                    status, reason = 409, 'busy'
                elif not self.snapshot(now)['motion_available']:
                    status, reason = 503, 'motion_backend_unavailable'
                else:
                    try:
                        transform = self.tf.lookup_transform('base_link', 'link6', Time()).transform if path == '/arm/pose' else None
                        goal = make_goal(path, data, transform, self.sample('joint_positions', now)[2])
                        status, reason = 202, 'accepted'
                    except (KeyError, ValueError, OverflowError):
                        status, reason = 400, 'invalid_motion_target'
                    except TransformException:
                        status, reason = 503, 'end_effector_transform_unavailable'
            elif method == 'POST' and path == '/vision/recognize':
                labels = data.get('labels')
                model = data.get('model', 'hybrid')
                if (not isinstance(labels, list) or not 1 <= len(labels) <= 8
                        or not all(isinstance(label, str) and 1 <= len(label.strip()) <= 80
                                   for label in labels)):
                    status, reason = 400, 'invalid_labels'
                elif not isinstance(model, str) or model not in {'hybrid', 'sam3', 'yoloe'}:
                    status, reason = 400, 'invalid_model'
                elif self.vision:
                    status, reason = 409, 'recognition_busy'
                else:
                    detector = self.detectors.get(model)
                    vision_frame = self.sample('camera', now)
                    if detector is None or not detector.ready:
                        status, reason = 503, 'recognition_backend_unavailable'
                    elif not vision_frame:
                        status, reason = 503, 'camera_stale_or_missing'
                    else:
                        labels = [label.strip() for label in labels]
                        status, reason = 202, 'recognition_accepted'

            record = dict(
                id=job['id'], time=utc_now(), method=method,
                command=path if status not in {401, 404} else None,
                status=status, reason=reason,
            )
            if authorized:
                record.update(self.snapshot(now))
                record['motion_permitted'] = permitted
                keys = MOTION_FIELDS.get(path, ())
                if goal is not None:
                    record['target'] = {key: data[key] for key in keys if key in data}
                if base is not None:
                    record['target'] = dict(linear_mps=linear, angular_radps=angular,
                                            duration_sec=duration)
                if reason == 'recognition_accepted':
                    record.update(model=model, labels=labels, frame_stamp=vision_frame[3])
                if 'active_id' in job:
                    record['active_id'] = job['active_id']
            if not self.save(record):
                return 503, {'reason': 'audit_unavailable'}, None
            if authorized and status in (200, 202):
                self.deadline = now + LEASE_SECONDS if permitted else 0.0
                if self.active and permitted:
                    self.active['heartbeat'] = now + MOTION_HEARTBEAT
            if base is not None:
                self.active = dict(job, heartbeat=now + MOTION_HEARTBEAT, **base)
                self.base_pub.publish(base['twist'])
            if goal is not None:
                self.active = dict(job, heartbeat=now + MOTION_HEARTBEAT,
                                   timeout=now + MOTION_TIMEOUT)
                try:
                    self.move.send_goal_async(goal).add_done_callback(self.goal_response)
                except Exception:
                    failed, self.active = self.active, None
                    self.deadline = 0.0
                    self.finish(failed, 'goal_dispatch_failed')
                    record.update(status=503, reason='goal_dispatch_failed', motion_permitted=False)
                    return 503, record, None
            if reason == 'recognition_accepted':
                try:
                    future = detector.request(vision_frame[2], labels)
                except (OSError, ValueError):
                    self.finish(job, 'invalid_camera_frame', model=model)
                else:
                    self.vision = dict(job, timeout=now + 21.0, future=future, model=model,
                                       frame_stamp=vision_frame[3], frame_received_at=vision_frame[1])
                    future.add_done_callback(self.on_vision)
            if result is not None:
                record['result'] = result
            if authorized and path == '/skills' and status == 200:
                record['skills'] = SKILLS
            return status, record, frame


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def log_message(self, _format, *args):
        # 生の URL やヘッダーを別のログへ残さない。
        pass

    def respond(self):
        assets = {
            '/presence': ('index.html', 'text/html; charset=utf-8'),
            '/presence/app.js': ('app.js', 'text/javascript; charset=utf-8'),
            '/presence/style.css': ('style.css', 'text/css; charset=utf-8'),
        }
        if self.command == 'GET' and self.path in assets:
            filename, media_type = assets[self.path]
            try:
                body = (self.server.presence_dir / filename).read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.write_response(200, body, media_type)
            return

        token = self.headers.get('X-Moka-Token', '').encode('utf-8')
        authorized = hmac.compare_digest(token, self.server.token)
        presence = self.path in {
            '/display/image', '/display/avatar', '/speaker/say', '/presence/state',
            '/microphone/transcripts',
        } or self.path.startswith(('/display/avatar/files/', '/presence/media/'))
        binary = presence and self.path not in {'/display/avatar', '/microphone/transcripts'}
        data = {}
        mime = self.headers.get_content_type()
        if authorized and self.command == 'POST':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 <= size <= (MAX_MEDIA if binary else 4096):
                    raise ValueError('invalid_length')
                if size:
                    body = self.rfile.read(size)
                    if len(body) != size:
                        raise ValueError('truncated_body')
                    data = body if binary else json.loads(body, parse_constant=lambda _: None)
                if (binary and not isinstance(data, bytes)) or (not binary and not isinstance(data, dict)):
                    raise ValueError('invalid_body')
            except (ValueError, TimeoutError, RecursionError):
                data = None
        if presence:
            status, record, media = self.server.gateway.handle_presence(
                self.command, self.path, authorized, data, mime
            )
            if media:
                self.write_response(status, media['data'], media['mime'], record)
                return
            frame = None
        else:
            status, record, frame = self.server.gateway.handle_http(
                self.command, self.path, authorized, data
            )
        body = frame[2] if frame else json.dumps(record).encode('utf-8')
        self.write_response(status, body, 'image/jpeg' if frame else 'application/json', record, frame)

    def write_response(self, status, body, kind, record=None, frame=None):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; media-src 'self' blob:; img-src 'self' blob:; frame-ancestors 'none'")
        if record and 'id' in record:
            self.send_header('X-Moka-Audit-Id', record['id'])
        if frame:
            self.send_header('X-Moka-Received-At', frame[1])
            self.send_header('X-Moka-Frame-Stamp', f'{frame[3][0]}.{frame[3][1]:09d}')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def main():
    bind = ipaddress.IPv4Address(os.environ.get('MOKA_BIND', '127.0.0.1'))
    if not (bind.is_loopback or bind in ipaddress.IPv4Network('100.64.0.0/10')):
        raise SystemExit('MOKA_BIND にはループバックまたは Tailscale IPv4 を指定してください')
    token = Path(os.environ['MOKA_TOKEN_FILE']).read_bytes().strip()
    if len(token) < 32 or any(byte < 33 or byte > 126 for byte in token):
        raise SystemExit('トークンには32文字以上の空白なし ASCII を指定してください')
    port = int(os.environ.get('MOKA_PORT', '8765'))

    audit_path = os.environ['MOKA_AUDIT_FILE']
    fd = os.open(audit_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as audit, ExitStack() as sockets:
        addresses = [str(bind)] if str(bind) == '127.0.0.1' else [str(bind), '127.0.0.1']
        servers = [
            sockets.enter_context(ThreadingHTTPServer((address, port), Handler))
            for address in addresses
        ]
        rclpy.init()
        gateway = Gateway(audit)
        workers = []
        for server in servers:
            server.gateway = gateway
            server.token = token
            server.presence_dir = Path(os.environ.get('MOKA_PRESENCE_DIR', '/opt/moka/presence'))
            worker = Thread(target=server.serve_forever)
            worker.start()
            workers.append(worker)
        try:
            gateway.get_logger().info(f'モカ用ゲートウェイを {", ".join(addresses)}:{port} で待ち受けます')
            rclpy.spin(gateway)
        except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
            pass
        finally:
            for server in servers:
                server.shutdown()
            for worker in workers:
                worker.join()
            for detector in gateway.detectors.values():
                detector.channel.close()
            gateway.destroy_node()
            rclpy.try_shutdown()
