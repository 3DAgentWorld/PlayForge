import json
import time
from pathlib import Path
from config import read_json, save
import graph_policy as gp
from graph_api import call, InvalidReview
from recovery import RecoveryBlocked


def select_anchor(prefix, trials, *, force_starting_game=False):
    base = {
        'version_id': 'g0',
        'developer': prefix['developer'],
        'evidence': prefix['evidence'],
        'artifact': prefix['artifact'],
        'trial': 0,
        'reward': 0.0,
    }
    if force_starting_game:
        return base
    eligible = [
        t for t in trials
        if t.get('available') and t.get('accept') and (t.get('reward') is not None and t.get('reward') > 0)
    ]
    if not eligible:
        return base
    best = max(eligible, key=lambda t: (t['reward'], -int(t.get('trial', 0))))
    t_idx = int(best.get('trial', 1))
    return {
        'version_id': f'g{t_idx}',
        'developer': best['developer'],
        'evidence': best['evidence'],
        'artifact': best['artifact'],
        'trial': t_idx,
        'reward': float(best['reward']),
    }


def _trial_item_deltas(trial, checklist_ids):
    per_req = {cid: 0.0 for cid in checklist_ids}
    regressed = set()
    improved = set()
    orders = trial.get('orders') or []
    if not orders:
        return per_req, improved, regressed
    counts = {cid: 0 for cid in checklist_ids}
    for order_idx, ans in enumerate(orders):
        cand_label = 'B' if order_idx == 0 else 'A'
        ref_label = 'A' if order_idx == 0 else 'B'
        for item in ans.get('items', []):
            cid = item.get('id')
            if cid not in per_req:
                continue
            winner = item.get('winner')
            d = 1.0 if winner == cand_label else (-1.0 if winner == ref_label else 0.0)
            per_req[cid] += d
            counts[cid] += 1
            if item.get('material_loss_in') == cand_label:
                regressed.add(cid)
    for cid in checklist_ids:
        if counts[cid] > 0:
            per_req[cid] /= counts[cid]
        if per_req[cid] > 0 and cid not in regressed:
            improved.add(cid)
        elif per_req[cid] < 0:
            regressed.add(cid)
    return per_req, improved, regressed


def extract_history_directives(ledger, trials, anchor_info):
    checklist_ids = [x['id'] for x in ledger['items']]
    preserve_set = set()
    resolved_on_anchor = set()
    trial_summaries = []
    anchor_trial_no = int(anchor_info.get('trial', 0))

    for idx, t in enumerate(trials, 1):
        t_no = int(t.get('trial', idx))
        per_req, improved, regressed = _trial_item_deltas(t, checklist_ids)
        preserve_set.update(regressed)
        if t_no == anchor_trial_no and anchor_trial_no > 0:
            preserve_set.update(improved)
            resolved_on_anchor.update(improved)
        rationales = []
        for order_idx, ans in enumerate(t.get('orders') or []):
            cand_label = 'B' if order_idx == 0 else 'A'
            for item in ans.get('items', []):
                if item.get('winner') in ('A', 'B') or item.get('material_loss_in') == cand_label:
                    rationales.append({
                        'order': order_idx,
                        'id': item.get('id'),
                        'winner': item.get('winner'),
                        'material_loss_in': item.get('material_loss_in'),
                        'reason': item.get('reason', ''),
                    })
        review_obj = t.get('review') or {}
        trial_summaries.append({
            'trial': t_no,
            'version_id': f'g{t_no}',
            'graph': t.get('graph', []),
            'repair_plan': t.get('contract'),
            'available': bool(t.get('available')),
            'accepted': bool(t.get('accept')),
            'reward': t.get('reward'),
            'delta': t.get('delta', t.get('gain')),
            'hard_regression': bool(t.get('hard_regression')),
            'per_requirement_delta': per_req,
            'improved_ids': [cid for cid in checklist_ids if cid in improved],
            'regressed_ids': [cid for cid in checklist_ids if cid in regressed],
            'judge_rationales': rationales[:24],
            'report_utility': review_obj.get('utility'),
            'report_coverage': review_obj.get('coverage'),
            'actionable_findings': review_obj.get('unique_actionable_checks'),
        })

    focus_ids = [cid for cid in checklist_ids if cid not in resolved_on_anchor]
    if not focus_ids:
        focus_ids = list(checklist_ids)
    preserve_ids = [cid for cid in checklist_ids if cid in preserve_set]
    return {
        'checklist_ids': checklist_ids,
        'focus_ids': focus_ids,
        'preserve_ids': preserve_ids,
        'trials': trial_summaries,
    }


