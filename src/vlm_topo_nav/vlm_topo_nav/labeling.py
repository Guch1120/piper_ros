"""ROS 非依存: VLM に地点のラベルを付けさせるプロンプトと、応答の解釈。SAM3 結果の集約。"""
import json
import math
import re
from typing import Dict, List, Optional, Tuple

# 地図の目印に向かない物 (動く・どこにでもある・広すぎる背景)。VLM が挙げても SAM3 には渡さない
DEFAULT_IGNORE = (
    'person', 'people', 'man', 'woman', 'human', 'robot',
    'floor', 'ground', 'pavement', 'sidewalk', 'road', 'street',
    'wall', 'ceiling', 'sky', 'cloud', 'light', 'shadow',
    'room', 'building', 'building facade', 'structure', 'exterior', 'interior',
    'area', 'space', 'background',
)

SYSTEM_PROMPT = (
    'You label places for a mobile robot that is building a map of a building. '
    'Look at the camera image and reply with ONE JSON object and nothing else.')


def build_label_prompt(max_objects: int, hint: str = '') -> str:
    lines = [
        'Describe this place for a map.',
        'Reply as JSON: {"place": "<short name of the place, e.g. hallway, kitchen, lab entrance, outdoor plaza>", '
        '"description": "<one short sentence>", '
        f'"objects": ["<3 to {max_objects} concrete, distinct, stationary objects visible at near to medium range, '
        'each a simple English noun phrase that a detector can segment, such as door, glass door, stairs, bench, '
        'pillar, railing, planter, trash can, vending machine, desk, shelf, escalator, kiosk, sign>"], '
        '"signs": ["<text written on visible signs, door plates or labels, copied exactly as '
        'written in any language; [] if there is none or it is unreadable>"]}',
        'Do not list people, the floor, ground, pavement, walls, ceiling, sky, whole buildings, or the robot itself.',
        'Do not guess sign text you cannot read.',
    ]
    if hint:
        lines.append('Hint from the operator: ' + hint.strip())
    return '\n'.join(lines)


class LabelError(ValueError):
    pass


def extract_json_object(text: str) -> dict:
    """応答文から最初に読める JSON オブジェクトを取り出す (``` フェンスや前置きに耐える)。"""
    if not text or not text.strip():
        raise LabelError('empty reply')
    s = text.strip()
    start = s.find('{')
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == '\\':
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == '{':
                depth += 1
            elif ch == '}':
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
    raise LabelError('no JSON object in reply')


def normalize_name(name: str) -> str:
    n = re.sub(r'[^a-z0-9 \-]', ' ', str(name).lower())
    n = re.sub(r'\s+', ' ', n).strip()
    for art in ('a ', 'an ', 'the ', 'some '):
        if n.startswith(art):
            n = n[len(art):]
    return n


def parse_label(text: str, max_objects: int, ignore: Tuple[str, ...] = DEFAULT_IGNORE,
                max_signs: int = 5) -> Tuple[str, str, List[str], List[str]]:
    """VLM の応答 -> (place, description, objects, signs)。

    objects は正規化・重複除去・除外済み。signs は表示の文字をそのまま (前後の空白だけ除く)。
    """
    obj = extract_json_object(text)
    place = str(obj.get('place', '') or '').strip()[:60]
    desc = str(obj.get('description', '') or '').strip()[:200]
    raw = obj.get('objects', [])
    if isinstance(raw, str):
        raw = raw.split(',')
    if not isinstance(raw, list):
        raw = []
    names: List[str] = []
    for r in raw:
        n = normalize_name(r if not isinstance(r, dict) else r.get('name', ''))
        if not n or len(n) > 40 or n in ignore or n in names:
            continue
        names.append(n)
        if len(names) >= max_objects:
            break
    if not place and not names:
        raise LabelError('reply has neither "place" nor "objects"')
    return place, desc, names, parse_signs(obj.get('signs'), max_signs)


# 「読めない」「無し」を表す答え。VLM が [] の代わりに書くことがある
_NO_SIGN = {'', 'none', 'n/a', 'na', 'no', 'null', 'unreadable', 'unknown', '-', 'no sign',
            'no signs', 'no text'}


