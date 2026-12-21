import json
import os
import shutil
import time
from pathlib import Path
import numpy as np
from config import *
import engine
import graph_api
import graph_evidence as ge
import graph_policy as gp
import graph_reviser as grv
import outcome_policy as op
import outcome_evidence as oe
from graph_review import Executor
from task_graph import compact_copy, make_bundle
from recovery import RecoveryBlocked, freeze_project, project_fingerprint

BOOTSTRAP_GRAPHS = gp.INITIAL_PROBE_GRAPHS
REWIRE_ARMS = {'rewire', 'rw_on_g0', 'rw_notargets', 'rw_random_g0', 'rw_text', 'rw_report'}


def public_source(alias, task):
    folder = ROOT / 'jobs' / f'{alias}-h0--{task}'
    state = read_json(folder / 'state.json')
    if state.get('status') != 'completed':
        raise RecoveryBlocked('HoH prefix is unavailable')
    record = read_json(folder / f"pass-{state['final_pass']}.json")
    return {
        'source_job': folder.name,
        'developer': state['developer'],
        'evidence': record['evidence'],
        'artifact': project_fingerprint(Path(state['developer']) / 'workspace/game')['sha256'],
    }


def unchanged_trace_probe(condition, task, trial, developer, reference_developer):
    snapshot = role_run(condition, task, trial, 'old-input-project')
    if not (snapshot / 'control/ready.json').exists():
        target = snapshot / 'workspace/game'
        if target.exists():
            shutil.rmtree(target)
        engine.copy_workspace(developer / 'workspace/game', target)
        trace_target = target / 'demo_outputs'
        if trace_target.exists():
            shutil.rmtree(trace_target)
        source = reference_developer / 'workspace/game/demo_outputs'
        if source.exists():
            shutil.copytree(source, trace_target)
        save(snapshot / 'control/ready.json', {
            'candidate': project_fingerprint(developer / 'workspace/game')['sha256'],
            'traces': project_fingerprint(source)['sha256'] if source.exists() else None,
        })
    return snapshot, engine.public_evidence(condition, task, 10 + trial, snapshot)


def candidate(condition, task, trial, root, graph, reference, ledger, stage, *, evidence_mode='full', preserve_ids=None):
    existing = read_json(root / 'trial.json')
    if existing:
        return existing
    ref_developer = Path(reference['developer'])
    before = root / 'before'
    public, images = oe.prepare(before, task, ref_developer, Path(reference['evidence']), ledger)
    result = {
        'graph': graph,
        'reference_version': reference.get('version_id', 'g0'),
        'available': False,
        'reward': None,
        'accept': False,
        'trial': trial,
        'condition': condition,
        'root': str(root),
    }
    try:
        stage('outcome_graph_review', trial=trial)
        review = Executor(condition, task, trial, root / 'review', public, images, evidence_mode=evidence_mode).execute(graph)
        if not review['available']:
            raise RecoveryBlocked('Graph review unavailable: ' + review.get('error', 'unknown'))
        node_preserve = sorted({pid for n in review['graph'] for pid in n.get('preserve_ids', [])})
        merged_preserve = list(dict.fromkeys((preserve_ids or []) + node_preserve))
        plan_images = [] if evidence_mode == 'text' else images
        plan = oe.contract(condition, task, trial, root, public, plan_images, ledger, review['verification'], preserve_ids=merged_preserve)
        selection = {
            'selected': review,
            'repair_contract': plan,
            'reward_scope': 'Only dual-order executed gameplay replay outcomes decide retention and graph revision.',
        }
        stage('outcome_harness_editing', trial=trial)
        bundle = make_bundle(condition, task, trial, root, before, selection, ref_developer, None)
        os.environ['VISRSI_BUNDLE'] = str(bundle)
        inputs = root / 'editor-inputs'
        save(inputs / 'contract.json', plan)
        os.environ['VISRSI_INPUTS'] = str(inputs)
        prompt = (
            'Improve this existing game under the ONE focused contract below. Read the complete public task first. '
            'Inspect the code, actual supplied frames and replay data. Reproduce uncertain defects before modifying mechanics. '
            'Write an executable helper or use the provided helper to verify the contract. '
            'Preserve every existing working scene, controls, core loop, progression, art asset and demo scenario. '
            'Do not rebuild the game, replace authored art with placeholders, simplify content, remove traces or fake a screenshot. '
            'Change the actual playable game, then run real input replays and inspect the resulting PNG frames. '
            'Keep the previous input traces runnable, add a trace for the changed experience, and preserve its normal-play accessibility. '
            'Report the concrete change and remaining uncertainty in /workspace/change_report.txt. '
            'The public evidence and contract are available under /workspace/inputs.\n'
            + json.dumps(plan, ensure_ascii=False)
            + '\nSpecific helper instructions:\n'
            + read_json(bundle / 'harness.json')['prompts']['developer']
            + engine.TOOL_NOTE
        )
        stage('outcome_developing', trial=trial)
        developer, _ = engine.agent(condition, task, trial, 'outcome-developer', prompt, previous=ref_developer)
        freeze_project(developer / 'workspace/game', developer / 'control/frozen-artifact.json')
        os.environ.pop('VISRSI_INPUTS', None)
        os.environ.pop('VISRSI_BUNDLE', None)
        stage('outcome_public_capture', trial=trial)
        evidence = engine.public_evidence(condition, task, trial, developer)
        oe.prepare(root / 'after', task, developer, evidence, ledger)
        probe, probe_evidence = unchanged_trace_probe(condition, task, trial, developer, ref_developer)
        oe.prepare(root / 'old-input-after', task, probe, probe_evidence, ledger)
        stage('outcome_public_comparison', trial=trial)
        measured = oe.comparison(condition, task, trial, root, before, root / 'after', root / 'old-input-after', ledger)
        result.update(
            measured,
            developer=str(developer),
            evidence=str(evidence),
            contract=plan,
            review={'utility': review['utility'], 'coverage': review['coverage'], 'unique_actionable_checks': review['unique_actionable_checks']},
            artifact=project_fingerprint(developer / 'workspace/game')['sha256'],
        )
    except (RecoveryBlocked, graph_api.InvalidReview) as exc:
        result['error'] = str(exc)
    finally:
        os.environ.pop('VISRSI_INPUTS', None)
        os.environ.pop('VISRSI_BUNDLE', None)
    result['at'] = time.time()
    save(root / 'trial.json', result)
    return result


