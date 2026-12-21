import json
import os
import sys
import time
from pathlib import Path
from config import *
import engine
from recovery import freeze_project, RecoveryBlocked


def execute(job):
    alias, arm, task = job['alias'], job['arm'], job['task']
    condition = alias + '-' + arm
    engine.MODEL = MODELS[alias]
    if job.get('bundle'):
        os.environ['VISRSI_BUNDLE'] = job['bundle']
    else:
        os.environ.pop('VISRSI_BUNDLE', None)
    folder = ROOT / 'jobs' / job['id']
    state = read_json(folder / 'state.json')
    state.update(status='running', started_at=state.get('started_at', time.time()))

    def stage(name, **extra):
        state.update(stage=name, updated_at=time.time(), **extra)
        save(folder / 'state.json', state)

    previous = None
    document = ''
    is_cc = arm == 'cc'
    noqa = arm.endswith('-noqa')
    if not is_cc:
        stage('planning')
        document = engine.planner(condition, task, 1, None, None, [])
    for step in range(1, 4):
        checkpoint = folder / f'pass-{step}.json'
        if checkpoint.exists():
            record = read_json(checkpoint)
            previous = Path(record['developer'])
            if record['final']:
                break
            continue
        if is_cc:
            prompt = (
                'Read /workspace/task/prompt.md and complete the task. Follow its exact artifact paths.'
                if step == 1
                else 'Continue improving the existing game to better fulfill /workspace/task/prompt.md. Inspect and test it, fix problems, improve completeness, preserve working functionality, and update the required demos.'
            ) + engine.TOOL_NOTE
        elif step == 1:
            prompt = engine.build_extra_instruction(
                mode='outer',
                attempt=1,
                task_dir=GC / 'tasks' / task,
                previous_best=None,
                warm_started=False,
                development_document=document,
                final_iteration=True,
            ) + engine.TOOL_NOTE
        elif noqa:
            prompt = (
                'Improve the existing game against the complete public task, preserving working functionality and updating demos.\n'
                + document
            ) + engine.TOOL_NOTE
        else:
            qa = read_json(folder / f'pass-{step - 1}.json')['qa']
            prompt = (
                'Repair the existing game in the same conversation. Meet the complete public task at /workspace/task/prompt.md. '
                'Use the independent acceptance report below to fix player-visible problems. Preserve working mechanics and update real input replay traces. '
                'This is repair pass ' + str(step - 1) + ' of at most two.\n\n' + document + '\n\n' + json.dumps(qa, ensure_ascii=False)
            ) + engine.TOOL_NOTE
        stage('developing', pass_number=step)
        developer, _ = engine.agent(condition, task, step, 'developer', prompt, previous=previous)
        (developer / 'workspace/game').mkdir(parents=True, exist_ok=True)
        artifact = freeze_project(developer / 'workspace/game', developer / 'control/frozen-artifact.json')
        qa = None
        pub = None
        evidence = None
        if not is_cc and not noqa:
            stage('public_capture')
            evidence = engine.public_evidence(condition, task, step, developer)
            pub = read_json(evidence / 'public_execution.json')
            stage('acceptance_qa')
            qa = engine.tester(condition, task, step, developer, evidence, document)
        final = step == 3 or (qa is not None and qa.get('status') == 'pass' and qa.get('repair_required') is False)
        record = {
            'step': step,
            'developer': str(developer),
            'artifact': artifact,
            'qa': qa,
            'public': pub,
            'evidence': str(evidence) if evidence else None,
            'final': final,
        }
        save(checkpoint, record)
        previous = developer
        if final:
            break
    stage('grading', final_pass=step)
    result = engine.grade(condition, task, step, previous)
    state.update(
        status='completed',
        finished_at=time.time(),
        score=result['score'],
        categories=result['categories'],
        artifact=record['artifact'],
        developer=str(previous),
        judge=str(role_run(condition, task, step, 'judge')),
    )
    save(folder / 'state.json', state)


if __name__ == '__main__':
    folder = ROOT / 'jobs' / sys.argv[1]
    with file_lock(folder / 'job.lock'):
        save(folder / 'process.json', process_identity(os.getpid()))
        try:
            job = read_json(folder / 'job.json')
            arm = job.get('arm', '')
            if job.get('type') == 'task_graph' or arm in {'gffixed', 'gftta', 'gffrozen', 'gfrandom', 'gftext', 'h0extra'}:
                import task_graph
                task_graph.run(job)
            elif job.get('type') == 'hoh_ablation' or arm in {'hnoplan', 'hnoqa', 'hnorepair'}:
                import hoh_ablation_worker
                hoh_ablation_worker.run(job)
            elif job.get('type') in {'outcome_pool', 'outcome', 'rewire'} or arm in {
                'rewire', 'rw_on_g0', 'rw_notargets', 'rw_random_g0', 'rw_text', 'rw_report', 'otpool', 'otrain', 'ofrozen'
            }:
                import outcome_worker
                outcome_worker.run(job)
            else:
                execute(job)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            state = read_json(folder / 'state.json')
            state.update(
                status='blocked' if isinstance(exc, RecoveryBlocked) else 'retry',
                error=repr(exc),
                retry_at=time.time() + 60,
                updated_at=time.time(),
            )
            save(folder / 'state.json', state)
