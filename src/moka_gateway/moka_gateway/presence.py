"""表示、音声、ローカル文字起こしの受け渡し。"""

from collections import deque
from io import BytesIO
from uuid import uuid4

from PIL import Image


MAX_MEDIA = 16 * 1024 * 1024
AVATAR_STATES = {'idle', 'working', 'creating', 'thinking', 'listening', 'speaking', 'error'}


class Presence:
    def __init__(self):
        self.items = {}
        self.transcripts = deque(maxlen=32)

    def show(self, kind, mime, data):
        item = {'id': uuid4().hex, 'mime': mime, 'data': data}
        if kind in {'image', 'avatar'}:
            self.items.pop('avatar' if kind == 'image' else 'image', None)
        self.items[kind] = item

    def apply(self, path, body, mime):
        if path == '/display/image':
            with Image.open(BytesIO(body)) as image:
                if image.format not in {'JPEG', 'PNG'} or image.width * image.height > 16_000_000:
                    raise ValueError('invalid_image')
                mime = Image.MIME[image.format]
                image.verify()
            self.show('image', mime, body)
        elif path.startswith('/display/avatar/files/'):
            state = path.rsplit('/', 1)[1]
            if state not in AVATAR_STATES or len(body) < 12 or body[4:8] != b'ftyp':
                raise ValueError('invalid_avatar')
            self.items['avatar:' + state] = {'id': uuid4().hex, 'mime': 'video/mp4', 'data': body}
        elif path == '/display/avatar':
            state = body.get('state')
            if not isinstance(state, str) or state not in AVATAR_STATES:
                raise ValueError('invalid_avatar_state')
            video = self.items.get('avatar:' + state)
            if not video:
                raise ValueError('avatar_not_registered')
            self.show('avatar', video['mime'], video['data'])
            self.items['avatar']['state'] = state
        elif path == '/speaker/say':
            if mime == 'audio/wav' and body[:4] == b'RIFF' and body[8:12] == b'WAVE':
                self.show('audio', mime, body)
            elif mime == 'audio/mpeg' and (body.startswith(b'ID3')
                    or len(body) > 1 and body[0] == 255 and body[1] & 224 == 224):
                self.show('audio', mime, body)
            else:
                raise ValueError('invalid_audio')
        else:
            text = body.get('text')
            if not isinstance(text, str) or not 0 < len(text.strip()) <= 3000:
                raise ValueError('invalid_transcript')
            self.transcripts.append({'id': uuid4().hex, 'text': text.strip()})

    def state(self):
        return {
            key: {field: value for field, value in item.items() if field != 'data'}
            for key, item in self.items.items() if ':' not in key
        }
