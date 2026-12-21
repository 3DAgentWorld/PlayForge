import ast
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from config import *
from recovery import RecoveryBlocked,freeze_project,project_fingerprint
import engine
import graph_evidence
from graph_review import optimize
from graph_api import call,InvalidReview,digest

MODES={'gftta':'trained','gffixed':'fixed','gffrozen':'frozen','gfrandom':'random','h0extra':'ordinary','gftext':'trained'}
_ORIGINAL_COPY=engine.copy_workspace

def compact_copy(source,destination):
    if source.name!='workspace':return _ORIGINAL_COPY(source,destination)
    destination.mkdir(parents=True,exist_ok=True)
    for child in source.iterdir():
        if child.name in ['game','task','harness']:
            if child.is_dir():_ORIGINAL_COPY(child,destination/child.name)
            elif child.is_file():shutil.copy2(child,destination/child.name)
        elif child.is_file() and child.stat().st_size<200000:
            shutil.copy2(child,destination/child.name)

EDITOR='''Improve the local harness for this one game using the selected public evidence workflow.
This is not a new game build. Do not modify /workspace/game, which is read-only.
Read /workspace/inputs/selection.json, packet.json, and the rendered frames in /workspace/inputs/frames.
Inspect the current game code to design concrete helper tools and developer instructions that address supported public observations.
Write /workspace/bundle/harness.json with schema {"description":"...","prompts":{"developer":"..."},"hooks":{}}.
Write at least one executable standard-library Python helper under /workspace/bundle/tools/ with --help.
Helpers may inspect actual game source, trace formats or rendered evidence, and print actionable observations.
Do not invent Godot APIs or replace actual runtime tests with static claims. Explain tool limits.
Developer instructions must name when/how to run the tool from /workspace/harness/tools.
Preserve functioning controls, progression and scenes. Limit changes to evidence-supported needs.
Do not modify the mandatory QA, scoring, model, pass counts or provider behavior. No task-external files, network access or benchmark evaluators.
If a previous bundle is supplied, revise it using the new evidence rather than accumulating rituals.
Check helper syntax and --help. Write a short rationale.txt. The helpers must be used, not just listed.
'''

def validate_bundle(path):
    spec=read_json(path/'harness.json')
    if not isinstance(spec,dict):raise ValueError('Harness specification must be a JSON object')
    if not isinstance(spec.get('description'),str):raise ValueError('Missing description')
    prompts=spec.get('prompts',{})
    if not isinstance(prompts,dict) or set(prompts)!={'developer'} or not isinstance(prompts['developer'],str) or len(prompts['developer'])>16000:raise ValueError('Only a concise developer extension is allowed')
    if spec.get('hooks',{}):raise ValueError('Hooks are fixed off for this experiment')
    scripts=list((path/'tools').glob('*.py'))
    if not scripts:raise ValueError('Missing executable helper')
    for p in path.rglob('*'):
        if p.is_symlink():raise ValueError('No bundle symlinks')
        if p.is_file():
            if p.stat().st_size>200000:raise ValueError('Oversize bundle file')
            text=p.read_text(errors='replace')
            if any(s in text.lower() for s in ['/tests','/benchmark','rubric.json','/home/hdd','api_key','requests.','httpx.','urllib.','socket.']):raise ValueError('Forbidden external reference')
            if p.suffix=='.py':ast.parse(text)
    return spec

