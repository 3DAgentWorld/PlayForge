import contextlib
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import time
from common import save


class RecoveryBlocked(RuntimeError):
    pass


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {} if default is None else default


@contextlib.contextmanager
def file_lock(path, blocking=True):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:yield handle
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


def process_identity(pid):
    try:
        text=Path(f'/proc/{pid}/stat').read_text().split(') ',1)[1].split()
        if text[0]=='Z':return None
        return {'pid':int(pid),'start_ticks':text[19],
                'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
    except (OSError,ValueError,IndexError):return None


def identity_alive(identity):
    return bool(identity and process_identity(identity['pid'])==identity)


def runner_alive(run):
    run=Path(run)
    identity=read_json(run/'runner-identity.json')
    if identity:return identity_alive(identity)
    try:
        pid=int((run/'runner.pid').read_text())
        cmd=Path(f'/proc/{pid}/cmdline').read_bytes().decode().split('\0')
        alias,task=run.name.split('--',1)
        return bool(process_identity(pid) and any(x.endswith('/run_one.py') for x in cmd)
                    and task in cmd and alias in cmd)
    except (OSError,ValueError):return False


def final_event(path):
    result=None
    try:
        with Path(path).open() as stream:
            for line in stream:
                try:item=json.loads(line)
                except ValueError:continue
                if item.get('type')=='result':result=item
    except FileNotFoundError:pass
    return result


def terminal_kind(result,rc):
    if rc==124:return 'budget_exhausted'
    if result and not result.get('is_error') and result.get('subtype')=='success':
        if result.get('stop_reason') in ['max_tokens','model_context_window_exceeded']:
            return 'continue_truncated'
        if result.get('stop_reason')=='tool_use':
            return 'continue_tool_use'
        return 'finished'
    status=(result or {}).get('api_error_status')
    if status==400 and (result or {}).get('result') in (
            'API Error: 400 Download multimodal file timed out',
            'Download multimodal file timed out'):
        return 'retry'
    if status in [400,401,403,404,422]:return 'blocked'
    return 'retry'


def last_solver_request(run):
    path=Path(run)/'api-usage.jsonl';last=None
    if path.exists():
        for line in path.read_text().splitlines():
            try:item=json.loads(line)
            except ValueError:continue
            if item.get('stage')=='apps/anthropic/v1/messages':last=item
    return last


def deadline_disconnect_evidence(run,last=None):
    run=Path(run);last=last or last_solver_request(run)
    if not last or last.get('status')!=200 or last.get('stream_error')!='client_disconnected':
        return None
    if last.get('terminal') is not False:return None
    clock=read_json(run/'control/generation-clock.json')
    limit=clock.get('limit',7200)
    if not clock or limit is None or clock.get('active') is not False or limit<=0 or clock.get('charged_seconds',0)<limit:
        return None
    stop=read_json(run/'control/generation-stop.json')
    if stop:
        if stop.get('reason')!='generation_budget_exhausted' or stop.get('process')!=clock.get('process'):
            return None
        cutoff=stop['at'];lower=cutoff-.1;source='explicit_watchdog_stop'
    else:
        cutoff=clock.get('updated_at',0);lower=cutoff-16;source='legacy_exhausted_clock'
    recorded=last.get('recorded_at',0);started=last.get('started_at',0)
    if not (cutoff>0 and started<=cutoff and lower<=recorded<=clock.get('updated_at',0)+30):
        return None
    return {'source':source,'cutoff_at':cutoff,'request_id':last.get('id'),
            'request_started_at':started,'disconnect_at':recorded,'limit':limit}


def unresolved_solver_transport_failure(run):
    last=last_solver_request(run)
    if deadline_disconnect_evidence(run,last):return False
    return bool(last and (last.get('status')!=200 or last.get('stream_error')
                         or last.get('terminal') is False))


def select_session(run):
    control=Path(run)/'control';dest=control/'session-id.json'
    old=read_json(dest)
    sessions=list((control/'claude/projects').glob('**/*.jsonl'))
    if old:
        found=[p for p in sessions if p.stem==old['session_id']]
        if found:return old['session_id'],True
        if old.get('launched'):
            raise RecoveryBlocked('Saved session is missing; refusing a fresh generation')
        return old['session_id'],False
    main=[p for p in sessions if 'subagents' not in p.parts]
    if len(main)>1:raise RecoveryBlocked('Multiple main sessions require explicit recovery')
    if main:
        sid=main[0].stem;save(dest,{'session_id':sid,'launched':True});return sid,True
    if any((Path(run)/'workspace/game').glob('**/*')):
        raise RecoveryBlocked('Existing game but no conversation; refusing regeneration')
    import uuid
    sid=str(uuid.uuid4());save(dest,{'session_id':sid,'launched':False});return sid,False


def restore_hook_counts(run):
    run=Path(run);root=run/'control/hook-state';counts={}
    audit=run/'logs/hook-audit.jsonl'
    if audit.exists():
        for line in audit.read_text().splitlines():
            try:item=json.loads(line)
            except ValueError:continue
            if item.get('event')=='pre_tool_use' and 'tool_count' in item:
                key=hashlib.sha256(item['cwd'].encode()).hexdigest()[:24]
                counts[key]=max(counts.get(key,0),int(item['tool_count']))
    keys=set(counts)|{p.parent.name for p in root.glob('*/state.json')}
    for key in keys:
        path=root/key/'state.json'
        try:current=read_json(path).get('tool_count')
        except ValueError:current=None
        if current is None or current<counts.get(key,0):
            if key not in counts:raise RecoveryBlocked('Hook counter corrupt with no recovery evidence')
            with file_lock(root/key/'state.lock'):
                save(path,{'tool_count':counts[key]+1})
            save(root/key/'recovered-counter.json',{'audit_lower_bound':counts[key],
                'reserved_interrupted_calls':1,'recovered_at':time.time()})


class GenerationClock:
    interval=2.0

    def __init__(self,path,initial=0.0,limit=None):
        self.path=Path(path);self.limit=limit
        saved=read_json(path)
        self.spent=max(float(initial),float(saved.get('charged_seconds',0)))
        self.started=None;self.base=self.spent

    @property
    def remaining(self):return None if self.limit is None else max(0.0,self.limit-self.spent)

    def start(self,identity=None):
        (self.path.parent/'generation-stop.json').unlink(missing_ok=True)
        self.base=self.spent;self.started=time.monotonic();self.identity=identity
        self.tick()

    def tick(self,finished=False):
        elapsed=time.monotonic()-self.started
        self.spent=self.base+elapsed+(0 if finished else self.interval)
        if self.limit is not None:self.spent=min(self.limit,self.spent)
        save(self.path,{'charged_seconds':self.spent,'limit':self.limit,
            'updated_at':time.time(),'active':not finished,'process':self.identity,
            'max_crash_reservation_seconds':self.interval})


def project_fingerprint(project):
    root=Path(project);entries=[]
    if root.exists():
        for p in sorted(root.rglob('*')):
            rel=p.relative_to(root)
            if '.godot' in rel.parts or '.git' in rel.parts or p.suffix in ['.uid','.import']:
                continue
            if p.is_symlink():entries.append((str(rel),'link:'+os.readlink(p)))
            elif p.is_file():entries.append((str(rel),hashlib.sha256(p.read_bytes()).hexdigest()))
    digest=hashlib.sha256(json.dumps(entries,separators=(',',':')).encode()).hexdigest()
    return {'sha256':digest,'files':entries}


def freeze_project(project,record):
    current=project_fingerprint(project);previous=read_json(record)
    if previous and previous['sha256']!=current['sha256']:
        raise RecoveryBlocked('Generated project changed after generation; regrading blocked')
    if not previous:save(record,current)
    return current['sha256']


def retry_delay(attempt):
    return min(1800,15*2**min(max(attempt-1,0),7))
