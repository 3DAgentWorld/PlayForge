import json
import time
from pathlib import Path
import numpy as np
from config import *
from recovery import RecoveryBlocked
import graph_policy as gp
from graph_api import call, InvalidReview, digest
from graph_evidence import context, refs

FOCUS = {
    'visual': 'Inspect actual rendered images for legibility, composition, scene clarity and visual feedback. Link each supported claim or concrete defect to public check IDs and image evidence. A screenshot cannot prove an unobserved game mechanic.',
    'controls': 'Check real input traces, their rendered outcomes and available code for working controls, transitions, restart, pause, interaction and responsiveness. Distinguish replay-supported behavior from code-only inference.',
    'progress': 'Inspect whether progression, distinct states, challenge, resources and endings in the public task are actually evidenced by the captured traces. Identify missing evidence without claiming unobserved states are absent.',
    'runtime': 'Check the supplied real build/replay results, errors and trace definitions for functional regressions and reproducibility. Report exact evidence, not speculative bugs.',
    'crosscheck': 'Cross-check the incoming claims against the evidence available through your input edges and the features marked for preservation. Reject contradictions, unsupported certainty and duplicate issues. Explain how to reproduce actionable problems.',
    'merge': 'Combine the incoming evidence into a compact, prioritized report. Preserve uncertainty, deduplicate findings, honor node focus and preservation directives, and distinguish a missing observation from a missing implementation.',
}

SCHEMA = (
    'Return JSON {"checks":[{"id":"one supplied public check ID","status":"supported|issue|unknown",'
    '"evidence":["exact supplied evidence ID"],"reason":"concise justification"}],'
    '"findings":[{"check_id":"supplied ID","severity":"high|medium|low","description":"concrete observed problem",'
    '"evidence":["exact supplied ID"],"reproduce":"public steps"}],"recommendations":["actionable repair or additional probe"]}. '
    'Do not invent requirement IDs or evidence. Do not report an official game quality score.'
)


def validate(v):
    for k in ['checks', 'findings', 'recommendations']:
        if not isinstance(v.get(k), list):
            raise InvalidReview('Missing list ' + k)
    for c in v['checks']:
        if (
            not isinstance(c, dict)
            or not isinstance(c.get('id'), str)
            or c.get('status') not in ['supported', 'issue', 'unknown']
            or not isinstance(c.get('evidence'), list)
            or any(not isinstance(s, str) for s in c['evidence'])
        ):
            raise InvalidReview('Invalid check')
    for f in v['findings']:
        if (
            not isinstance(f, dict)
            or not isinstance(f.get('check_id'), str)
            or f.get('severity') not in ['high', 'medium', 'low']
            or not isinstance(f.get('evidence'), list)
            or any(not isinstance(s, str) for s in f['evidence'])
        ):
            raise InvalidReview('Invalid finding')


def grounded(v, public):
    ids = {c['id'] for c in public['checks']}
    available = refs(public)
    out = {'checks': [], 'findings': [], 'recommendations': v['recommendations']}
    for c in v['checks']:
        if c.get('id') in ids:
            c = dict(c)
            c['evidence'] = [p for p in c['evidence'] if p in available]
            if not c['evidence']:
                c['status'] = 'unknown'
            out['checks'].append(c)
    for f in v['findings']:
        if f.get('check_id') in ids:
            f = dict(f)
            f['evidence'] = [p for p in f['evidence'] if p in available]
            if f['evidence']:
                out['findings'].append(f)
    return out


def compute_report_utility(verification, public_checks, node_count):
    supported = {c['id'] for c in verification['checks'] if c['status'] in ['supported', 'issue'] and c['evidence']}
    actionable = {
        f['check_id']: f
        for f in verification['findings']
        if any(p.startswith(('frame:', 'trace:', 'runtime:')) for p in f['evidence'])
    }
    seen_frames = {p for f in actionable.values() for p in f['evidence'] if p.startswith('frame:')}
    coverage = len(supported) / max(1, len(public_checks))
    severity = sum({'high': 1., 'medium': .5, 'low': .2}[f['severity']] for f in actionable.values())
    utility = coverage + .5 * min(1., severity / 4) + .2 * min(1., len(seen_frames) / 3) - .08 * node_count
    return utility, coverage, len(actionable)


