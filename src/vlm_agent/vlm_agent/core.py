"""ROS 非依存の中核: スキル定義・プロンプト生成・VLM 応答の解釈と検証・姿勢計算。

上位層 (agent_node) と下位層 (skill_server) の両方から使う。rclpy を import しないので
ホストの python3 + pytest だけでテストできる。
"""
import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

TERMINAL_SKILLS = ('done', 'fail')
# look の向き -> カメラ光学フレーム (x 右, y 下, z 奥) のどの軸まわりに何の符号で回すか。
# x 軸まわり +θ で視線 (z) は -y (上) へ、y 軸まわり +θ で視線は +x (右) へ向く。
# shift の向き -> base_frame (x 前, y 左, z 上) の単位ベクトル
SHIFT_DIRECTIONS = {'forward': (1.0, 0.0, 0.0), 'backward': (-1.0, 0.0, 0.0),
                    'left': (0.0, 1.0, 0.0), 'right': (0.0, -1.0, 0.0),
                    'up': (0.0, 0.0, 1.0), 'down': (0.0, 0.0, -1.0)}
LOOK_DIRECTIONS = {'up': ((1.0, 0.0, 0.0), 1.0), 'down': ((1.0, 0.0, 0.0), -1.0),
                   'right': ((0.0, 1.0, 0.0), 1.0), 'left': ((0.0, 1.0, 0.0), -1.0)}


@dataclass
class Limits:
    """1回のスキル呼び出しで許す最大量。VLM の出力はこの範囲にクランプする。"""
    hand_translation_m: float = 0.05
    hand_rotation_deg: float = 15.0
    base_forward_m: float = 0.30
    base_turn_deg: float = 45.0
    approach_distance_m: float = 0.15   # approach で物体の手前に残す距離の上限


@dataclass
class Decision:
    skill: str
    args: dict
    thought: str = ''
    warnings: List[str] = field(default_factory=list)

    @property
    def terminal(self) -> bool:
        return self.skill in TERMINAL_SKILLS

    def to_dict(self) -> dict:
        return {'skill': self.skill, 'args': self.args, 'thought': self.thought,
                'warnings': self.warnings}


class DecisionError(ValueError):
    """VLM の応答が解釈できない/不正。メッセージは次の VLM 呼び出しにそのまま返す。"""


# ---------------------------------------------------------------- スキル定義
def skill_catalog(limits: Limits) -> str:
    """VLM に見せるスキル一覧(英語: 2B クラスの VLM は英語の指示の方が JSON を守りやすい)。"""
    t, r = limits.hand_translation_m, limits.hand_rotation_deg
    f, y = limits.base_forward_m, limits.base_turn_deg
    return '\n'.join([
        f'- move_hand: move the gripper relative to its current pose. args: dx, dy, dz in meters '
        f'(robot base frame: x=forward, y=left, z=up; each |value| <= {t}), '
        f'droll, dpitch, dyaw in degrees (about the gripper\'s own axes; each |value| <= {r}). '
        f'Omitted args are 0.',
        f'- look: turn the wrist camera to see more up, down, left or right, keeping the camera in '
        f'place and without moving the base. args: {{"direction": "up"|"down"|"left"|"right", '
        f'"degrees": <optional, 1..{r}, default {r}>}}. Use this first to change the view, e.g. '
        f'"down" when you only see the ceiling or wall, or to look around the table.',
        f'- shift: move the wrist camera (the whole hand) without changing where it points, to see '
        f'from a slightly different place. args: {{"direction": "forward"|"backward"|"left"|"right"'
        f'|"up"|"down" (robot directions), "meters": <optional, 0.01..{t}, default {t}>}}. '
        f'If the arm cannot go further, it tells you to move the base instead.',
        '- gripper: open or close the gripper. args: {"command": "open"} or {"command": "close"}. '
        'Returns the gap between the fingers; after "close" it tells whether something is held.',
        '- home: move the arm back to its home pose. args: {}. Use it when the arm is in an odd '
        'pose or before driving the base.',
        '- detect: find objects with the segmentation model. args: {"prompt": "<object name in English>"}. '
        'Returns the objects numbered #1, #2, ... with their place in the image (x,y in 0..1 from '
        'the top-left) and, when depth is available, their 3D position in the robot base frame '
        '(x=forward, y=left, z=up, meters).',
        f'- approach: move the gripper straight toward object #N of the latest detect, along the '
        f'direction the gripper is pointing now, stopping "distance" meters before the fingertips '
        f'reach it. args: {{"object": <N, default 1>, "distance": <0..{limits.approach_distance_m}, '
        f'default 0.05>}}. Point the gripper first (move_hand rotation), open it, then approach. '
        f'If the base moved since the last detect, approach detects the object again by itself. '
        f'To grasp: approach with distance 0.1, gripper open, approach again with distance 0.0 '
        f'(fingertips at the object), then gripper close.',
        f'- turn_base: rotate the whole robot (mobile base) in place. args: {{"degrees": <left is +, '
        f'right is -, |degrees| <= {y}>}}. Use it only when look left/right cannot turn the camera '
        f'far enough, or to search another direction of the room. It does not tilt the camera up '
        f'or down. The base cannot move sideways: to reach something on the left or right, turn '
        f'first, look again, then drive.',
        f'- drive_base: drive the mobile base straight. args: {{"meters": <forward is +, '
        f'backward is -, |meters| <= {f}>}}. Use it when the target is out of the arm\'s reach '
        f'(move_hand or approach reports it cannot reach), then detect again. Driving forward '
        f'is checked with the camera and stops short of obstacles (it may move less than asked); '
        f'the camera must face forward (use home first if it does not).',
        '- done: the task is complete. args: {"reason": "..."}',
        '- fail: the task cannot be completed. args: {"reason": "..."}',
    ])