def choose(prefix, candidates):
    eligible = [x for x in candidates if x['available'] and x['accept'] and x['reward'] > 0]
    if not eligible:
        return {'developer': prefix['developer'], 'artifact': prefix['artifact'], 'selection': 'unchanged-prefix'}
    best = max(eligible, key=lambda x: (x['reward'], -x['trial']))
    return {
        'developer': best['developer'],
        'artifact': best['artifact'],
        'selection': best['condition'] + ':' + str(best['trial']),
        'public_reward': best['reward'],
        'trial': best['trial'],
    }


def choose_recursive(anchor_info, third_trial):
    if third_trial.get('available') and third_trial.get('accept') and (third_trial.get('reward') or 0) > 0:
        return {
            'developer': third_trial['developer'],
            'artifact': third_trial['artifact'],
            'selection': third_trial['condition'] + ':' + str(third_trial['trial']),
            'anchor_version': anchor_info['version_id'],
            'adopted_third_trial': True,
            'public_reward': third_trial['reward'],
            'trial': third_trial['trial'],
        }
    return {
        'developer': anchor_info['developer'],
        'artifact': anchor_info['artifact'],
        'selection': 'retained-anchor:' + anchor_info['version_id'],
        'anchor_version': anchor_info['version_id'],
        'adopted_third_trial': False,
        'public_reward': anchor_info.get('reward', 0.0),
        'trial': anchor_info.get('trial', 0),
    }


