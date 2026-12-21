import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid
from config import *
from recovery import (GenerationClock, RecoveryBlocked, final_event, terminal_kind,
                      select_session, freeze_project, project_fingerprint, retry_delay)
from access_gate import held
from gameloop.core.prompts import (build_loop_artifacts, build_project_planner_prompt,
                                  build_project_planner_evidence_packet)
from gameloop.adapters.gamecraft_bench.prompts import build_visual_tester_prompt, build_extra_instruction
from gameloop.adapters.gamecraft_bench.planner import (
    _clean_overlay, _validate_overlay, _compose_constrained_document)

TOOL_NOTE = ('\nThe same public replay helper is available to every condition: '
             'python /playtest-tools/playtest.py --project /workspace/game --out /workspace/playtest. '
             'It runs real keyboard/mouse replay and produces videos and PNG frames; '
             'inspect PNG frames with Read. It contains no grading rubric.\n')

def copy_workspace(source, destination):
    if not source.exists():
        destination.mkdir(parents=True,exist_ok=True)
        return
    shutil.copytree(source, destination, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('.godot', '.git', '__pycache__'), symlinks=True)

def invoke(command, env, log, clock_path):
    clock=GenerationClock(clock_path,limit=None)
    with log.open('ab') as out:
        p=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=out,
                           stderr=subprocess.STDOUT,start_new_session=True)
        clock.start(process_identity(p.pid))
        try:
            while True:
                try:return p.wait(timeout=2)
                except subprocess.TimeoutExpired:clock.tick()
        finally:clock.tick(finished=True)

def wait_provider():
    while held():time.sleep(30)

def agent(condition, task, loop, role, prompt, *, game=None, evidence=None, previous=None):
    import extensions
    prompt = extensions.extend_prompt(role, prompt)

    run=role_run(condition,task,loop,role)
    for sub in ['workspace','logs','control','home','tmp']:(run/sub).mkdir(parents=True,exist_ok=True)
    with file_lock(run/'role.lock'):
        signature={'model':MODEL,'effort':'max','role':role,'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(),
                   'game':project_fingerprint(game)['sha256'] if game else None,
                   'evidence':project_fingerprint(evidence)['sha256'] if evidence else None}
        if os.environ.get('VISRSI_INPUTS'):
            signature['inputs_sha256']=project_fingerprint(Path(os.environ['VISRSI_INPUTS']))['sha256']
        old=read_json(run/'control/signature.json')
        if old and old!=signature:raise RecoveryBlocked('Role input changed during recovery')
        if not old:save(run/'control/signature.json',signature)
        if not (run/'control/initialized.json').exists():
            if previous:
                copy_workspace(previous/'workspace',run/'workspace')
                if role=='developer' and previous is not None:
                    shutil.copytree(previous/'control/claude',run/'control/claude',dirs_exist_ok=True)
                    shutil.copy2(previous/'control/session-id.json',run/'control/session-id.json')
            if not (run/'control/session-id.json').exists():
                save(run/'control/session-id.json',{'session_id':str(uuid.uuid4()),'launched':False})
            (run/'workspace/task').mkdir(exist_ok=True)
            shutil.copy2(GC/'tasks'/task/'instruction.md',run/'workspace/task/prompt.md')
            (run/'workspace/role_prompt.txt').write_text(prompt)
            save(run/'control/initialized.json',{'at':time.time(),'parent':str(previous) if previous else None})
        settings={'permissions':{'defaultMode':'bypassPermissions'}}
        import extensions
        extensions.install(run, settings)
        save(run/'control/settings.json',settings)
        while True:
            state=read_json(run/'state.json')
            if state.get('status')=='completed':return run,read_json(run/'terminal.json')
            if state.get('status')=='blocked':raise RecoveryBlocked(state.get('error','Role blocked'))
            logs=sorted((run/'logs').glob('agent-*.jsonl'))
            result=final_event(logs[-1]) if logs else None
            if terminal_kind(result,0)=='finished':
                save(run/'terminal.json',result)
                state.update(status='completed',finished_at=time.time());save(run/'state.json',state)
                return run,result
            wait_provider()
            sid,resuming=select_session(run)
            first=state.get('attempts',0)==0
            save(run/'control/session-id.json',{'session_id':sid,'launched':True})
            state.update(status='running',role=role,session_id=sid,attempts=state.get('attempts',0)+1,
                         started_at=state.get('started_at',time.time()),updated_at=time.time())
            save(run/'state.json',state)
            cli=['claude','--print','--verbose','--output-format','stream-json',
                 '--permission-mode','bypassPermissions','--setting-sources','project',
                 '--settings','/control/settings.json','--strict-mcp-config','--mcp-config','{"mcpServers":{}}',
                 '--disallowedTools','EnterPlanMode,ExitPlanMode,AskUserQuestion,Agent,Task',
                 '--model',MODEL,'--effort','max']
            if role.startswith('planner'):cli+=['--tools','Read']
            instruction=(prompt if first else
                'Continue the interrupted role task from the same conversation and existing files. '
                'The original instructions are in /workspace/role_prompt.txt. Do not restart the project.')
            cli+=(['--resume',sid] if resuming else ['--session-id',sid])+['--',instruction]
            log=run/'logs'/f'agent-{time.time_ns()}.jsonl'
            rc=invoke(sandbox(run,role=role,game=game,evidence=evidence)+cli,environment(condition,run),
                      log,run/'control/generation-clock.json')
            result=final_event(log);kind=terminal_kind(result,rc)
            state.update(status='completed' if kind=='finished' else ('blocked' if kind=='blocked' else 'retry'),
                         termination=kind,returncode=rc,updated_at=time.time())
            save(run/'terminal.json',result or {})
            if kind=='finished':state['finished_at']=time.time()
            else:state['error']=(result or {}).get('result','Interrupted CLI invocation')[:400]
            save(run/'state.json',state)
            if kind=='blocked':raise RecoveryBlocked(state['error'])
            if kind!='finished':time.sleep(min(60,retry_delay(state['attempts'])))

