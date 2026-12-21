import base64
import hashlib
import io
from PIL import Image


def pad_small_images(payload):
    changes = []

    def visit(value, path):
        if isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, path + [i])
        elif isinstance(value, dict):
            source = value.get('source')
            if (value.get('type') == 'image' and isinstance(source, dict)
                    and source.get('type') == 'base64' and isinstance(source.get('data'), str)):
                try:
                    raw = base64.b64decode(source['data'], validate=True)
                    with Image.open(io.BytesIO(raw)) as image:
                        width, height = image.size
                        if width >= 11 and height >= 11:
                            return
                        original = image.convert('RGBA')
                        target = (max(11, width), max(11, height))
                        offset = ((target[0] - width) // 2, (target[1] - height) // 2)
                        padded = Image.new('RGBA', target, (0, 0, 0, 0))
                        padded.paste(original, offset)
                        stream = io.BytesIO()
                        padded.save(stream, format='PNG')
                        encoded = stream.getvalue()
                except (ValueError, OSError):
                    return
                source.update(media_type='image/png', data=base64.b64encode(encoded).decode())
                changes.append({'path': path, 'before_size': [width, height], 'after_size': list(target),
                                'offset': list(offset), 'before_sha256': hashlib.sha256(raw).hexdigest(),
                                'after_sha256': hashlib.sha256(encoded).hexdigest()})
                return
            for key, item in value.items():
                if isinstance(item, (list, dict)):
                    visit(item, path + [key])

    visit(payload, [])
    return changes


def event_metadata(data):
    if not isinstance(data, dict):
        return {'usage': {}, 'model': None, 'stop_reason': None, 'terminal': False}
    message = data.get('message')
    message = message if isinstance(message, dict) else {}
    delta = data.get('delta')
    delta = delta if isinstance(delta, dict) else {}
    usage = {}
    for item in [data.get('usage'), message.get('usage')]:
        if isinstance(item, dict):
            usage.update(item)
    return {'usage': usage, 'model': message.get('model'), 'stop_reason': delta.get('stop_reason'),
            'terminal': data.get('type') == 'message_stop'}


def validate_trace_fields(trace):
    if not isinstance(trace, dict):
        raise ValueError('trace must be an object')
    for event in trace.get('events', []):
        if not isinstance(event, dict):
            raise ValueError('event must be an object')
        int(event['frame'])
        kind = event['type']
        if kind in ['key_press', 'key_down', 'key_up']:
            event['keycode']
        elif kind in ['mouse_move', 'mouse_click', 'mouse_down', 'mouse_up']:
            int(event['x']); int(event['y'])
    int(trace.get('duration_frames', 0))
