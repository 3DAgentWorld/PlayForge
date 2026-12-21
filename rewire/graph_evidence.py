import hashlib
import json
import shutil
from pathlib import Path
import numpy as np
from config import read_json, save, sha

SOURCE_PATTERNS = ('*.gd', '*.js', '*.ts', '*.glsl', '*.vert', '*.frag', '*.html')


def _collect_source_files(game):
    found = []
    seen = set()
    for pat in SOURCE_PATTERNS:
        for p in sorted(game.rglob(pat)):
            if any(part in {'node_modules', 'dist', '.git', '.godot'} for part in p.parts):
                continue
            if p not in seen:
                seen.add(p)
                found.append(p)
    return found[:12]


def prepare(folder, task_instruction, developer, evidence, qa):
    folder = Path(folder)
    if (folder / 'packet.json').exists():
        return load(folder)
    folder.mkdir(parents=True, exist_ok=True)
    game = Path(developer) / 'workspace/game'
    evidence = Path(evidence)
    instruction = Path(task_instruction).read_text()
    checks = []
    checklist = qa.get('acceptance_checklist', []) if isinstance(qa, dict) else []
    if not isinstance(checklist, list):
        checklist = []
    for i, item in enumerate(checklist[:24]):
        if isinstance(item, dict):
            checks.append({'id': str(item.get('id', f'public-{i}')), 'item': str(item.get('item', ''))})
        elif isinstance(item, str) and item.strip():
            checks.append({'id': f'public-{i}', 'item': item})
    if not checks:
        checks = [{'id': 'public-task', 'item': instruction[:12000]}]
    unique = {}
    for c in checks:
        unique.setdefault(c['id'], c)
    checks = list(unique.values())
    dirs = sorted({p.parent for p in evidence.rglob('frame-*.png')})
    chosen = sorted(set([0, len(dirs) // 2, len(dirs) - 1])) if dirs else []
    images = []
    for j in chosen:
        frames = sorted(dirs[j].glob('frame-*.png'))
        for k in sorted(set([0, len(frames) // 2, len(frames) - 1])):
            source = frames[k]
            name = 'frame:' + source.parent.name + '/' + source.name
            target = folder / 'frames' / source.parent.name / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            images.append({'id': name, 'file': str(target.relative_to(folder)), 'sha256': sha(target)})
    traces = []
    trace_dir = game / 'demo_outputs'
    if trace_dir.exists():
        for p in sorted(trace_dir.glob('*.json'))[:10]:
            try:
                obj = json.loads(p.read_text())
            except ValueError:
                continue
            traces.append({'id': 'trace:' + p.name, 'trace': obj})
    snippets = []
    remaining = 22000
    for p in _collect_source_files(game):
        if remaining <= 0:
            break
        text = p.read_text(errors='replace')[:min(4000, remaining)]
        remaining -= len(text)
        snippets.append({'id': 'source:' + str(p.relative_to(game)), 'text': text})
    execution = read_json(evidence / 'public_execution.json')
    public = {
        'instruction': instruction,
        'checks': checks,
        'frames': [i['id'] for i in images],
        'traces': traces,
        'source_excerpts': snippets,
        'execution': {k: execution.get(k) for k in ['build_ok', 'num_demos', 'errors']},
    }
    save(folder / 'packet.json', {'public': public, 'images': images, 'source': 'public task, developer artifacts and public replay only'})
    return load(folder)


def load(folder):
    folder = Path(folder)
    v = read_json(folder / 'packet.json')
    images = [(i['id'], folder / i['file']) for i in v['images']]
    for item, (_, p) in zip(v['images'], images):
        if sha(p) != item['sha256']:
            raise RuntimeError('Frozen public frame changed')
    return v['public'], images


def context(public):
    v = np.zeros(24)
    for word in public['instruction'].lower().split():
        h = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], 'little')
        v[h % 16] += 1 if h & 16 else -1
    norm = np.linalg.norm(v[:16])
    v[:16] /= max(1., norm)
    execution = public['execution']
    v[16:] = [
        min(1, len(public['checks']) / 24),
        min(1, len(public['frames']) / 9),
        min(1, len(public['traces']) / 10),
        float(bool(execution.get('build_ok'))),
        min(1, len(execution.get('errors') or []) / 5),
        1.,
        0.,
        0.,
    ]
    return v


def refs(public):
    return set(public['frames']) | {t['id'] for t in public['traces']} | {s['id'] for s in public['source_excerpts']} | {'runtime:public-execution'}