def _ensure_initial_pool(alias, task, condition, root, stage, evidence_mode='full'):
    pool_root = ROOT / 'local-outcome' / (alias + '-otpool') / task
    shared_pool = read_json(pool_root / 'pool.json')
    if shared_pool and evidence_mode == 'full':
        return shared_pool, pool_root / 'pool.json'
    local_pool_path = root / 'pool.json'
    existing = read_json(local_pool_path)
    if existing:
        return existing, local_pool_path
    prefix = public_source(alias, task)
    save(root / 'prefix.json', prefix)
    stage('outcome_public_ledger')
    try:
        ledger = oe.make_ledger(condition, task, root)
    except graph_api.InvalidReview as exc:
        raise RecoveryBlocked('Public ledger schema unavailable: ' + str(exc)) from exc
    save(root / 'ledger.json', ledger)
    checklist_ids = [x['id'] for x in ledger['items']]
    init_graphs = [gp.with_initial_directives(g, checklist_ids) for g in BOOTSTRAP_GRAPHS]
    observations = [
        candidate(condition, task, i, root / f'trial-{i}', g, prefix, ledger, stage, evidence_mode=evidence_mode)
        for i, g in enumerate(init_graphs, 1)
    ]
    pool_obj = {
        'prefix': prefix,
        'ledger': ledger,
        'observations': observations,
        'at': time.time(),
        'official_evaluation_used': False,
    }
    save(local_pool_path, pool_obj)
    return pool_obj, local_pool_path


def run_rewire(alias, task, arm, condition, folder, state, root, stage):
    evidence_mode = 'text' if arm == 'rw_text' else 'full'
    signal_mode = 'report_utility' if arm == 'rw_report' else 'replay'
    force_g0 = arm in ('rw_on_g0', 'rw_random_g0')
    strip_targets = arm == 'rw_notargets'

    pool, pool_path = _ensure_initial_pool(alias, task, condition, root, stage, evidence_mode=evidence_mode)
    prefix, ledger = pool['prefix'], pool['ledger']
    observations = pool['observations']
    save(root / 'prefix.json', prefix)

    anchor = grv.select_anchor(prefix, observations, force_starting_game=force_g0)
    save(root / 'anchor.json', anchor)
    anchor_public, anchor_images = oe.prepare(
        root / ('anchor-' + anchor['version_id']),
        task,
        Path(anchor['developer']),
        Path(anchor['evidence']),
        ledger,
    )

    if arm == 'rw_random_g0':
        ctx = ge.context(anchor_public)
        seed = int(graph_api.digest(['rewire-random-g0', task])[:8], 16)
        checklist_ids = [x['id'] for x in ledger['items']]
        sampled = gp.Policy().sample(ctx, np.random.default_rng(seed), uniform=True)
        revised_graph = gp.with_initial_directives(sampled, checklist_ids)
        revision = {
            'diagnosis': 'Uniform random DAG sampled on starting game g0.',
            'graph': revised_graph,
            'anchor_version': anchor['version_id'],
            'issues_to_check': checklist_ids,
            'features_to_preserve': [],
            'used_fallback': False,
        }
        save(root / 'revision.json', revision)
    else:
        stage('rewire_topology_revision')
        revision = grv.revise_graph(
            condition,
            task,
            3,
            root / 'reviser',
            ledger,
            anchor,
            anchor_public,
            anchor_images,
            observations,
            evidence_mode=evidence_mode,
            signal_mode=signal_mode,
            strip_targets=strip_targets,
        )

    third = candidate(
        condition,
        task,
        3,
        root / 'trial-3',
        revision['graph'],
        anchor,
        ledger,
        stage,
        evidence_mode=evidence_mode,
        preserve_ids=revision.get('features_to_preserve', []),
    )
    selected = choose(prefix, observations + [third]) if force_g0 else choose_recursive(anchor, third)
    save(root / 'selected.json', selected)

    stage('grading', final_pass=3)
    unchanged = selected['artifact'] == prefix['artifact']
    source = read_json(ROOT / 'jobs' / prefix['source_job'] / 'state.json') if unchanged else None
    result = source if unchanged else engine.grade(condition, task, 3, Path(selected['developer']))
    state.update(
        status='completed',
        finished_at=time.time(),
        score=result['score'],
        categories=result['categories'],
        developer=selected['developer'],
        artifact={'sha256': selected['artifact']},
        reused_prefix_score=unchanged,
        judge=source['judge'] if unchanged else str(role_run(condition, task, 3, 'judge')),
        selected=selected,
        anchor=anchor,
        revision=revision,
        pool=str(pool_path),
    )
    save(folder / 'state.json', state)