def _reviser_history_payload(history_summary, signal_mode):
    if signal_mode == 'report_utility':
        stripped = []
        for t in history_summary['trials']:
            stripped.append({
                'trial': t['trial'],
                'version_id': t['version_id'],
                'graph': t['graph'],
                'repair_plan': t['repair_plan'],
                'report_utility': t['report_utility'],
                'report_coverage': t['report_coverage'],
                'actionable_findings': t['actionable_findings'],
            })
        return stripped
    return history_summary['trials']


def validate_reviser_output(value, checklist_ids):
    if not isinstance(value, dict):
        raise InvalidReview('Reviser output must be a JSON object')
    diag = value.get('diagnosis')
    if not isinstance(diag, str) or not diag.strip():
        raise InvalidReview('Reviser output requires nonempty diagnosis')
    nodes = value.get('nodes')
    try:
        normalized = gp.normalize_graph(
            nodes,
            checklist_ids=checklist_ids,
            require_root_first=True,
            default_full_focus=True,
        )
    except ValueError as exc:
        raise InvalidReview(str(exc)) from exc
    return diag.strip(), normalized


def revise_graph(
    condition,
    task,
    round_no,
    root,
    ledger,
    anchor_info,
    anchor_public,
    anchor_images,
    trials,
    *,
    evidence_mode='full',
    signal_mode='replay',
    strip_targets=False,
):
    if evidence_mode not in ('full', 'text'):
        raise ValueError('Unknown evidence_mode')
    if signal_mode not in ('replay', 'report_utility'):
        raise ValueError('Unknown signal_mode')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    cached = read_json(root / 'revision.json')
    if cached:
        return cached

    history = extract_history_directives(ledger, trials, anchor_info)
    checklist_ids = history['checklist_ids']
    default_focus = history['focus_ids'] if signal_mode == 'replay' else list(checklist_ids)
    default_preserve = history['preserve_ids'] if signal_mode == 'replay' else []

    public_view = json.loads(json.dumps(anchor_public))
    send_images = list(anchor_images)
    if evidence_mode == 'text':
        public_view['frames'] = []
        send_images = []

    payload = {
        'task_summary': {
            'instruction': public_view['instruction'],
            'requirements': ledger['items'],
        },
        'selected_game': {
            'version_id': anchor_info['version_id'],
            'execution': public_view.get('execution', {}),
            'frames': public_view.get('frames', []),
            'trace_ids': [t['id'] for t in public_view.get('traces', [])],
            'issues_to_check': default_focus,
            'features_to_preserve': default_preserve,
        },
        'trial_history': _reviser_history_payload(history, signal_mode),
    }

    def _validator(v):
        validate_reviser_output(v, checklist_ids)

    prompt = (
        'Synthesize a revised attributed review DAG G\' = (V, E, Phi) using distinct operations from '
        '{"visual","controls","progress","runtime","crosscheck","merge"} to guide the next repair of the selected game version.\n'
        '1. If an earlier edit caused material loss on working requirements, route upstream perceptual or structural findings '
        'into the corresponding verification operation ("progress" or "runtime") before "crosscheck" or "merge", and include those IDs in preserve_ids.\n'
        '2. Put unresolved requirement IDs in focus_ids and verified or improved fragile requirement IDs in preserve_ids.\n'
        '3. Ensure every node k (1-indexed) uses a valid nonzero parent_mask in [1, 2^k - 1] with m_1 = 1 '
        '(bit 0 for the input root supplying the evidence packet, bit j for the report from upstream reviewer node j).\n'
        'Return JSON {"diagnosis":"what improved, remained unresolved, or regressed",'
        '"nodes":[{"op":"visual|controls|progress|runtime|crosscheck|merge","parent_mask":1,"focus_ids":["id"],"preserve_ids":["id"]}]}.\n'
        + json.dumps(payload, ensure_ascii=False)
    )

    used_fallback = False
    error_msg = None
    try:
        raw = call(
            condition,
            task,
            round_no,
            prompt,
            send_images,
            root / 'reviser-call',
            validator=_validator,
            max_repairs=2,
        )
        diagnosis, nodes = validate_reviser_output(raw, checklist_ids)
    except (InvalidReview, RecoveryBlocked) as exc:
        used_fallback = True
        error_msg = str(exc)
        diagnosis = 'Fallback 4-node cross-check review topology after schema validation retries.'
        nodes = gp.fallback_graph(checklist_ids, default_focus, default_preserve)

    if strip_targets:
        nodes = gp.strip_node_directives(nodes, checklist_ids)

    out = {
        'diagnosis': diagnosis,
        'graph': nodes,
        'anchor_version': anchor_info['version_id'],
        'issues_to_check': default_focus,
        'features_to_preserve': default_preserve,
        'used_fallback': used_fallback,
        'error': error_msg,
        'evidence_mode': evidence_mode,
        'signal_mode': signal_mode,
        'strip_targets': strip_targets,
        'at': time.time(),
    }
    save(root / 'revision.json', out)
    return out
