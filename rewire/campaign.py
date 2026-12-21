import argparse
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from config import *


def job_id(alias, arm, task):
    return f'{alias}-{arm}--{task}'


def job_bucket(job):
    arm = job.get('arm', '')
    if arm in {'rewire', 'rw_on_g0', 'rw_notargets', 'rw_random_g0', 'rw_text', 'rw_report', 'otpool', 'otrain', 'ofrozen'}:
        return 'outcome'
    if arm in {'hnoplan', 'hnoqa', 'hnorepair'}:
        return 'hoh_ablation'
    if job.get('type') == 'task_graph':
        return 'secondary'
    return 'primary'


def within_quota(job, live_ids, index, quotas):
    if not quotas:
        return True
    bucket = job_bucket(job)
    cap = quotas.get(bucket)
    if cap is None:
        return True
    used = sum(1 for jid in live_ids if jid in index and job_bucket(index[jid]) == bucket)
    return used < int(cap)


def enqueue(alias, arm, task, split, *, priority=50, bundle=None, job_type=None, depends_on=None):
    path = ROOT / 'jobs' / job_id(alias, arm, task) / 'job.json'
    value = {
        'id': job_id(alias, arm, task),
        'alias': alias,
        'arm': arm,
        'task': task,
        'split': split,
        'priority': priority,
        'bundle': str(bundle) if bundle else None,
    }
    if job_type:
        value['type'] = job_type
    if depends_on:
        value['depends_on'] = depends_on
    old = read_json(path)
    if old and old != value:
        raise RuntimeError('Job identity changed: ' + value['id'])
    if not old:
        save(path, value)
    return value


def prepare():
    if (ROOT / 'manifest.json').exists():
        return manifest()
    tasks = sorted(p.name for p in (GC / 'tasks').iterdir() if (p / 'instruction.md').exists()) if (GC / 'tasks').exists() else []
    m = {
        'protocol': 'playforge-rewire-v1',
        'created_at': time.time(),
        'test': tasks,
        'train': [],
        'screen_train': [],
        'models': MODELS,
        'judge': JUDGE,
        'concurrency': 16,
    }
    save(ROOT / 'manifest.json', m)
    for i, t in enumerate(tasks):
        enqueue('ds1017', 'h0', t, 'test', priority=10 + i)
        enqueue('ds1017', 'rewire', t, 'test', priority=100 + i, job_type='rewire', depends_on=job_id('ds1017', 'h0', t))
    return m


def status():
    counts = {}
    active = []
    complete = []
    issues = []
    for p in sorted((ROOT / 'jobs').glob('*/job.json')):
        j = read_json(p)
        s = read_json(p.parent / 'state.json')
        alive = identity_alive(read_json(p.parent / 'process.json'))
        state = s.get('status', 'queued')
        counts[state] = counts.get(state, 0) + 1
        if alive:
            active.append({'id': j['id'], 'stage': s.get('stage'), 'started_at': s.get('started_at')})
        if state == 'completed':
            complete.append({'id': j['id'], 'split': j['split'], 'score': s.get('score')})
        if state in ['blocked', 'retry']:
            issues.append({'id': j['id'], 'error': s.get('error')})
    out = {'updated': time.time(), 'counts': counts, 'active': active, 'complete': complete, 'issues': issues}
    save(ROOT / 'status.json', out)
    return out


def start_process(command, identity, log, env=None):
    with file_lock(Path(str(identity) + '.spawn.lock')):
        if identity_alive(read_json(identity)):
            return
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('ab') as out:
            p = subprocess.Popen(
                command,
                cwd=CODE,
                env=env or environment('ds1017-h0'),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        save(identity, process_identity(p.pid))


def run():
    with file_lock(ROOT / 'controller.lock', blocking=False):
        save(ROOT / 'controller-process.json', process_identity(os.getpid()))
        while True:
            s = status()
            live = {x['id'] for x in s['active']}
            limit = read_json(ROOT / 'dispatch.json').get('workers', 16)
            if ROOT.exists() and shutil.disk_usage(ROOT).free < 10 * 1024 ** 3:
                limit = 0
                save(ROOT / 'disk-admission-hold.json', {'at': time.time(), 'reason': 'Less than 10 GiB free.'})
            jobs = [read_json(p) for p in (ROOT / 'jobs').glob('*/job.json')]
            order = read_json(ROOT / 'priority-overrides.json')
            quotas = read_json(ROOT / 'paper-priority.json').get('quotas', {})
            index = {j['id']: j for j in jobs}
            for borrowing in [False, True]:
                for j in sorted(jobs, key=lambda x: (order.get(x['id'], x['priority']), x['id'])):
                    if len(live) >= limit:
                        break
                    if not scheduling_allowed(j):
                        continue
                    if not borrowing and not within_quota(j, live, index, quotas):
                        continue
                    folder = ROOT / 'jobs' / j['id']
                    state = read_json(folder / 'state.json')
                    if j['id'] in live or state.get('status') in ['completed', 'blocked']:
                        continue
                    if j.get('depends_on'):
                        dependency = read_json(ROOT / 'jobs' / j['depends_on'] / 'state.json')
                        if dependency.get('status') == 'blocked':
                            save(folder / 'state.json', {
                                'status': 'blocked',
                                'stage': 'dependency',
                                'error': 'Required source unavailable: ' + j['depends_on'],
                                'updated_at': time.time(),
                            })
                            continue
                        if dependency.get('status') != 'completed':
                            continue
                    storage = Path(j.get('storage_root', str(ROOT)))
                    if storage.exists() and shutil.disk_usage(storage).free < 15 * 1024 ** 3:
                        continue
                    if state.get('retry_at', 0) > time.time():
                        continue
                    if (ROOT / 'PAUSE').exists() or read_json(ROOT / 'provider-access-hold.json').get('active'):
                        break
                    start_process([PYTHON, '-B', str(CODE / 'job_worker.py'), j['id']], folder / 'process.json', folder / 'worker.log')
                    live.add(j['id'])
            time.sleep(10)


def start():
    prepare()
    start_process([PYTHON, '-B', str(RUNTIME / 'gateway.py')], ROOT / 'gateway-process.json', ROOT / 'gateway.log')
    import requests
    session = requests.Session()
    session.trust_env = False
    for _ in range(30):
        try:
            health = session.get(f'http://127.0.0.1:{PORT}/health', timeout=2).json()
            assert health['experiment_root'] == str(ROOT) and health['proxy'] is False
            break
        except requests.RequestException:
            time.sleep(.5)
    else:
        raise RuntimeError('Gateway did not start')
    start_process([PYTHON, '-B', str(CODE / 'campaign.py'), 'run'], ROOT / 'controller-process.json', ROOT / 'controller.log')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['prepare', 'start', 'run', 'status'])
    a = p.parse_args()
    if a.action == 'run':
        run()
    elif a.action == 'start':
        start()
        print(json.dumps(status()))
    elif a.action == 'prepare':
        print(json.dumps(prepare()))
    else:
        print(json.dumps(status(), ensure_ascii=False))