def build_system_prompt(limits: Limits, robot_description: str) -> str:
    return '\n'.join([
        'You control a robot step by step. ' + robot_description.strip(),
        'At each step you see the current camera image, the task and the recent history.',
        'Choose exactly ONE next action from this list:',
        skill_catalog(limits),
        'Prefer small motions and check the result in the next image.',
        'Use detect before moving toward an object you have not located yet.',
        'Read the result of your previous action in the history. If it FAILED, follow the '
        'advice in its message; never repeat an action that just failed. '
        'When the history shows that the task has been achieved, reply with done.',
        'Reply with ONLY one JSON object and nothing else, in this format:',
        '{"thought": "<one short sentence>", "skill": "<name>", "args": {...}}',
    ])


def build_user_prompt(task: str, history: List[dict], step: int, max_steps: int,
                      feedback: str = '') -> str:
    lines = [f'Task: {task.strip()}', f'Step {step} of at most {max_steps}.']
    if history:
        lines.append('Recent history (oldest first):')
        for h in history:
            lines.append('- ' + format_history_entry(h))
    else:
        lines.append('No actions taken yet.')
    if feedback:
        lines.append('Problem with your previous reply: ' + feedback)
    lines.append('What is the next action? Reply with one JSON object.')
    return '\n'.join(lines)


EARLY_FAIL_MESSAGE = (
    'fail was not accepted: only {step} step(s) taken so far (at least {min_steps} needed). '
    'Do not give up yet. Look around first (look up/down/left/right, turn_base, '
    'or detect with a different object name), then decide again.')
OPERATOR_REJECTED_FAIL_MESSAGE = (
    'fail was rejected by the operator: the task is still possible. '
    'Try a different approach (change the viewpoint with look/shift/turn_base, '
    'or detect with a different object name).')


def early_fail_feedback(step: int, min_steps: int) -> Optional[str]:
    """step 手目の fail を受け付けないとき、その理由 (VLM に返す文)。受け付けるなら None。

    step は今回の fail 自身を含む手数。step - 1 手 (実際に動いた手数) が min_steps 未満なら拒否する。
    """
    taken = step - 1
    if taken < int(min_steps):
        return EARLY_FAIL_MESSAGE.format(step=taken, min_steps=int(min_steps))
    return None


# 同じ引数でもう一度やっても状態が変わらないスキル (成功した直後の同じ呼び出しは無意味)
IDEMPOTENT_SKILLS = ('home', 'approach', 'detect', 'gripper')