class Executor:
    def __init__(self, condition, task, round_no, root, public, images, *, evidence_mode='full'):
        if evidence_mode not in ('full', 'text'):
            raise ValueError('Unknown review evidence mode')
        self.condition = condition
        self.task = task
        self.round = round_no
        self.root = Path(root)
        self.evidence_mode = evidence_mode
        if evidence_mode == 'text':
            trimmed = json.loads(json.dumps(public))
            trimmed['frames'] = []
            self.public = trimmed
            self.images = []
        else:
            self.public = public
            self.images = images

    def execute(self, graph):
        checklist_ids = [c['id'] for c in self.public['checks']]
        normalized = gp.normalize_graph(graph, checklist_ids=checklist_ids)
        out = self.root / 'graphs' / gp.key(normalized)
        cached = read_json(out / 'result.json')
        if cached:
            return cached
        reports = []
        node_keys = []
        try:
            for i, node in enumerate(normalized):
                mask = gp.node_mask(node)
                op = node['op']
                parents = [reports[j] for j in range(i) if mask & (1 << (j + 1))]
                root_input = bool(mask & 1)
                data = {'public_checks': self.public['checks'], 'upstream_reports': parents}
                if 'focus_ids' in node or 'preserve_ids' in node:
                    focus_ids = node.get('focus_ids') or checklist_ids
                    preserve_ids = node.get('preserve_ids') or []
                    data['node_directives'] = {
                        'focus_ids': focus_ids,
                        'preserve_ids': preserve_ids,
                    }
                if root_input:
                    data['public_evidence'] = self.public
                else:
                    data['instruction'] = self.public['instruction']
                directive_line = ''
                if 'node_directives' in data:
                    directive_line = (
                        '\nFocus in depth on requirement IDs in node_directives.focus_ids and verify '
                        'that working features in node_directives.preserve_ids remain intact.'
                    )
                prompt = (
                    FOCUS[op]
                    + directive_line
                    + '\n'
                    + SCHEMA
                    + '\nOnly use inputs delivered by the actual DAG edges below.\n'
                    + json.dumps(data, ensure_ascii=False)
                )
                images = self.images if root_input else []
                k = digest({'op': op, 'prompt': prompt, 'images': [(n, sha(p)) for n, p in images]})
                value = call(self.condition, self.task, self.round, prompt, images, self.root / 'node-cache' / k, validator=validate)
                reports.append(grounded(value, self.public))
                node_keys.append(k)
            consumed = {j for n in normalized for j in range(len(normalized)) if gp.node_mask(n) & (1 << (j + 1))}
            sinks = [reports[j] for j in range(len(normalized)) if j not in consumed]
            verify_payload = {'public_evidence': self.public, 'reports': sinks}
            all_preserve = sorted({pid for n in normalized for pid in n.get('preserve_ids', [])})
            if all_preserve:
                verify_payload['preserve_ids'] = all_preserve
            prompt = (
                'Independently verify these sink reports against the actual public game evidence. '
                'Only confirm a defect if the evidence supports it. Do not reward a long issue list. '
                'Code can support an inference, but cannot alone prove a player-visible failure. '
                'Distinguish unobserved behavior from broken behavior.\n'
                + SCHEMA
                + '\n'
                + json.dumps(verify_payload, ensure_ascii=False)
            )
            verification = grounded(
                call(self.condition, self.task, self.round, prompt, self.images, out / 'verification', validator=validate),
                self.public,
            )
            utility, coverage, actionable_count = compute_report_utility(verification, self.public['checks'], len(normalized))
            result = {
                'graph': normalized,
                'utility': utility,
                'log_reward': 2 * utility,
                'available': True,
                'verification': verification,
                'coverage': coverage,
                'unique_actionable_checks': actionable_count,
                'node_cache_keys': node_keys,
                'at': time.time(),
            }
        except (RecoveryBlocked, InvalidReview) as exc:
            result = {
                'graph': normalized,
                'utility': None,
                'log_reward': -6.,
                'available': False,
                'error': str(exc),
                'node_cache_keys': node_keys,
                'at': time.time(),
            }
        save(out / 'result.json', result)
        return result