def public_evidence(condition,task,loop,developer):
    run=role_run(condition,task,loop,'evidence')
    folder=run/'workspace/public_evidence'
    if (folder/'public_execution.json').exists():return folder
    if not (developer/'workspace/game/project.godot').exists():
        folder.mkdir(parents=True,exist_ok=True)
        save(folder/'public_execution.json',{'build_ok':False,'num_demos':0,
            'errors':['No project.godot was submitted'],'media':[]})
        return folder
    if not (run/'workspace/game/project.godot').exists():
        copy_workspace(developer/'workspace/game',run/'workspace/game')
    env=environment(condition)
    env.update(GAMECRAFT_BENCH_XVFB_DISPLAY_START='510',GAMECRAFT_BENCH_XVFB_DISPLAY_END='599')
    cmd=sandbox(run)+[PYTHON,'/playtest-tools/playtest.py','--project','/workspace/game','--out','/workspace/public_evidence']
    rc=invoke(cmd,env,run/'logs/capture.log',run/'control/capture-clock.json')
    if rc or not (folder/'public_execution.json').exists():raise RuntimeError('Public evidence capture interrupted')
    return folder

def planner(condition,task,loop,previous_public,previous_qa,history):
    directory=loop_dir(condition,task,loop);directory.mkdir(parents=True,exist_ok=True)
    saved=directory/'development_document.md'
    if saved.exists():return saved.read_text()
    public=(GC/'tasks'/task/'instruction.md').read_text()
    feedback=previous_qa
    clean_history=history
    previous={'evaluated':True,'breakdown_summary':previous_public} if previous_public else None
    artifacts=build_loop_artifacts(loop_index=loop,previous_best=previous,
        previous_demo_evidence=feedback,evidence_history=clean_history,public_task_instruction=public,
        method_name='HoH',task_source_name='GameCraft')
    packet=build_project_planner_evidence_packet(public_execution_snapshot=artifacts['public_execution_snapshot'],
        issues=artifacts['issues'],qa_tester_evidence=feedback,evidence_history=clean_history)
    scaffold=artifacts['development_document']
    prompt=build_project_planner_prompt(loop_index=loop,public_task_instruction=public,
        evidence_packet=packet,scaffold_document=scaffold,final_iteration=loop==LOOPS,
        method_name='HoH',task_source_name='GameCraft')
    save(directory/'planner_inputs.json',{'evidence_packet':packet,'qa_feedback_enabled':condition=='hoh'})
    document=scaffold;errors=[]
    for attempt in range(2):
        role='planner' if attempt==0 else 'planner-repair'
        _,result=agent(condition,task,loop,role,prompt)
        overlay=_clean_overlay(str(result.get('result','')))
        errors=_validate_overlay(overlay,scaffold_document=scaffold)
        if not errors:
            document=_compose_constrained_document(scaffold,overlay);break
        prompt+='\nYour previous response failed output validation:\n'+'\n'.join(errors)+'\nReturn a corrected overlay.'
    save(directory/'planner_validation.json',{'errors':errors,'fallback':bool(errors)})
    saved.write_text(document)
    return document

