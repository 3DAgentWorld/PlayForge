import hashlib
import json
import os
from pathlib import Path
import numpy as np

OPS = ('visual', 'controls', 'progress', 'runtime', 'crosscheck', 'merge')
OP_ALIASES = {
    'visual': 'visual',
    'controls': 'controls',
    'progress': 'progress',
    'runtime': 'runtime',
    'crosscheck': 'crosscheck',
    'cross-check': 'crosscheck',
    'cross_check': 'crosscheck',
    'merge': 'merge',
}
MAX_NODES = 4
MAX_ATTRIBUTED_NODES = len(OPS)
MASKS = 15
ACTIONS = 1 + len(OPS) * MASKS
DIM = 80
HIDDEN = 64
INIT_SEED = 20261115

INITIAL_PROBE_GRAPHS = [
    [{'op': 'visual', 'parents': 1}, {'op': 'controls', 'parents': 1}, {'op': 'crosscheck', 'parents': 7}],
    [{'op': 'progress', 'parents': 1}, {'op': 'runtime', 'parents': 1}, {'op': 'crosscheck', 'parents': 7}],
]

FALLBACK_TOPOLOGY = [
    {'op': 'visual', 'parents': 1},
    {'op': 'controls', 'parents': 1},
    {'op': 'progress', 'parents': 1},
    {'op': 'crosscheck', 'parents': 15},
]


def canonical_op(raw_op):
    if not isinstance(raw_op, str):
        return None
    return OP_ALIASES.get(raw_op.strip().lower())


def node_mask(node):
    if not isinstance(node, dict):
        return 0
    raw = node.get('parents', node.get('parent_mask', 0))
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0


def canonical_node(node, checklist_ids=None, default_full_focus=False):
    op = canonical_op(node.get('op')) if isinstance(node, dict) else None
    mask = node_mask(node)
    out = {'op': op, 'parents': mask}
    if not isinstance(node, dict):
        return out
    has_directives = ('focus_ids' in node) or ('preserve_ids' in node) or default_full_focus
    if has_directives:
        allowed_set = set(checklist_ids) if checklist_ids is not None else None
        raw_focus = node.get('focus_ids')
        raw_preserve = node.get('preserve_ids')
        focus = [str(x) for x in raw_focus] if isinstance(raw_focus, list) else []
        preserve = [str(x) for x in raw_preserve] if isinstance(raw_preserve, list) else []
        if allowed_set is not None:
            focus = [x for x in focus if x in allowed_set]
            preserve = [x for x in preserve if x in allowed_set]
        if not focus and default_full_focus and checklist_ids:
            focus = list(checklist_ids)
        out['focus_ids'] = list(dict.fromkeys(focus))
        out['preserve_ids'] = list(dict.fromkeys(preserve))
    return out


def normalize_graph(graph, checklist_ids=None, *, require_root_first=False, default_full_focus=False):
    if not isinstance(graph, list) or not (1 <= len(graph) <= MAX_ATTRIBUTED_NODES):
        raise ValueError('Graph must be a nonempty list of at most 6 reviewer nodes')
    allowed_set = set(checklist_ids) if checklist_ids is not None else None
    seen = set()
    normalized = []
    for idx, raw in enumerate(graph):
        if not isinstance(raw, dict):
            raise ValueError('Each graph node must be a dict')
        op = canonical_op(raw.get('op'))
        if op not in OPS or op in seen:
            raise ValueError(f'Invalid or duplicate review operation at node {idx + 1}')
        mask = node_mask(raw)
        if not (1 <= mask < (1 << (idx + 1))):
            raise ValueError(f'Invalid parent bitmask {mask} at node {idx + 1}')
        if idx == 0 and require_root_first and mask != 1:
            raise ValueError('First reviewer node must have parent_mask == 1')
        seen.add(op)
        if allowed_set is not None:
            for field in ('focus_ids', 'preserve_ids'):
                if field in raw:
                    vals = raw[field]
                    if not isinstance(vals, list) or any(not isinstance(v, str) or v not in allowed_set for v in vals):
                        raise ValueError(f'Invalid {field} at node {idx + 1}')
        normalized.append(canonical_node(raw, checklist_ids=checklist_ids, default_full_focus=default_full_focus))
    return normalized


def fallback_graph(checklist_ids=None, focus_ids=None, preserve_ids=None):
    f_ids = list(focus_ids) if focus_ids else (list(checklist_ids) if checklist_ids else [])
    p_ids = list(preserve_ids) if preserve_ids else []
    nodes = []
    for base in FALLBACK_TOPOLOGY:
        entry = {'op': base['op'], 'parents': base['parents']}
        if f_ids or p_ids or checklist_ids is not None:
            entry['focus_ids'] = list(f_ids)
            entry['preserve_ids'] = list(p_ids)
        nodes.append(entry)
    return nodes


def with_initial_directives(graph, checklist_ids):
    return [
        {
            'op': canonical_op(n['op']),
            'parents': node_mask(n),
            'focus_ids': list(checklist_ids),
            'preserve_ids': [],
        }
        for n in graph
    ]


def strip_node_directives(graph, checklist_ids):
    return [
        {
            'op': canonical_op(n['op']),
            'parents': node_mask(n),
            'focus_ids': list(checklist_ids),
            'preserve_ids': [],
        }
        for n in graph
    ]


def key(graph):
    cleaned = [canonical_node(n) for n in graph]
    return hashlib.sha256(json.dumps(cleaned, sort_keys=True).encode()).hexdigest()[:20]