def repeat_feedback(history: List[dict], skill: str, args: dict, max_same: int = 3) -> Optional[str]:
    """直前と同じ行動の繰り返しを止めるとき、その理由 (VLM に返す文)。実行してよいなら None。

    - 直前と同じスキル・同じ引数で、直前が FAILED: 同じ結果になるので止める
    - 直前と同じで成功していて、繰り返しても状態が変わらないスキル (home / approach 等): 止めて done を促す
    - 少しずつ動かすスキル (move_hand / look / drive_base 等) は、同じ行動が max_same 回続いたら止める
    """
    acted = [h for h in history if h.get('skill') not in TERMINAL_SKILLS]
    if not acted:
        return None
    prev = acted[-1]
    if prev.get('skill') != skill or prev.get('args', {}) != args:
        return None
    call = '%s %s' % (skill, json.dumps(args, ensure_ascii=False, separators=(',', ':')))
    msg = str(prev.get('message', '')).strip()
    if not prev.get('success'):
        return ('you proposed %s again, but it just FAILED in step %s (%s). Repeating it will fail '
                'again: follow the advice in that message or choose a different action.'
                % (call, prev.get('step'), msg))
    if skill in IDEMPOTENT_SKILLS:
        return ('%s already succeeded in step %s (%s); doing it again changes nothing. If the task '
                'is now complete, reply done; otherwise choose the next, different action.'
                % (call, prev.get('step'), msg))
    same = 0
    for h in reversed(acted):
        if h.get('skill') == skill and h.get('args', {}) == args:
            same += 1
        else:
            break
    if same >= int(max_same):
        return ('%s has been repeated %d times in a row. Check the image and the results, then '
                'choose a different action (or done if the task is complete).' % (call, same))
    return None


def format_history_entry(h: dict) -> str:
    args = json.dumps(h.get('args', {}), ensure_ascii=False, separators=(',', ':'))
    status = 'ok' if h.get('success') else 'FAILED'
    msg = str(h.get('message', '')).strip()
    return f"step {h.get('step')}: {h.get('skill')} {args} -> {status}" + (f': {msg}' if msg else '')


# ---------------------------------------------------------------- 応答の解釈
def extract_json_object(text: str) -> dict:
    """応答文から最初に読める JSON オブジェクトを取り出す(``` フェンスや前置きに耐える)。"""
    if not text or not text.strip():
        raise DecisionError('empty reply')
    s = text.strip()
    start = s.find('{')
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(s)):
            c = s[i]
            if in_str:
                if esc:
                    esc = False
                elif c == '\\':
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(s[start:i + 1])
                    except json.JSONDecodeError:
                        break
                    if isinstance(obj, dict):
                        return obj
                    break
        start = s.find('{', start + 1)
    raise DecisionError('no JSON object found in reply')


def _num(args: dict, key: str, warnings: List[str]) -> float:
    v = args.get(key, 0.0)
    if v is None or v == '':
        return 0.0
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise DecisionError(f'argument "{key}" must be a number, got {v!r}')
    if not math.isfinite(x):
        raise DecisionError(f'argument "{key}" must be finite')
    return x


def _clamp(key: str, x: float, lim: float, warnings: List[str]) -> float:
    if abs(x) > lim:
        c = math.copysign(lim, x)
        warnings.append(f'{key}={x:g} exceeds the limit, clamped to {c:g}')
        return c
    return x