def parse_signs(raw, max_signs: int = 5) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for r in raw:
        s = str(r.get('text', '') if isinstance(r, dict) else r).strip()[:60]
        if s.lower().strip('. ') in _NO_SIGN or s in out:
            continue
        out.append(s)
        if len(out) >= max_signs:
            break
    return out


def aggregate_detections(frames: List[List[dict]], prompts: List[str],
                         min_score: float = 0.0) -> Dict[str, dict]:
    """sam3_bridge_node の /sam3/objects (JSON の配列) を数フレーム分まとめる。

    各要素: {prompt, score, centroid[u,v], area, pos[x,y,z]|None, confirmed:bool, ...}
    戻り値: {prompt: {score, pos, centroid, count, area, confirmed}}。プロンプトごとに
    SAM3 確定済み (confirmed) -> 3D 位置付き -> 高スコアの順で代表を選び、
    count は 1 フレームで見えた個数の最大。
    """
    out: Dict[str, dict] = {}
    for objs in frames:
        per_frame: Dict[str, int] = {}
        for o in objs:
            p = normalize_name(o.get('prompt', ''))
            if p not in prompts or float(o.get('score', 0.0)) < min_score:
                continue
            per_frame[p] = per_frame.get(p, 0) + 1
            cand = {'score': float(o.get('score', 0.0)), 'pos': o.get('pos'),
                    'centroid': o.get('centroid'), 'area': int(o.get('area', 0) or 0),
                    'confirmed': bool(o.get('confirmed', False))}
            best = out.get(p)
            key = (cand['confirmed'], cand['pos'] is not None, cand['score'])
            if best is None or key > (best['confirmed'], best['pos'] is not None, best['score']):
                cand['count'] = best['count'] if best else 0
                out[p] = cand
        for p, c in per_frame.items():
            out[p]['count'] = max(out[p].get('count', 0), c)
    return out


def floor_ratio(frames: List[List[dict]], floor_prompt, width: int,
                height: int) -> Optional[float]:
    """数フレームのうち、床 (floor_prompt またはそのリスト) の面積の合計が最大のものの、画像に占める割合。"""
    if width <= 0 or height <= 0:
        return None
    if isinstance(floor_prompt, str):
        targets = {normalize_name(floor_prompt)}
    else:
        targets = {normalize_name(p) for p in floor_prompt if normalize_name(p)}
    if not targets:
        return None
    best = None
    for objs in frames:
        area = sum(int(o.get('area', 0) or 0) for o in objs
                   if normalize_name(o.get('prompt', '')) in targets)
        best = area if best is None else max(best, area)
    if best is None:
        return None
    return round(min(1.0, best / float(width * height)), 3)


def prompt_area_ratio(objs: List[dict], prompts, width: int, height: int,
                      min_score: float = 0.0) -> float:
    """1 フレームの SAM3 検出結果のうち、指定プロンプト群の合計面積が画像に占める割合 [0.0..1.0]。

    LiDAR 構造変化トリガの前段で、人・移動物が大きく映っている場合に誤発火を抑えるゲートに使う。
    """
    if width <= 0 or height <= 0 or not objs:
        return 0.0
    targets = {normalize_name(p) for p in prompts if normalize_name(p)}
    if not targets:
        return 0.0
    area = sum(int(o.get('area', 0) or 0) for o in objs
               if normalize_name(o.get('prompt', '')) in targets
               and float(o.get('score', 0.0)) >= min_score)
    return round(min(1.0, area / float(width * height)), 3)


def min_prompt_distance(objs: List[dict], prompts, min_score: float = 0.0) -> Optional[float]:
    """1 フレームの SAM3/YOLOE 検出結果のうち、指定プロンプト群の 3D 水平距離の最小値 [m]。

    3D 位置 (pos=[x, y, z]) が付いた検出が無ければ None。
    """
    if not objs:
        return None
    targets = {normalize_name(p) for p in prompts if normalize_name(p)}
    if not targets:
        return None
    best = None
    for o in objs:
        if (normalize_name(o.get('prompt', '')) not in targets or
                float(o.get('score', 0.0)) < min_score):
            continue
        pos = o.get('pos')
        if not pos or len(pos) < 2:
            continue
        d = math.hypot(float(pos[0]), float(pos[1]))
        best = d if best is None else min(best, d)
    return round(best, 3) if best is not None else None