def run(job):
    protocol_path = ROOT / 'outcome-protocol.json'
    if protocol_path.exists() and 'outcome_protocol_sha256' in job:
        spec = read_json(protocol_path)
        if job['outcome_protocol_sha256'] != sha(protocol_path):
            raise RecoveryBlocked('Outcome protocol changed')
        for name, h in spec.get('implementation', {}).items():
            if sha(CODE / name) != h:
                raise RecoveryBlocked('Outcome implementation changed: ' + name)
    alias, task, arm = job['alias'], job['task'], job['arm']
    condition = alias + '-' + arm
    engine.MODEL = MODELS[alias]
    engine.copy_workspace = compact_copy
    graph_api.REVIEW_EFFORT = 'max'
    folder = ROOT / 'jobs' / job['id']
    state = read_json(folder / 'state.json')
    state.update(status='running', started_at=state.get('started_at', time.time()))

    def stage(name, **kwargs):
        state.update(stage=name, updated_at=time.time(), **kwargs)
        save(folder / 'state.json', state)

    root = ROOT / 'local-outcome' / condition / task
    root.mkdir(parents=True, exist_ok=True)

    if arm in REWIRE_ARMS:
        run_rewire(alias, task, arm, condition, folder, state, root, stage)
        return

    if arm == 'otpool':
        prefix = public_source(alias, task)
        old = read_json(root / 'prefix.json')
        if old and old != prefix:
            raise RecoveryBlocked('Public prefix changed')
        save(root / 'prefix.json', prefix)
        stage('outcome_public_ledger')
        try:
            ledger = oe.make_ledger(condition, task, root)
        except graph_api.InvalidReview as exc:
            raise RecoveryBlocked('Public ledger schema unavailable: ' + str(exc)) from exc
        save(root / 'ledger.json', ledger)
        observations = [candidate(condition, task, i, root / f'trial-{i}', g, prefix, ledger, stage) for i, g in enumerate(BOOTSTRAP_GRAPHS, 1)]
        save(root / 'pool.json', {
            'prefix': prefix,
            'ledger': ledger,
            'observations': observations,
            'at': time.time(),
            'official_evaluation_used': False,
        })
        state.update(status='completed', finished_at=time.time(), stage='public_pool_complete', pool=str(root / 'pool.json'))
        save(folder / 'state.json', state)
        return

    pool_root = ROOT / 'local-outcome' / (alias + '-otpool') / task
    pool = read_json(pool_root / 'pool.json')
    if not pool:
        raise RecoveryBlocked('Shared public pool unavailable')
    prefix, ledger = pool['prefix'], pool['ledger']
    save(root / 'prefix.json', prefix)
    public, _ = oe.prepare(root / 'before', task, Path(prefix['developer']), Path(prefix['evidence']), ledger)
    policy = gp.Policy()
    ctx = ge.context(public)
    stage('outcome_policy_training')
    if (root / 'training.json').exists():
        training = read_json(root / 'training.json')
        policy.load(root / 'policy.npz')
    else:
        start = time.monotonic()
        training = op.fit(policy, ctx, pool['observations']) if arm == 'otrain' else {
            'steps': 0,
            'initial': policy.fingerprint(),
            'final': policy.fingerprint(),
            'note': 'Frozen policy control',
        }
        training.update(seconds=time.monotonic() - start, task=task, official_evaluation_used=False)
        policy.save(root / 'policy.npz')
        save(root / 'training.json', training)
    seed = int(graph_api.digest(['outcome-policy-v1', task, 'final-draw'])[:8], 16)
    graph = policy.sample(ctx, np.random.default_rng(seed))
    save(root / 'draw.json', {'graph': graph, 'policy_sha256': policy.fingerprint(), 'seed': seed})
    new = candidate(condition, task, 3, root / 'trial-3', graph, prefix, ledger, stage)
    selected = choose(prefix, pool['observations'] + [new])
    save(root / 'selected.json', selected)
    stage('grading', final_pass=3)
    unchanged = selected['artifact'] == prefix['artifact']
    source = read_json(ROOT / 'jobs' / prefix['source_job'] / 'state.json') if unchanged else None
    result = source if unchanged else engine.grade(condition, task, 3, Path(selected['developer']))
    state.update(
        status='completed',
        finished_at=time.time(),
        score=result['score'],
        categories=result['categories'],
        developer=selected['developer'],
        artifact={'sha256': selected['artifact']},
        reused_prefix_score=unchanged,
        judge=source['judge'] if unchanged else str(role_run(condition, task, 3, 'judge')),
        selected=selected,
        training=training,
        pool=str(pool_root / 'pool.json'),
    )
    save(folder / 'state.json', state)
