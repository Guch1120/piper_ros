"""sensor_msgs の画像を JPEG にする (Pillow のみ)。

piper-humble-dev コンテナの cv2 4.5.4 は pip の numpy 2.x と噛み合わず、cv_bridge の
cvtColor や cv2.imencode が失敗するため cv2 は使わない。
"""
import io

from PIL import Image as PILImage

_MODES = {
    'rgb8': ('RGB', 'RGB', 3), 'bgr8': ('RGB', 'BGR', 3),
    'rgba8': ('RGBA', 'RGBA', 4), 'bgra8': ('RGBA', 'BGRA', 4),
    'mono8': ('L', 'L', 1), '8UC1': ('L', 'L', 1), '8UC3': ('RGB', 'BGR', 3),
}


def raw_to_pil(msg) -> PILImage.Image:
    enc = msg.encoding
    if enc not in _MODES:
        raise ValueError('unsupported image encoding: %s' % enc)
    mode, raw_mode, ch = _MODES[enc]
    return PILImage.frombuffer(mode, (msg.width, msg.height), bytes(msg.data), 'raw',
                               raw_mode, int(msg.step), 1)


def to_jpeg(msg, compressed: bool, max_width: int = 0, quality: int = 85) -> bytes:
    if compressed:
        img = PILImage.open(io.BytesIO(bytes(msg.data)))
    else:
        img = raw_to_pil(msg)
    img = img.convert('RGB')
    if 0 < max_width < img.width:
        img = img.resize((max_width, max(1, round(img.height * max_width / img.width))),
                         PILImage.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=int(quality))
    return buf.getvalue()
