import os
import shutil
from pathlib import Path
from config import read_json, sha

def bundle():
    p = os.environ.get('VISRSI_BUNDLE')
    if not p:
        return None, {}
    root = Path(p)
    frozen = read_json(root/'frozen.json')
    if not frozen:
        raise RuntimeError('Candidate is not frozen')
    actual={str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.name!='frozen.json'}
    if actual!=set(frozen['files']):
        raise RuntimeError('Candidate file set changed after freeze')
    for name, digest in frozen['files'].items():
        if sha(root/name) != digest:
            raise RuntimeError('Candidate changed after freeze: '+name)
    return root, read_json(root/'harness.json')

def extend_prompt(role, prompt):
    root, spec = bundle()
    name = 'planner' if role.startswith('planner') else role
    extension = spec.get('prompts', {}).get(name, '')
    if extension:
        prompt += '\n\nAdditional frozen harness instructions\n'+extension
    if root and (root/'tools').exists():
        prompt += '\nCandidate helper scripts are in /workspace/harness/tools. Read them before use.\n'
    return prompt

def install(run, settings):
    root, spec = bundle()
    if root:
        shutil.copytree(root, run/'workspace/harness', dirs_exist_ok=True)
    if spec.get('hooks'):
        settings['hooks'] = spec['hooks']
