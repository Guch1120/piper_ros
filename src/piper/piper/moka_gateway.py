"""モカ向けの観察用 HTTP ゲートウェイ。"""

import hmac
import ipaddress
import json
import math
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import RLock, Thread
from uuid import uuid4

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from moveit_msgs.action import MoveGroup
from tf2_ros import Buffer, TransformException, TransformListener
from rclpy.time import Time
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage, JointState
from std_msgs.msg import Bool

from .moka_motion import make_goal
from .moka_vision import create_detectors, detection_result


JOINTS = {f'joint{i}' for i in range(1, 8)}
MAX_AGE = 2.0
LEASE_SECONDS = 60.0
MOTION_HEARTBEAT = 8.0
MOTION_TIMEOUT = 30.0
MOTION_FIELDS = {
    '/arm/move': ('joints_rad',),
    '/arm/pose': ('translation_m', 'rotation_xyzw'),
    '/arm/gripper': ('opening',),
}
SKILLS = {
    'GET /state': {},
    'GET /camera/color': {},
    'POST /motion/enable': {},
    'POST /motion/disable': {},
    'POST /arm/move': {'joints_rad': 'joint1〜joint6 の絶対角度 [rad]'},
    'POST /arm/pose': {'translation_m': '現在の link6 座標系の相対 xyz [m]',
                       'rotation_xyzw': '相対回転の単位クォータニオン。省略時は姿勢維持'},
    'POST /arm/gripper': {'opening': '0 が閉、1 が開'},
    'POST /arm/stop': {},
    'POST /vision/recognize': {'labels': '検出対象の名前の配列（最大8件）',
                               'model': 'sam3 または yoloe。既定は sam3'},
    'GET /results/{id}': {},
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
        self.create_timer(0.1, self.watchdog)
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
        return dict(
            motion_permitted=now < self.deadline,
            motion_available=bool(joints and enabled and enabled[2] and self.move.server_is_ready()),
            joint_positions=joints[2] if joints else None,
            joint_received_at=joints[1] if joints else None,
            driver_enabled=enabled[2] if enabled else None,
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
        if job and not job.get('cancel'):
            job['cancel'] = True
            if 'handle' in job:
                job['handle'].cancel_goal_async()

    def watchdog(self):
        with self.lock:
            now = time.monotonic()
            if self.active and (
                now >= min(self.active['heartbeat'], self.active['timeout'], self.deadline)
                or not self.snapshot(now)['motion_available']
            ):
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

    def handle_http(self, method, path, authorized, data=None):
        with self.lock:
            self.watchdog()
            now = time.monotonic()
            permitted = now < self.deadline
            status, reason, frame, goal = 404, 'unknown_route', None, None
            job = dict(id=uuid4().hex, command=path)
            result = None
            vision_frame = None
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
            elif method == 'POST' and path in {'/motion/disable', '/arm/stop'}:
                permitted = False
                active_id = self.active['id'] if self.active else None
                self.cancel_motion()
                status, reason = (202, 'cancel_requested') if active_id else (200, 'idle')
                job['active_id'] = active_id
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
                        goal = make_goal(path, data, transform)
                        status, reason = 202, 'accepted'
                    except (KeyError, ValueError, OverflowError):
                        status, reason = 400, 'invalid_motion_target'
                    except TransformException:
                        status, reason = 503, 'end_effector_transform_unavailable'
            elif method == 'POST' and path == '/vision/recognize':
                labels = data.get('labels')
                model = data.get('model', 'sam3')
                if (not isinstance(labels, list) or not 1 <= len(labels) <= 8
                        or not all(isinstance(label, str) and 1 <= len(label.strip()) <= 80
                                   for label in labels)):
                    status, reason = 400, 'invalid_labels'
                elif not isinstance(model, str) or model not in {'sam3', 'yoloe'}:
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
        token = self.headers.get('X-Moka-Token', '').encode('utf-8')
        authorized = hmac.compare_digest(token, self.server.token)
        data = {}
        if authorized and self.command == 'POST':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 <= size <= 4096:
                    raise ValueError('invalid_length')
                if size:
                    data = json.loads(self.rfile.read(size), parse_constant=lambda _: None)
                if not isinstance(data, dict):
                    raise ValueError('invalid_object')
            except (ValueError, TimeoutError, RecursionError):
                data = None
        status, record, frame = self.server.gateway.handle_http(
            self.command, self.path, authorized, data
        )
        body = frame[2] if frame else json.dumps(record).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'image/jpeg' if frame else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if 'id' in record:
            self.send_header('X-Moka-Audit-Id', record['id'])
        if frame:
            self.send_header('X-Moka-Received-At', frame[1])
            self.send_header('X-Moka-Frame-Stamp', f'{frame[3][0]}.{frame[3][1]:09d}')
        self.end_headers()
        self.wfile.write(body)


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
    with os.fdopen(fd, 'a', encoding='utf-8') as audit, HTTPServer((str(bind), port), Handler) as server:
        rclpy.init()
        gateway = Gateway(audit)
        server.gateway = gateway
        server.token = token
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            gateway.get_logger().info(f'モカ用ゲートウェイを {bind}:{port} で待ち受けます')
            rclpy.spin(gateway)
        except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
            pass
        finally:
            server.shutdown()
            worker.join()
            for detector in gateway.detectors.values():
                detector.channel.close()
            gateway.destroy_node()
            rclpy.try_shutdown()
