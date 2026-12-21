import json
import time
from config import *
import graph_evidence as ge
from graph_api import call, InvalidReview
from recovery import RecoveryBlocked


def make_ledger(condition, task, root):
    prompt = (GC / 'tasks' / task / 'instruction.md').read_text()

    def validate(v):
        items = v.get('items')
        if not isinstance(items, list) or not 6 <= len(items) <= 16:
            raise InvalidReview('Need 6 to 16 public requirements')
        ids = []
        for x in items:
            if not all(isinstance(x.get(k), str) and x[k].strip() for k in ['id', 'requirement', 'evidence_test']):
                raise InvalidReview('Invalid public requirement')
            ids.append(x['id'])
        if len(set(ids)) != len(ids):
            raise InvalidReview('Duplicate public IDs')

    return call(
        condition,
        task,
        0,
        'Read the public task below and turn it into 6 to 16 concrete player-visible outcomes. '
        'Cover its main game loop, content progression, requested presentation and clear player feedback. '
        'Include every major explicit feature by grouping related details. Do not add unrequested content, '
        'private grading rules, numerical quality targets or assumptions about hidden tests. '
        'Return JSON {"items":[{"id":"public-1","requirement":"...","evidence_test":"how actual play or rendered images could establish it"}]}.\n'
        + prompt,
        [],
        root / 'ledger-call',
        validator=validate,
    )


def prepare(folder, task, developer, evidence, ledger):
    qa = {
        'acceptance_checklist': [
            {'id': x['id'], 'item': x['requirement'] + ' Evidence: ' + x['evidence_test']}
            for x in ledger['items']
        ]
    }
    return ge.prepare(folder, GC / 'tasks' / task / 'instruction.md', developer, evidence, qa)


def contract(condition, task, trial, root, public, images, ledger, review, *, preserve_ids=None):
    ids = {x['id'] for x in ledger['items']}
    req_by_id = {x['id']: x['requirement'] for x in ledger['items']}

    def validate(v):
        if v.get('target_id') not in ids:
            raise InvalidReview('Unknown requirement')
        for k in ['observed_gap', 'change', 'verification']:
            if not isinstance(v.get(k), str) or not v[k].strip():
                raise InvalidReview('Missing repair contract field')
        if not isinstance(v.get('preserve'), list):
            raise InvalidReview('Missing preserve list')

    payload = {'ledger': ledger, 'public': public, 'review': review}
    if preserve_ids:
        payload['mandatory_preserve_ids'] = [pid for pid in preserve_ids if pid in ids]
    plan = call(
        condition,
        task,
        trial,
        'Propose ONE focused improvement to this existing game, using its public task, actual frames and replay evidence. '
        'Prefer a substantial missing or weak required player experience over cosmetic text edits. '
        'A visual change should improve the game during normal play, not just a staged demo. '
        'If a mechanic is merely unobserved, ask to reproduce it before changing it. '
        'Keep functioning systems, assets, controls, scenarios and traces. Do not request a rewrite. '
        'The contract may include closely related changes needed to fix one experience. '
        'Return JSON {"target_id":"public ID","observed_gap":"evidenced problem or uncertainty",'
        '"change":"focused implementation goal","verification":"real actions and visible result",'
        '"preserve":["working features that must remain"]}.\n'
        + json.dumps(payload, ensure_ascii=False),
        images,
        root / 'contract-call',
        validator=validate,
    )
    if preserve_ids:
        existing = set(plan.get('preserve', []))
        for pid in preserve_ids:
            label = f"{pid}: {req_by_id[pid]}" if pid in req_by_id else str(pid)
            if pid not in existing and label not in existing:
                plan['preserve'].append(label)
    return plan


def score_dual_orders(orders, ids):
    ordered_ids = sorted(ids)
    n_req = max(1, len(ordered_ids))
    order_deltas = []
    per_requirement = {cid: 0.0 for cid in ordered_ids}
    material = False
    for order_idx, ans in enumerate(orders):
        cand_label = 'B' if order_idx == 0 else 'A'
        ref_label = 'A' if order_idx == 0 else 'B'
        order_sum = 0.0
        for item in ans['items']:
            cid = item['id']
            d = 1.0 if item['winner'] == cand_label else (-1.0 if item['winner'] == ref_label else 0.0)
            order_sum += d
            if cid in per_requirement:
                per_requirement[cid] += d / max(1, len(orders))
            if item.get('material_loss_in') == cand_label:
                material = True
        order_deltas.append(order_sum / n_req)
    delta = sum(order_deltas) / max(1, len(order_deltas))
    both_prefer = all(ans['preferred'] == ('B' if i == 0 else 'A') for i, ans in enumerate(orders))
    accept = both_prefer and (not material) and (delta > 0) and (min(order_deltas) > 0)
    reward = max(-1., min(1., 4.0 * delta))
    if material:
        reward = min(reward, -0.5)
    return {
        'delta': delta,
        'gain': delta,
        'order_deltas': order_deltas,
        'per_requirement_delta': per_requirement,
        'material_regression': material,
        'accept': accept,
        'reward': reward,
    }


