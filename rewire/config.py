from pathlib import Path
import os
import sys

HOME = Path.home()
CODE = Path(__file__).resolve().parent
RUNTIME = CODE / 'runtime'
EVAL_DIR = Path(os.environ.get(
    'PLAYFORGE_EVAL_DIR',
    str(CODE.parent if (CODE.parent / 'vendor/HarnessOfHarness').exists() else HOME / 'Projects/game-generation-eval')
))
ROOT = Path(os.environ.get('PLAYFORGE_ROOT', os.environ.get('GAMECRAFT_EVOLUTION_ROOT', str(HOME / 'playforge-runs'))))
VENDOR = Path(os.environ.get('PLAYFORGE_VENDOR_DIR', str(EVAL_DIR / 'vendor/HarnessOfHarness')))
SOURCE = VENDOR / 'hoh-lite/src'
sys.path[:0] = [str(RUNTIME), str(SOURCE)]
from common import PYTHON, GC, PORT, MODELS, JUDGE, COMPARISON_ROOT, clean_env, save, sha
from recovery import read_json, file_lock, identity_alive, process_identity

LOOPS = 1
MODEL = 'deepseek-v4.1-flash-1017'
GODOT = Path(os.environ.get('PLAYFORGE_GODOT_BIN', str(EVAL_DIR / 'hoh_gamecraft_pilot/runtime-bin/godot')))


def manifest():
    return read_json(ROOT / 'manifest.json')


def scheduling_allowed(job):
    mode = read_json(ROOT / 'experiment-mode.json')
    allowed = mode.get('admit_splits')
    return allowed is None or job.get('split') in allowed


def training_tasks():
    m = manifest()
    amendment = read_json(ROOT / 'protocol-addenda/training-availability-20261114.json')
    if not amendment:
        return m['train']
    if amendment.get('manifest_sha256') != sha(ROOT / 'manifest.json'):
        raise RuntimeError('Training availability amendment belongs to another manifest')
    excluded = amendment.get('excluded_train_tasks', [])
    if not excluded or len(excluded) != len(set(excluded)):
        raise RuntimeError('Invalid training exclusions')
    if not set(excluded) <= set(m['train']) or set(excluded) & set(m['screen_train']):
        raise RuntimeError('Availability amendment cannot change screening or test tasks')
    effective = [t for t in m['train'] if t not in excluded]
    if amendment.get('effective_train_tasks') != effective:
        raise RuntimeError('Effective training list does not match the amendment')
    return effective


def role_run(condition, task, loop, role):
    return ROOT / 'samples' / condition / 'runs' / f"{condition.split('-')[0]}--{task}-l{loop}-{role}"


def loop_dir(condition, task, loop):
    return ROOT / 'chains' / condition / task / f'loop-{loop}'


def environment(condition, run=None):
    env = clean_env()
    model = MODELS[condition.split('-')[0]]
    py_bin = str(Path(PYTHON).parent)
    env.update(
        PLAYFORGE_ROOT=str(ROOT),
        GAMECRAFT_EVOLUTION_ROOT=str(ROOT),
        GAMECRAFT_NAMESPACE=condition,
        GAMECRAFT_GATEWAY_PORT=str(PORT),
        GAMECRAFT_CONDITION='claude-code',
        PATH=f'/usr/local/bin:{py_bin}:/usr/bin:/bin',
        GODOT_SILENCE_ROOT_WARNING='1',
        CLAUDE_CONFIG_DIR='/control/claude',
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
        IS_SANDBOX='1',
        ANTHROPIC_AUTH_TOKEN='local-ledger-only',
        ANTHROPIC_API_KEY='',
        ANTHROPIC_MODEL=model,
        ANTHROPIC_DEFAULT_SONNET_MODEL=model,
        ANTHROPIC_DEFAULT_OPUS_MODEL=model,
        ANTHROPIC_DEFAULT_HAIKU_MODEL=model,
        API_TIMEOUT_MS='1500000',
        LP_NUM_THREADS='1',
    )
    if run is not None:
        env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{PORT}/{condition}/{run.name}/apps/anthropic'
        env['EVAL_GATEWAY'] = f'http://127.0.0.1:{PORT}/{condition}/{run.name}'
    return env


def sandbox(run, *, role='developer', game=None, evidence=None, grader=False, task=None):
    for d in ['tmp', 'home', 'workspace', 'control', 'logs']:
        (run / d).mkdir(parents=True, exist_ok=True)
    cmd = ['bwrap', '--unshare-user', '--unshare-pid', '--die-with-parent', '--new-session']
    for p in ['/usr', '/bin', '/sbin', '/lib', '/lib64', '/etc', '/run']:
        if Path(p).exists():
            cmd += ['--ro-bind', p, p]
    conda_root = str(HOME / 'miniconda3')
    claude_bin = str((HOME / '.local/bin/claude').resolve())
    cmd += [
        '--proc', '/proc', '--dev', '/dev', '--bind', str(run / 'tmp'), '/tmp',
        '--tmpfs', '/usr/local/bin', '--bind', str(run / 'home'), str(HOME),
    ]
    if Path(conda_root).exists():
        cmd += ['--ro-bind', conda_root, conda_root]
    if Path(claude_bin).exists():
        cmd += ['--ro-bind', claude_bin, '/usr/local/bin/claude']
    if GODOT.exists():
        cmd += ['--ro-bind', str(GODOT), '/usr/local/bin/godot']
    cmd += [
        '--bind', str(run / 'workspace'), '/workspace',
        '--bind', str(run / 'control'), '/control',
        '--bind', str(run / 'logs'), '/logs',
        '--ro-bind', str(CODE / 'public_tools'), '/playtest-tools',
        '--chdir', '/workspace',
    ]
    if (GC / 'tools').exists():
        cmd += ['--ro-bind', str(GC / 'tools'), '/workspace/tools']
    for name in ['library', 'library-oga']:
        p = GC / 'assets' / name
        if p.exists():
            cmd += ['--ro-bind', str(p.resolve()), '/workspace/assets/' + name]
    if game is not None:
        cmd += ['--ro-bind', str(game), '/workspace/game']
    if evidence is not None:
        cmd += ['--ro-bind', str(evidence), '/workspace/public_evidence']
    if os.environ.get('VISRSI_INPUTS'):
        cmd += ['--ro-bind', os.environ['VISRSI_INPUTS'], '/workspace/inputs']
    if grader:
        cmd += ['--ro-bind', str(RUNTIME), '/runner', '--ro-bind', str(GC), '/benchmark']
        if (COMPARISON_ROOT / 'provider-limits.json').exists():
            cmd += ['--ro-bind', str(COMPARISON_ROOT / 'provider-limits.json'), '/provider-limits.json']
        cmd += ['--ro-bind', str(GC / 'tasks' / task / 'tests'), '/tests']
    return cmd
