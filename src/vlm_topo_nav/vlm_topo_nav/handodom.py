"""ROS 非依存: 「人力 odom」。台車で運びながら、人が測った距離と回転量を入力して姿勢を積み上げる。

Kobuki のバッテリが無いときの地図作り用。1 行の入力を、(動かす操作の並び, 記録するか, ヒント) にする。

  d <m>        前へ <m> メートル進んだ (後ろへは負の値)。入力があれば、そのあとで記録する
  t <deg>      左へ <deg> 度回った (右は負の値)。回転だけの入力は記録しない
  l <deg>      左へ <deg> 度回った (t と同じ)。符号を間違えないように
  r <deg>      右へ <deg> 度回った (t -<deg> と同じ)
  残りの文章   VLM へのヒント

  例: "d 5"                 5 m 進んだ地点で記録
      "t 90 d 5 entrance"   左へ 90° 回ってから 5 m 進んで、ヒント付きで記録
      "t -90"               右へ 90° 回っただけ (記録しない。次の d で、その向きに進む)
      ""                    今の位置で記録
操作は書いた順に適用する (回ってから進む / 進んでから回る)。
"""
import math
import re
from typing import List, Optional, Tuple

from vlm_topo_nav.graph import Pose2D

Op = Tuple[str, float]      # ('d', メートル) | ('t', 度)
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)'
_TOKEN = re.compile(r'^\s*([dDtTlLrR])\s*(' + _NUM + r')(?:\s*(?:m|cm|deg|°|度)?)?(?=\s|$|[dDtTlLrR])')


def parse_line(text: str) -> Tuple[List[Op], bool, str, str]:
    """1 行の入力 -> (操作の並び, 記録するか, ヒント, エラー文)。

    d / t が先頭に並んでいる間だけ操作として読む。距離 d があれば記録する。
    """
    ops: List[Op] = []
    rest = text.strip()
    while True:
        m = _TOKEN.match(rest)
        if not m:
            break
        kind, val = m.group(1).lower(), float(m.group(2))
        if kind == 'l':
            kind = 't'
        elif kind == 'r':
            kind, val = 't', -val
        if kind == 'd' and abs(val) > 100.0:
            return [], False, '', '距離 %.1f m は大きすぎます (単位は m。上限 100 m)' % val
        if kind == 't' and abs(val) > 360.0:
            return [], False, '', '回転 %.0f° は大きすぎます (単位は度。上限 360°)' % val
        ops.append((kind, val))
        rest = rest[m.end():]
    if not ops and re.match(r'^\s*[dDtTlLrR]\s*[-+.\d]', rest):
        return [], False, '', '数値を読めません: "%s" (例: d 5 / t 90)' % rest.strip()
    capture = any(k == 'd' for k, _ in ops) or not ops
    return ops, capture, rest.strip(), ''


def apply_ops(pose: Pose2D, ops: List[Op]) -> Pose2D:
    """姿勢に操作を順に適用する。"""
    x, y, yaw = pose.x, pose.y, pose.yaw
    for kind, val in ops:
        if kind == 'd':
            x += val * math.cos(yaw)
            y += val * math.sin(yaw)
        else:
            yaw = math.atan2(math.sin(yaw + math.radians(val)), math.cos(yaw + math.radians(val)))
    return Pose2D(x, y, yaw)


def ops_text(ops: List[Op]) -> str:
    return ' '.join(('%+.2f m' % v) if k == 'd' else ('%+.0f°' % v) for k, v in ops) or '-'