def parse_decision(text: str, limits: Limits) -> Decision:
    """VLM の応答を検証済みの Decision にする。不正なら DecisionError。"""
    obj = extract_json_object(text)
    skill = str(obj.get('skill', obj.get('action', ''))).strip().lower()
    args = obj.get('args', {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise DecisionError('"args" must be a JSON object')
    thought = str(obj.get('thought', '')).strip()
    warnings: List[str] = []

    if skill == 'move_hand':
        keys_t = ('dx', 'dy', 'dz')
        keys_r = ('droll', 'dpitch', 'dyaw')
        _warn_unknown(args, keys_t + keys_r, warnings)
        out = {k: _clamp(k, _num(args, k, warnings), limits.hand_translation_m, warnings)
               for k in keys_t}
        out.update({k: _clamp(k, _num(args, k, warnings), limits.hand_rotation_deg, warnings)
                    for k in keys_r})
        if all(abs(v) < 1e-6 for v in out.values()):
            raise DecisionError('move_hand needs at least one non-zero argument')
        return Decision(skill, out, thought, warnings)

    if skill == 'gripper':
        _warn_unknown(args, ('command',), warnings)
        cmd = str(args.get('command', '')).strip().lower()
        if cmd not in ('open', 'close'):
            raise DecisionError('gripper needs {"command": "open"} or {"command": "close"}')
        return Decision(skill, {'command': cmd}, thought, warnings)

    if skill == 'detect':
        _warn_unknown(args, ('prompt',), warnings)
        prompt = str(args.get('prompt', '')).strip()
        if not prompt:
            raise DecisionError('detect needs a non-empty "prompt"')
        return Decision(skill, {'prompt': prompt}, thought, warnings)

    if skill == 'home':
        _warn_unknown(args, (), warnings)
        return Decision(skill, {}, thought, warnings)

    if skill == 'approach':
        _warn_unknown(args, ('object', 'distance'), warnings)
        n = args.get('object', 1)
        try:
            n_int = int(str(n).lstrip('#'))
        except (TypeError, ValueError):
            raise DecisionError(f'approach "object" must be an object number like 1, got {n!r}')
        if n_int < 1:
            raise DecisionError('approach "object" starts at 1')
        dist = _num(args, 'distance', warnings) if 'distance' in args else 0.05
        if dist < 0.0:
            warnings.append(f'distance={dist:g} is negative, using 0')
            dist = 0.0
        dist = _clamp('distance', dist, limits.approach_distance_m, warnings)
        return Decision(skill, {'object': n_int, 'distance': dist}, thought, warnings)

    if skill == 'look':
        _warn_unknown(args, ('direction', 'degrees'), warnings)
        direction = str(args.get('direction', '')).strip().lower()
        if direction not in LOOK_DIRECTIONS:
            raise DecisionError('look needs "direction": one of up, down, left, right')
        deg = abs(_num(args, 'degrees', warnings)) if 'degrees' in args else limits.hand_rotation_deg
        if deg < 1e-6:
            deg = limits.hand_rotation_deg
        deg = _clamp('degrees', deg, limits.hand_rotation_deg, warnings)
        return Decision(skill, {'direction': direction, 'degrees': deg}, thought, warnings)

    if skill == 'shift':
        _warn_unknown(args, ('direction', 'meters'), warnings)
        direction = str(args.get('direction', '')).strip().lower()
        if direction not in SHIFT_DIRECTIONS:
            raise DecisionError('shift needs "direction": one of forward, backward, left, right, '
                                'up, down')
        m = abs(_num(args, 'meters', warnings)) if 'meters' in args else limits.hand_translation_m
        if m < 1e-6:
            m = limits.hand_translation_m
        m = _clamp('meters', m, limits.hand_translation_m, warnings)
        return Decision(skill, {'direction': direction, 'meters': m}, thought, warnings)

    if skill == 'turn_base':
        _warn_unknown(args, ('degrees',), warnings)
        deg = _clamp('degrees', _num(args, 'degrees', warnings), limits.base_turn_deg, warnings)
        if abs(deg) < 1e-6:
            raise DecisionError('turn_base needs a non-zero "degrees"')
        return Decision(skill, {'degrees': deg}, thought, warnings)

    if skill == 'drive_base':
        _warn_unknown(args, ('meters',), warnings)
        m = _clamp('meters', _num(args, 'meters', warnings), limits.base_forward_m, warnings)
        if abs(m) < 1e-6:
            raise DecisionError('drive_base needs a non-zero "meters"')
        return Decision(skill, {'meters': m}, thought, warnings)

    if skill in TERMINAL_SKILLS:
        return Decision(skill, {'reason': str(args.get('reason', thought)).strip()},
                        thought, warnings)

    raise DecisionError(f'unknown skill "{skill}"; use one of move_hand, look, shift, gripper, detect, '
                        f'home, approach, turn_base, drive_base, done, fail')


def _warn_unknown(args: dict, allowed: Tuple[str, ...], warnings: List[str]) -> None:
    extra = sorted(set(args) - set(allowed))
    if extra:
        warnings.append('ignored unknown args: ' + ', '.join(extra))


# ---------------------------------------------------------------- 検出結果の要約
def summarize_detections(prompt: str, width: int, height: int, objects: List[dict],
                         max_items: int = 5) -> Tuple[str, dict]:
    """Sam3ObjectArray 相当の dict 群を VLM 向けの短文と JSON にまとめる。

    objects: {'score','centroid_x','centroid_y','bbox_w','bbox_h'} (pixel)。
    任意で 'xyz' (base_link [m]) を持つ。番号 #1.. はスコア順で、approach の object 番号になる。
    """
    w, h = max(int(width), 1), max(int(height), 1)
    items = []
    for o in sorted(objects, key=lambda o: -float(o.get('score', 0.0)))[:max_items]:
        item = {
            'id': len(items) + 1,
            'score': round(float(o.get('score', 0.0)), 2),
            'x': round(float(o.get('centroid_x', 0.0)) / w, 2),
            'y': round(float(o.get('centroid_y', 0.0)) / h, 2),
            'w': round(float(o.get('bbox_w', 0.0)) / w, 2),
            'h': round(float(o.get('bbox_h', 0.0)) / h, 2),
        }
        if o.get('xyz') is not None:
            item['xyz'] = [round(float(c), 3) for c in o['xyz']]
        items.append(item)
    if not items:
        return f'no "{prompt}" found', {'prompt': prompt, 'count': 0, 'objects': []}
    parts = []
    for i in items:
        s3 = ''
        if 'xyz' in i:
            s3 = ',3D=(%.2f,%.2f,%.2f)m' % tuple(i['xyz'])
        parts.append(f"#{i['id']}(x={i['x']},y={i['y']},size={i['w']}x{i['h']}{s3},"
                     f"score={i['score']})")
    text = f'{len(objects)} "{prompt}" found: ' + ' '.join(parts)
    return text, {'prompt': prompt, 'count': len(objects), 'objects': items}


# ---------------------------------------------------------------- 姿勢計算 (x, y, z, w)
Quat = Tuple[float, float, float, float]


def quat_multiply(a: Quat, b: Quat) -> Quat:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def quat_from_rpy(roll: float, pitch: float, yaw: float) -> Quat:
    cr, sr = math.cos(roll / 2), math.sin(roll / 2)
    cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
    cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
    return (sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy)


def quat_normalize(q: Quat) -> Quat:
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)  # type: ignore[return-value]


def relative_hand_target(position: Tuple[float, float, float], orientation: Quat,
                         args: dict) -> Tuple[Tuple[float, float, float], Quat]:
    """現在の手先姿勢 + move_hand の args -> 目標姿勢。

    並進は基準フレーム(base_link)で加算、回転は手先自身の軸まわり(右から掛ける)。
    """
    px, py, pz = position
    target_p = (px + args.get('dx', 0.0), py + args.get('dy', 0.0), pz + args.get('dz', 0.0))
    d = quat_from_rpy(math.radians(args.get('droll', 0.0)),
                      math.radians(args.get('dpitch', 0.0)),
                      math.radians(args.get('dyaw', 0.0)))
    return target_p, quat_normalize(quat_multiply(orientation, d))


def quat_rotate(q: Quat, v: Tuple[float, float, float]) -> Tuple[float, float, float]:
    """ベクトル v を q で回す。"""
    qc = (-q[0], -q[1], -q[2], q[3])
    r = quat_multiply(quat_multiply(q, (v[0], v[1], v[2], 0.0)), qc)
    return (r[0], r[1], r[2])


def quat_from_axis_angle(axis, angle: float) -> Quat:
    n = math.sqrt(sum(c * c for c in axis)) or 1.0
    s = math.sin(angle / 2) / n
    return (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(angle / 2))


def shift_target(hand_p, hand_q: Quat, direction: str,
                 meters: float) -> Tuple[Tuple[float, float, float], Quat]:
    """shift: 向きはそのまま、手先 (とカメラ) を base_frame の direction へ meters 平行移動。"""
    v = SHIFT_DIRECTIONS[direction]
    return (hand_p[0] + v[0] * meters, hand_p[1] + v[1] * meters,
            hand_p[2] + v[2] * meters), hand_q


def look_target(hand_p, hand_q: Quat, cam_p, cam_q: Quat, direction: str,
                degrees: float) -> Tuple[Tuple[float, float, float], Quat]:
    """look: カメラの位置を保ったまま視線を direction へ degrees 回す手先 (ee_link) の目標姿勢。

    hand_*/cam_* は base_frame から見た手先とカメラ光学フレームの姿勢。手先ごとカメラの
    光学中心まわりに回す (回転 R = q_cam * R_axis * q_cam^-1 を base_frame で左から掛ける)。
    """
    axis, sign = LOOK_DIRECTIONS[direction]
    world_axis = quat_rotate(cam_q, axis)
    d = quat_from_axis_angle(world_axis, sign * math.radians(degrees))
    rel = (hand_p[0] - cam_p[0], hand_p[1] - cam_p[1], hand_p[2] - cam_p[2])
    r = quat_rotate(d, rel)
    new_p = (cam_p[0] + r[0], cam_p[1] + r[1], cam_p[2] + r[2])
    return new_p, quat_normalize(quat_multiply(d, hand_q))


def transform_point(translation, rotation: Quat, p) -> Tuple[float, float, float]:
    """tf (親 <- 子) で子フレームの点 p を親フレームへ。"""
    r = quat_rotate(rotation, p)
    return (r[0] + translation[0], r[1] + translation[1], r[2] + translation[2])


def deproject(u: float, v: float, z: float, fx: float, fy: float, cx: float, cy: float):
    """画素 (u, v) と深度 z [m] -> カメラ光学フレーム (x 右, y 下, z 奥) の 3D 点。"""
    return ((u - cx) * z / fx, (v - cy) * z / fy, z)


def object_depth(depth, cx: float, cy: float, bw: float, bh: float,
                 z_min: float = 0.1, z_max: float = 3.0, frac: float = 0.25) -> Optional[float]:
    """深度画像 (2D 配列, m) で物体中心付近 (bbox の中央 frac 倍の窓) の深度の中央値。

    物体の縁は背景の深度が混ざるので中央だけを見る。有効画素が無ければ None。
    """
    import numpy as np
    h, w = depth.shape[:2]
    hx = max(2, int(bw * frac / 2))
    hy = max(2, int(bh * frac / 2))
    x0, x1 = max(0, int(cx) - hx), min(w, int(cx) + hx + 1)
    y0, y1 = max(0, int(cy) - hy), min(h, int(cy) + hy + 1)
    if x0 >= x1 or y0 >= y1:
        return None
    win = np.asarray(depth[y0:y1, x0:x1], dtype=np.float64).ravel()
    win = win[np.isfinite(win) & (win >= z_min) & (win <= z_max)]
    if win.size < 3:
        return None
    return float(np.median(win))


def depth_to_points(depth, fx: float, fy: float, cx: float, cy: float, stride: int = 4,
                    z_min: float = 0.1, z_max: float = 3.0):
    """深度画像 (2D 配列, m) -> カメラ光学フレーム (x 右, y 下, z 奥) の点群 (N, 3)。stride 画素おき。"""
    import numpy as np
    stride = max(1, int(stride))
    z = np.asarray(depth, dtype=np.float64)[::stride, ::stride]
    v, u = np.mgrid[0:depth.shape[0]:stride, 0:depth.shape[1]:stride]
    m = np.isfinite(z) & (z >= z_min) & (z <= z_max)
    z, u, v = z[m], u[m], v[m]
    return np.stack([(u - cx) * z / fx, (v - cy) * z / fy, z], axis=-1)


def transform_points(translation, rotation: Quat, points):
    """tf (親 <- 子) で点群 (N, 3) を親フレームへ。"""
    import numpy as np
    x, y, z, w = quat_normalize(rotation)
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    return np.asarray(points, dtype=np.float64) @ r.T + np.asarray(translation, dtype=np.float64)


def forward_clearance(points, front_x: float, half_width: float, z_lo: float, z_hi: float,
                      min_points: int = 20) -> Optional[float]:
    """base_frame (x 前, y 左, z 上) の点群から、車体前端 (x = front_x) と前方の障害物の間の距離 [m]。

    車体の幅 (|y| <= half_width) と高さ (z_lo..z_hi、床より上) の範囲で前端より前にある点を障害物とみなす。
    深度のノイズで止まらないよう、近い順に min_points 番目の点の距離を使う。
    障害物の点が min_points 個未満なら None (見えている範囲には何も無い)。
    """
    import numpy as np
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    m = ((pts[:, 0] > front_x) & (np.abs(pts[:, 1]) <= half_width)
         & (pts[:, 2] >= z_lo) & (pts[:, 2] <= z_hi))
    xs = pts[m, 0]
    k = max(1, int(min_points))
    if xs.size < k:
        return None
    return float(np.partition(xs, k - 1)[k - 1] - front_x)


def base_moved(od0, od1, lin_tol: float = 0.01, ang_tol: float = math.radians(1.0)) -> bool:
    """オドメトリ (x, y, yaw, ...) の 2 時点で台車が動いたか。"""
    if od0 is None or od1 is None:
        return False
    return (math.hypot(od1[0] - od0[0], od1[1] - od0[1]) > lin_tol
            or abs(angle_diff(od1[2], od0[2])) > ang_tol)


def predict_after_base_motion(xyz, od0, od1) -> Tuple[float, float, float]:
    """台車が od0 -> od1 と動いたとき、base_frame で見た静止物体 xyz の新しい位置。

    base_frame は台車と一緒に動き、向きも台車と同じとみなす (取付位置のずれは無視するので、
    回転したときは少しずれる。照合には余裕を持った距離を使うこと)。
    """
    c0, s0 = math.cos(od0[2]), math.sin(od0[2])
    wx = od0[0] + c0 * xyz[0] - s0 * xyz[1]          # odom での物体位置
    wy = od0[1] + s0 * xyz[0] + c0 * xyz[1]
    dx, dy = wx - od1[0], wy - od1[1]
    c1, s1 = math.cos(od1[2]), math.sin(od1[2])
    return (c1 * dx + s1 * dy, -s1 * dx + c1 * dy, xyz[2])


def nearest_object(objects: List[dict], p, max_dist: float) -> Optional[int]:
    """3D 位置 ('xyz') が p に一番近い物体の番号 (1 始まり)。max_dist 以内に無ければ None。"""
    best, best_d = None, max_dist
    for i, o in enumerate(objects):
        if 'xyz' not in o:
            continue
        d = math.dist(o['xyz'], p)
        if d <= best_d:
            best, best_d = i + 1, d
    return best


def approach_target(object_xyz, hand_q: Quat, distance: float, tcp_offset: float,
                    tool_axis=(0.0, 0.0, 1.0)) -> Tuple[float, float, float]:
    """手先 (link6) の目標位置: 指先 (link6 から tool_axis 方向に tcp_offset) が、
    今の手先の向きのまま物体の distance 手前に来る位置。"""
    a = quat_rotate(hand_q, tool_axis)
    n = math.sqrt(sum(c * c for c in a)) or 1.0
    k = (tcp_offset + distance) / n
    return (object_xyz[0] - a[0] * k, object_xyz[1] - a[1] * k, object_xyz[2] - a[2] * k)


def gripper_state_text(command: str, gap: Optional[float], hold_threshold: float) -> Tuple[str, Optional[bool]]:
    """指の間隔 gap [m] から VLM 向けの文と把持判定 (close のときだけ True/False)。"""
    if gap is None:
        return f'gripper {command} done (finger gap unknown: no joint_states)', None
    if command == 'open':
        return f'gripper opened (finger gap {gap * 100:.1f} cm)', None
    if gap > hold_threshold:
        return (f'gripper closed on something: an object is held (finger gap {gap * 100:.1f} cm)',
                True)
    return (f'gripper closed completely (finger gap {gap * 100:.1f} cm): nothing is held', False)


def yaw_from_quat(q: Quat) -> float:
    x, y, z, w = q
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def angle_diff(a: float, b: float) -> float:
    """a - b を [-pi, pi] に正規化。"""
    d = a - b
    return math.atan2(math.sin(d), math.cos(d))


def ramp_speed(remaining: float, max_speed: float, min_speed: float, slow_zone: float) -> float:
    """残り量に応じた速度(終盤で減速)。符号は呼び出し側で付ける。"""
    if remaining <= 0.0:
        return 0.0
    if remaining >= slow_zone or slow_zone <= 0.0:
        return max_speed
    return max(min_speed, max_speed * remaining / slow_zone)


def parse_args_json(raw: Optional[str]) -> Dict:
    if not raw:
        return {}
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError('args_json must be a JSON object')
    return obj