def comparison(condition, task, trial, root, before, after, regression_packet, ledger):
    cached = read_json(root / 'comparison.json')
    if cached:
        return cached
    old, old_images = ge.load(before)
    new, new_images = ge.load(after)
    reg, reg_images = ge.load(regression_packet)
    hard = (
        (not new['execution'].get('build_ok'))
        or (not reg['execution'].get('build_ok'))
        or ((reg['execution'].get('num_demos') or 0) < (old['execution'].get('num_demos') or 0))
    )
    if hard:
        result = {
            'available': True,
            'reward': -1.,
            'accept': False,
            'delta': -1.,
            'gain': -1.,
            'per_requirement_delta': {x['id']: -1.0 for x in ledger['items']},
            'hard_regression': True,
            'material_regression': True,
            'orders': [],
        }
    else:
        ids = {x['id'] for x in ledger['items']}
        orders = []

        def validate(v):
            if v.get('preferred') not in ['A', 'B', 'tie']:
                raise InvalidReview('Invalid preferred artifact')
            items = v.get('items', [])
            if not isinstance(items, list) or {x.get('id') for x in items if isinstance(x, dict)} != ids or len(items) != len(ids):
                raise InvalidReview('Must compare every public requirement exactly once')
            for x in items:
                if x.get('winner') not in ['A', 'B', 'tie', 'unknown'] or x.get('material_loss_in') not in ['A', 'B', 'none']:
                    raise InvalidReview('Invalid criterion comparison')
                if not all(isinstance(x.get(k), list) and all(isinstance(e, str) for e in x[k]) for k in ['evidence_A', 'evidence_B']):
                    raise InvalidReview('Missing evidence lists')

        try:
            for order in [0, 1]:
                pair = [(old, old_images), (new, new_images)] if order == 0 else [(new, new_images), (old, old_images)]
                label_new = 'B' if order == 0 else 'A'
                data = {
                    'requirements': ledger,
                    'A': pair[0][0],
                    'B': pair[1][0],
                    'shared_input_replays': {'A': old if order == 0 else reg, 'B': reg if order == 0 else old},
                }
                images = []
                for label, (_, pics) in zip(['A', 'B'], pair):
                    images.extend([(label + '/' + n, p) for n, p in pics])
                images.extend([(label_new + '/shared-input/' + n, p) for n, p in reg_images])
                answer = call(
                    condition,
                    task,
                    trial,
                    'Compare anonymous game versions A and B on EVERY supplied public requirement. '
                    'Judge observed normal gameplay and rendered results, not self-reports or the number of source lines. '
                    'Use the unchanged-input replay to check preservation of previous player actions. '
                    'Compare actual feature completeness, progression and player-visible quality specified by the task. '
                    'Small text changes do not establish a substantive improvement. An unseen feature is unknown, not absent. '
                    'Material_loss_in names a version visibly missing a working required behavior or clear presentation present in the other; use none for no material loss. '
                    'Prefer tie when an overall improvement is unproven or a benefit is offset by material regressions. '
                    'For each item cite exact IDs from that version. Return JSON {"preferred":"A|B|tie",'
                    '"items":[{"id":"public ID","winner":"A|B|tie|unknown","material_loss_in":"A|B|none",'
                    '"evidence_A":["exact ID"],"evidence_B":["exact ID"],"reason":"observable difference"}]}.\n'
                    + json.dumps(data, ensure_ascii=False),
                    images,
                    root / f'compare-{order}',
                    validator=validate,
                )
                available_A = ge.refs(pair[0][0])
                available_B = ge.refs(pair[1][0])
                for item in answer['items']:
                    item['evidence_A'] = [e for e in item['evidence_A'] if e in available_A]
                    item['evidence_B'] = [e for e in item['evidence_B'] if e in available_B]
                    if not item['evidence_A'] or not item['evidence_B']:
                        item['winner'] = 'unknown'
                orders.append(answer)
            scored = score_dual_orders(orders, ids)
            result = {
                'available': True,
                'hard_regression': False,
                'orders': orders,
                **scored,
            }
        except (RecoveryBlocked, InvalidReview) as exc:
            result = {'available': False, 'reward': None, 'accept': False, 'error': str(exc), 'orders': orders}
    result['at'] = time.time()
    save(root / 'comparison.json', result)
    return result
