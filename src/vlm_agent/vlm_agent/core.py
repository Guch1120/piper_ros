"""ROS 非依存の中核: スキル定義・プロンプト生成・VLM 応答の解釈と検証・姿勢計算。

上位層 (agent_node) と下位層 (skill_server) の両方から使う。rclpy を import しないので
ホストの python3 + pytest だけでテストできる。
"""
import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

TERMINAL_SKILLS = ('done', 'fail')


@dataclass
class Limits:
    """1回のスキル呼び出しで許す最大量。VLM の出力はこの範囲にクランプする。"""
    hand_translation_m: float = 0.05
    hand_rotation_deg: float = 15.0
    base_forward_m: float = 0.30
    base_turn_deg: float = 45.0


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
        '- gripper: open or close the gripper. args: {"command": "open"} or {"command": "close"}',
        '- detect: find objects with the segmentation model. args: {"prompt": "<object name in English>"}. '
        'Returns how many were found and where they are in the image (x,y in 0..1 from the top-left).',
        f'- turn_base: rotate the mobile base in place. args: {{"degrees": <left is +, right is -, '
        f'|degrees| <= {y}>}}. The base cannot move sideways: to reach something on the left or '
        f'right, turn first, look again, then drive.',
        f'- drive_base: drive the mobile base straight. args: {{"meters": <forward is +, '
        f'backward is -, |meters| <= {f}>}}.',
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

    raise DecisionError(f'unknown skill "{skill}"; use one of move_hand, gripper, detect, '
                        f'turn_base, drive_base, done, fail')


def _warn_unknown(args: dict, allowed: Tuple[str, ...], warnings: List[str]) -> None:
    extra = sorted(set(args) - set(allowed))
    if extra:
        warnings.append('ignored unknown args: ' + ', '.join(extra))


# ---------------------------------------------------------------- 検出結果の要約
def summarize_detections(prompt: str, width: int, height: int, objects: List[dict],
                         max_items: int = 5) -> Tuple[str, dict]:
    """Sam3ObjectArray 相当の dict 群を VLM 向けの短文と JSON にまとめる。

    objects: {'score','centroid_x','centroid_y','bbox_w','bbox_h'} (pixel)
    """
    w, h = max(int(width), 1), max(int(height), 1)
    items = []
    for o in sorted(objects, key=lambda o: -float(o.get('score', 0.0)))[:max_items]:
        items.append({
            'score': round(float(o.get('score', 0.0)), 2),
            'x': round(float(o.get('centroid_x', 0.0)) / w, 2),
            'y': round(float(o.get('centroid_y', 0.0)) / h, 2),
            'w': round(float(o.get('bbox_w', 0.0)) / w, 2),
            'h': round(float(o.get('bbox_h', 0.0)) / h, 2),
        })
    if not items:
        return f'no "{prompt}" found', {'prompt': prompt, 'count': 0, 'objects': []}
    parts = [f"(x={i['x']},y={i['y']},size={i['w']}x{i['h']},score={i['score']})" for i in items]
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