def make_bundle(condition,task,round_no,root,packet,selection,retained,last_bundle):
    target=root/'bundle'
    if (target/'frozen.json').exists():return target
    inputs=root/'editor-inputs';shutil.copytree(packet,inputs,dirs_exist_ok=True)
    save(inputs/'selection.json',selection)
    if last_bundle:shutil.copytree(last_bundle,inputs/'previous_bundle',dirs_exist_ok=True)
    os.environ['VISRSI_INPUTS']=str(inputs);os.environ.pop('VISRSI_BUNDLE',None)
    previous=None;prompt=EDITOR
    try:
        for attempt in range(3):
            role='local-editor'+('' if not attempt else '-format-'+str(attempt))
            run,_=engine.agent(condition,task,round_no,role,prompt,game=retained/'workspace/game',previous=previous)
            source=run/'workspace/bundle'
            try:
                validate_bundle(source)
                for helper in sorted((source/'tools').glob('*.py')):
                    result=subprocess.run(sandbox(run)+[PYTHON,'/workspace/bundle/tools/'+helper.name,'--help'],
                        env=environment(condition),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
                    (run/'logs'/(helper.name+'.help.log')).write_text(result.stdout)
                    if result.returncode:raise ValueError('Helper --help failed: '+result.stdout[-500:])
                shutil.copytree(source,target,dirs_exist_ok=True)
                save(target/'frozen.json',{'files':{str(p.relative_to(target)):sha(p) for p in target.rglob('*') if p.is_file()},
                    'task':task,'round':round_no,'at':time.time(),'source_editor':str(run),'scope':'this task only'})
                return target
            except (ValueError,SyntaxError,subprocess.TimeoutExpired) as exc:
                previous=run;prompt=EDITOR+'\nCorrect your existing bundle after mechanical validation failed: '+str(exc)
        raise RecoveryBlocked('Task-local editor could not produce a valid bundle')
    finally:os.environ.pop('VISRSI_INPUTS',None)


def gate(condition,task,round_no,root,old_packet,new_packet):
    cached=read_json(root/'gate.json')
    if cached:return cached
    old,old_images=graph_evidence.load(old_packet);new,new_images=graph_evidence.load(new_packet)
    before,after=old['execution'],new['execution']
    hard=(not after.get('build_ok')) or (before.get('num_demos',0)>0 and not after.get('num_demos',0))
    if hard:
        result={'accept':False,'reason':'Public build or all replay evidence regressed','decisions':[]}
    else:
        decisions=[]
        def validate(v):
            if v.get('preferred') not in ['A','B','tie'] or not isinstance(v.get('reason'),str) or not isinstance(v.get('regression'),bool):raise InvalidReview('Invalid acceptance comparison')
        for order in range(2):
            pair=[(old,old_images),(new,new_images)] if order==0 else [(new,new_images),(old,old_images)]
            prompt=('Compare two anonymous versions against their shared public game instructions. '
                'Inspect actual image evidence and input/replay facts. Prefer preserved functionality, supported content and clear visual feedback. '
                'Do not reward extra prose or claimed features that are not evidenced. Choose tie when evidence is insufficient. '
                'Report whether your preferred version has an observed material regression relative to the other. '
                'Return JSON {"preferred":"A|B|tie","regression":false,"reason":"evidence-based explanation"}.\n')
            images=[]
            for label,(public,pics) in zip(['A','B'],pair):
                prompt+=label+' evidence:\n'+json.dumps(public,ensure_ascii=False)+'\n'
                images.extend([(label+'/'+name,p) for name,p in pics])
            try:
                decision=call(condition,task,round_no,prompt,images,root/f'gate-order-{order}',validator=validate)
            except (RecoveryBlocked,InvalidReview) as exc:
                decision={'preferred':'tie','regression':False,'reason':'Comparison unavailable: '+str(exc)}
            decisions.append(decision)
        accepted=all(d['preferred']==('B' if i==0 else 'A') and not d['regression'] for i,d in enumerate(decisions))
        result={'accept':accepted,'decisions':decisions,'reason':'Both presentation orders must prefer the candidate without observed regression'}
    result['at']=time.time();save(root/'gate.json',result);return result


def run(job):
    alias,arm,task=job['alias'],job['arm'],job['task'];condition=alias+'-'+arm;mode=MODES[arm]
    engine.MODEL=MODELS[alias];engine.copy_workspace=compact_copy
    protocol=read_json(ROOT/'task-graph-protocol.json')
    if job.get('protocol_sha256')!=sha(ROOT/'task-graph-protocol.json'):raise RecoveryBlocked('Task-local protocol changed')
    if arm=='gftext' and job.get('ablation_spec_sha256')!=sha(ROOT/'visual-review-ablation.json'):
        raise RecoveryBlocked('Visual review ablation specification changed')
    implementation=dict(protocol['implementation'])
    for path in sorted((ROOT/'protocol-addenda').glob('graph-compat-*.json')):
        amendment=read_json(path)
        if amendment.get('base_protocol_sha256')!=sha(ROOT/'task-graph-protocol.json'):
            raise RecoveryBlocked('Compatibility amendment belongs to another protocol')
        for name,change in amendment['implementation_changes'].items():
            if implementation.get(name)!=change['before']:
                raise RecoveryBlocked('Compatibility amendment chain mismatch: '+name)
            implementation[name]=change['after']
    for name,expected in implementation.items():
        if sha(CODE/name)!=expected:raise RecoveryBlocked('Task-local implementation changed: '+name)
    folder=ROOT/'jobs'/job['id'];state=read_json(folder/'state.json')
    state.update(status='running',started_at=state.get('started_at',time.time()),implementation=implementation)
    def stage(s,**extra):state.update(stage=s,updated_at=time.time(),**extra);save(folder/'state.json',state)
    source=ROOT/'jobs'/job['depends_on'];source_state=read_json(source/'state.json')
    if source_state.get('status')!='completed':raise RecoveryBlocked('Shared HoH prefix unavailable')
    original=Path(source_state['developer']);last_pass=read_json(source/f"pass-{source_state['final_pass']}.json")
    retained=original;evidence=Path(last_pass['evidence']);qa=last_pass['qa'];last_bundle=None
    document=(loop_dir(alias+'-h0',task,1)/'development_document.md').read_text()
    root=ROOT/'local-graph'/condition/task;root.mkdir(parents=True,exist_ok=True)
    prefix={'source_job':job['depends_on'],'developer':str(original),'artifact':project_fingerprint(original/'workspace/game')['sha256']}
    if read_json(root/'prefix.json') and read_json(root/'prefix.json')!=prefix:raise RecoveryBlocked('Shared prefix changed')
    save(root/'prefix.json',prefix)
    for round_no in [1,2]:
        r=root/f'round-{round_no}';completed=read_json(r/'complete.json')
        if completed:
            retained=Path(completed['retained']);evidence=Path(completed['evidence']);qa=completed['qa']
            last_bundle=Path(completed['bundle']) if completed.get('bundle') else None
            continue
        stage('public_graph_sampling',round=round_no)
        packet=r/'before';public,images=graph_evidence.prepare(packet,GC/'tasks'/task/'instruction.md',retained,evidence,qa)
        bundle=None;selection=None
        if mode!='ordinary':
            carry=root/f'round-{round_no-1}'/'search/policy-wave-1.npz'
            review_args={'evidence_mode':'text'} if arm=='gftext' else {}
            selection=optimize(condition,task,round_no,r/'search',public,images,mode,carry if carry.exists() else None,**review_args)
            if selection['selected'] is None:
                save(r/'complete.json',{'retained':str(retained),'evidence':str(evidence),'qa':qa,'bundle':str(last_bundle) if last_bundle else None,
                    'accepted':False,'reason':'All auxiliary graph evaluations unavailable','at':time.time()});continue
            stage('local_harness_editing',round=round_no)
            try:bundle=make_bundle(condition,task,round_no,r,packet,selection,retained,last_bundle)
            except RecoveryBlocked as exc:
                save(r/'complete.json',{'retained':str(retained),'evidence':str(evidence),'qa':qa,'bundle':str(last_bundle) if last_bundle else None,
                    'accepted':False,'reason':'Auxiliary bundle unavailable: '+str(exc),'at':time.time()});continue
            os.environ['VISRSI_BUNDLE']=str(bundle)
        else:os.environ.pop('VISRSI_BUNDLE',None)
        stage('developing',round=round_no)
        prompt=('Continue improving this existing game against its complete public task. Preserve working controls, features and progression. '
                'Inspect and test actual gameplay and update real input replay demonstrations. This is local improvement round '+str(round_no)+' of two.\n'+document+'\nPublic QA:\n'+json.dumps(qa,ensure_ascii=False)+engine.TOOL_NOTE)
        if selection:prompt+='\nAdditional independently checked public evidence:\n'+json.dumps(selection['selected']['verification'],ensure_ascii=False)
        try:
            developer,_=engine.agent(condition,task,round_no,'developer',prompt,previous=retained)
            freeze_project(developer/'workspace/game',developer/'control/frozen-artifact.json')
            os.environ.pop('VISRSI_BUNDLE',None)
            stage('public_capture',round=round_no);new_evidence=engine.public_evidence(condition,task,round_no,developer)
            stage('acceptance_qa',round=round_no);new_qa=engine.tester(condition,task,round_no,developer,new_evidence,document)
            graph_evidence.prepare(r/'after',GC/'tasks'/task/'instruction.md',developer,new_evidence,new_qa)
            stage('regression_gate',round=round_no);decision=gate(condition,task,round_no,r,packet,r/'after')
            if decision['accept']:retained,evidence,qa=developer,new_evidence,new_qa
            save(r/'candidate.json',{'developer':str(developer),'evidence':str(new_evidence),'qa':new_qa,'gate':decision})
        except RecoveryBlocked as exc:
            decision={'accept':False,'reason':'Additional improvement unavailable: '+str(exc)}
            save(r/'gate.json',decision)
        finally:os.environ.pop('VISRSI_BUNDLE',None)
        last_bundle=bundle or last_bundle
        save(r/'complete.json',{'retained':str(retained),'evidence':str(evidence),'qa':qa,'bundle':str(last_bundle) if last_bundle else None,
            'accepted':decision['accept'],'at':time.time()})
    stage('grading',final_pass=3)
    artifact=project_fingerprint(retained/'workspace/game')['sha256'];reused=artifact==prefix['artifact']
    result=source_state if reused else engine.grade(condition,task,3,retained)
    state.update(status='completed',finished_at=time.time(),score=result['score'],categories=result['categories'],
        artifact={'sha256':artifact},developer=str(retained),judge=source_state.get('judge') if reused else str(role_run(condition,task,3,'judge')),
        shared_prefix=prefix,reused_prefix_score=reused,graph_mode=mode,adaptation_root=str(root))
    save(folder/'state.json',state)