def tester(condition,task,loop,developer,evidence,document):
    prompt=build_visual_tester_prompt(loop_index=loop,task_dir=Path('/workspace/task'),
        trial={'trial_name':task,'trial_dir':'/workspace/game'},development_document=document,
        screenshot_manifest=read_json(evidence/'public_execution.json'),tester_phase='acceptance',final_iteration=True)
    prompt+=('\nRead /workspace/task/prompt.md for the complete public task. '
             'The submitted /workspace/game and /workspace/public_evidence are read-only. '
             'If running additional probes needs writable imports, copy the project to '
             '/workspace/playtest_game; never modify the submitted project. '
             'Write both reports in /workspace/. Inspect actual PNG frames, not merely source code.\n')+TOOL_NOTE
    game=developer/'workspace/game';game.mkdir(parents=True,exist_ok=True)
    before=project_fingerprint(game)['sha256']
    run,_=agent(condition,task,loop,'tester',prompt,game=game,evidence=evidence)
    assert project_fingerprint(game)['sha256']==before,'Tester modified frozen artifact'
    path=run/'workspace/visual_playtest_report.json'
    try:
        report=read_json(path)
        if report.get('status') not in ['pass','partial','fail','blocked']:raise ValueError('Missing valid status')
    except (ValueError,AttributeError) as exc:
        report={'status':'blocked','remaining_bugs':[],'next_loop_goals':[],
                'preserve':[],'protocol_error':str(exc),'evidence':[]}
    return report

def grade(condition,task,loop,developer):
    run=role_run(condition,task,loop,'judge')
    state=read_json(run/'state.json')
    if state.get('status')=='completed':return state
    if not (run/'control/initialized.json').exists():
        copy_workspace(developer/'workspace/game',run/'workspace/game')
        (run/'control').mkdir(parents=True,exist_ok=True)
        save(run/'control/initialized.json',{'artifact':project_fingerprint(developer/'workspace/game')['sha256']})
    env=environment(condition,run)
    env.update(PYTHONPATH='/benchmark:/runner',GAMECRAFT_BENCH_GODOT_BIN='/usr/local/bin/godot',
               GAMECRAFT_BENCH_XVFB_DISPLAY_START='610',GAMECRAFT_BENCH_XVFB_DISPLAY_END='699')
    attempt=0
    while True:
        if (run/'logs/evaluation-blocked.json').exists():raise RecoveryBlocked('Permanent grading error')
        wait_provider();attempt+=1
        state.update(status='grading',updated_at=time.time());save(run/'state.json',state)
        cmd=sandbox(run,grader=True,task=task)+[PYTHON,'/runner/judge_entry.py']
        rc=invoke(cmd,env,run/'logs/grade.log',run/'control/grading-clock.json')
        b=read_json(run/'logs/verifier/breakdown.json')
        if b and not any('judge failed' in e for e in b.get('errors',[])):
            rubric=read_json(GC/'tasks'/task/'tests/rubric.json')
            req={x['id']:x['aggregated'] for x in b['requirements']}
            categories={c['name']:sum(req[x] for x in c['items'])/len(c['items'])*100 for c in rubric['categories']}
            state.update(status='completed',score=b['reward']*100,categories=categories,
                         build_ok=b['build_ok'],errors=b.get('errors',[]),finished_at=time.time(),returncode=rc)
            save(run/'state.json',state);return state
        state.update(status='retry',attempts=attempt,returncode=rc,updated_at=time.time());save(run/'state.json',state)
        time.sleep(min(60,retry_delay(attempt)))