def valid(graph, *, max_nodes=MAX_NODES):
    if not isinstance(graph, list) or len(graph) > max_nodes:
        return False
    seen = set()
    for i, n in enumerate(graph):
        if not isinstance(n, dict):
            return False
        op = canonical_op(n.get('op'))
        mask = node_mask(n)
        if op not in OPS or op in seen:
            return False
        if not 1 <= mask < (1 << (i + 1)):
            return False
        seen.add(op)
    return True


def valid_attributed(graph, checklist_ids=None):
    try:
        normalize_graph(graph, checklist_ids=checklist_ids)
        return True
    except ValueError:
        return False


def encode(context, graph):
    x = np.zeros(DIM, dtype=np.float64)
    x[:24] = context
    for i, n in enumerate(graph[:MAX_NODES]):
        op = canonical_op(n['op'])
        mask = node_mask(n)
        x[24 + i * 6 + OPS.index(op)] = 1
        for j in range(4):
            x[48 + i * 4 + j] = bool(mask & (1 << j))
    x[64 + min(MAX_NODES, len(graph))] = 1
    return x


def allowed(graph):
    mask = np.zeros(ACTIONS, dtype=bool)
    if graph:
        mask[0] = True
    if len(graph) < MAX_NODES:
        seen = {canonical_op(n['op']) for n in graph}
        for i, op in enumerate(OPS):
            if op not in seen:
                for p in range(1, 1 << (len(graph) + 1)):
                    mask[1 + i * MASKS + p - 1] = True
    return mask


def decode(action):
    k = action - 1
    return {'op': OPS[k // MASKS], 'parents': k % MASKS + 1}


class Policy:
    def __init__(self):
        r = np.random.default_rng(INIT_SEED)
        self.p = {
            'w1': r.normal(0, .04, (DIM, HIDDEN)),
            'b1': np.zeros(HIDDEN),
            'w2': np.zeros((HIDDEN, ACTIONS)),
            'b2': np.zeros(ACTIONS),
            'z': np.array(0.),
        }
        self.p['b2'][0] = 1.5
        self.m = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.step = 0

    def distribution(self, context, graph, uniform=False):
        x = encode(context, graph)
        h = np.tanh(x @ self.p['w1'] + self.p['b1'])
        logits = h @ self.p['w2'] + self.p['b2']
        mask = allowed(graph)
        if uniform:
            logits = np.zeros_like(logits)
        logits = np.where(mask, logits, -np.inf)
        p = np.exp(logits - np.max(logits))
        p /= p.sum()
        return x, h, p

    def sample(self, context, rng, uniform=False):
        g = []
        for _ in range(MAX_NODES + 1):
            _, _, p = self.distribution(context, g, uniform)
            a = int(rng.choice(ACTIONS, p=p))
            if a == 0:
                break
            g.append(decode(a))
        assert valid(g) and g
        return g

    def loss_grad(self, context, examples):
        gradients = {k: np.zeros_like(v) for k, v in self.p.items()}
        loss = 0
        for graph, log_reward in examples:
            states = []
            prefix = []
            logp = 0.
            for n in graph[:MAX_NODES] + [None]:
                x, h, p = self.distribution(context, prefix)
                a = 0 if n is None else 1 + OPS.index(canonical_op(n['op'])) * MASKS + node_mask(n) - 1
                logp += np.log(max(p[a], 1e-300))
                states.append((x, h, p, a))
                if n is not None:
                    prefix = prefix + [n]
            e = float(self.p['z'] + logp - log_reward)
            loss += e * e
            gradients['z'] += 2 * e
            for x, h, p, a in states:
                dl = -p.copy()
                dl[a] += 1
                dl *= 2 * e
                gradients['w2'] += np.outer(h, dl)
                gradients['b2'] += dl
                dh = (self.p['w2'] @ dl) * (1 - h * h)
                gradients['w1'] += np.outer(x, dh)
                gradients['b1'] += dh
        n = max(1, len(examples))
        return loss / n, {k: g / n for k, g in gradients.items()}

    def fit(self, context, examples, steps=200):
        history = []
        for _ in range(steps):
            loss, gs = self.loss_grad(context, examples)
            history.append(float(loss))
            self.step += 1
            norm = np.sqrt(sum(np.sum(g * g) for g in gs.values()))
            scale = min(1., 5. / max(norm, 1e-12))
            for k, g in gs.items():
                g = g * scale
                self.m[k] = .9 * self.m[k] + .1 * g
                self.v[k] = .999 * self.v[k] + .001 * g * g
                mh = self.m[k] / (1 - .9 ** self.step)
                vh = self.v[k] / (1 - .999 ** self.step)
                self.p[k] -= (.01 if k == 'z' else .001) * mh / (np.sqrt(vh) + 1e-8)
        return history

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + '.tmp')
        with tmp.open('wb') as f:
            np.savez(
                f,
                **{'p_' + k: v for k, v in self.p.items()},
                **{'m_' + k: v for k, v in self.m.items()},
                **{'v_' + k: v for k, v in self.v.items()},
                step=self.step,
            )
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)

    def load(self, path):
        with np.load(path, allow_pickle=False) as data:
            for prefix, values in [('p', self.p), ('m', self.m), ('v', self.v)]:
                for k in values:
                    values[k] = data[prefix + '_' + k].copy()
            self.step = int(data['step'])

    def fingerprint(self):
        return hashlib.sha256(b''.join(self.p[k].tobytes() for k in sorted(self.p))).hexdigest()
