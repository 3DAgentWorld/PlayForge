from pathlib import Path
import json
import time
from common import TOP_ROOT, save
from recovery import file_lock, read_json

HOLD_PATH = TOP_ROOT / 'provider-access-hold.json'


def held():
    return bool(read_json(HOLD_PATH).get('active'))


def quota_exhausted(status, error):
    if status != 429:
        return False
    try:
        payload = json.loads(error)
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    detail = payload.get('error', payload)
    return isinstance(detail, dict) and any(
        detail.get(key) == 'insufficient_quota' for key in ('code', 'type'))


def trip(status, error, *, model, run):
    quota = quota_exhausted(status, error)
    if not (quota or status == 401 or (status == 403 and 'AccessDenied.Unpurchased' in error)):
        return False
    with file_lock(Path(str(HOLD_PATH) + '.lock')):
        previous = read_json(HOLD_PATH)
        now = time.time()
        save(HOLD_PATH, {
            'active': True,
            'first_seen_at': previous.get('first_seen_at', now) if previous.get('active') else now,
            'updated_at': now, 'status': status, 'model': model, 'run': run,
            'error': error[:1000],
            'reason': ('Provider quota exhausted; suspend requests and dispatch until inference access is verified.'
                       if quota else 'Provider access denied; suspend new dispatch until access is verified.'),
        })
    return True