def optimize(condition, task, round_no, root, public, images, mode, initial_checkpoint=None, *, evidence_mode='full'):
    if evidence_mode not in ['full', 'text']:
        raise ValueError('Unknown review evidence mode')
    if evidence_mode == 'text':
        public = json.loads(json.dumps(public))
        public['frames'] = []
        images = []
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    existing = read_json(root / 'selection.json')
    if existing:
        return existing
    policy = gp.Policy()
    task_initial = policy.fingerprint()
    if initial_checkpoint and mode == 'trained':
        policy.load(initial_checkpoint)
    starting_forward = {k: v.copy() for k, v in policy.p.items() if k != 'z'}
    initial = policy.fingerprint()
    ctx = context(public)
    executor = Executor(condition, task, round_no, root, public, images)
    seed = int(digest([task, round_no, 'graph-protocol-v1'])[:8], 16)
    all_results = []
    examples = []
    curves = []
    if mode == 'fixed':
        graph = [{'op': 'visual', 'parents': 1}, {'op': 'controls', 'parents': 1}, {'op': 'progress', 'parents': 1}]
        all_results = [executor.execute(graph)]
    else:
        for wave in range(2):
            planned = root / f'wave-{wave}-graphs.json'
            if planned.exists():
                frozen = read_json(planned)
                if frozen['policy_sha256'] != policy.fingerprint():
                    raise RecoveryBlocked('Graph policy state changed during recovery')
                graphs = frozen['graphs']
            else:
                rng = np.random.default_rng(seed + wave)
                graphs = [policy.sample(ctx, rng, uniform=mode == 'random') for _ in range(8)]
                save(planned, {'graphs': graphs, 'policy_sha256': policy.fingerprint(), 'at': time.time()})
            for graph in graphs:
                result = executor.execute(graph)
                all_results.append(result)
                save(root / 'progress.json', {'mode': mode, 'wave': wave, 'draws_done': len(all_results), 'draws_planned': 16, 'at': time.time()})
                if result['available']:
                    examples.append((graph, result['log_reward']))
            if mode == 'trained' and examples:
                begin = time.monotonic()
                history = policy.fit(ctx, examples, steps=200)
                curves.append({'wave': wave, 'loss_first': history[0], 'loss_last': history[-1], 'seconds': time.monotonic() - begin, 'examples': len(examples)})
                policy.save(root / f'policy-wave-{wave}.npz')
                save(root / f'training-wave-{wave}.json', {'curve': history, 'summary': curves[-1]})
    good = [r for r in all_results if r['available']]
    selected = max(good, key=lambda r: (r['utility'], -len(r['graph']), gp.key(r['graph']))) if good else None
    selection = {
        'mode': mode,
        'initial_parameters': initial,
        'final_parameters': policy.fingerprint(),
        'task_initial_parameters': task_initial,
        'initial_checkpoint': str(initial_checkpoint) if initial_checkpoint else None,
        'forward_parameter_delta_l2': float(np.sqrt(sum(np.sum((policy.p[k] - v) ** 2) for k, v in starting_forward.items()))),
        'parameter_count': sum(v.size for v in policy.p.values()),
        'selected': selected,
        'draws': len(all_results),
        'unique_graphs': len({gp.key(r['graph']) for r in all_results}),
        'available_draws': len(good),
        'training': curves,
        'task_local': True,
        'at': time.time(),
        'official_judge_used': False,
    }
    if evidence_mode != 'full':
        selection['review_evidence_mode'] = evidence_mode
    save(root / 'selection.json', selection)
    return selection
