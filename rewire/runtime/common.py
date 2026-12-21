import hashlib
import json
import os
import tempfile
from pathlib import Path

HOME = Path.home()
CONDITION = os.environ.get('GAMECRAFT_CONDITION', 'harnesspro')
if CONDITION not in {'harnesspro', 'claude-code'}:
    raise ValueError('Unknown experiment condition')
TOP_ROOT = Path(os.environ.get('PLAYFORGE_ROOT', os.environ.get('GAMECRAFT_EVOLUTION_ROOT', str(HOME / 'playforge-runs'))))
NAMESPACE = os.environ.get('GAMECRAFT_NAMESPACE', 'cc')
DEFAULT_ROOT = str(TOP_ROOT / 'samples' / NAMESPACE)
ROOT = Path(os.environ.get('GAMECRAFT_EXPERIMENT_ROOT', DEFAULT_ROOT))
CODE = Path(__file__).resolve().parent
EVAL_DIR = Path(os.environ.get(
    'PLAYFORGE_EVAL_DIR',
    str(CODE.parent.parent if (CODE.parent.parent / 'vendor/HarnessOfHarness').exists() else HOME / 'Projects/game-generation-eval')
))
GC = Path(os.environ.get('GAMECRAFT_BENCH_DIR', str(HOME / 'Projects/GameCraft-Bench/gamecraft-bench')))
HP = EVAL_DIR / 'vendor/HarnessPro'
CANDIDATE = TOP_ROOT / 'candidates' / NAMESPACE
HARNESS = HP / 'harnesses/terminal-bench-2/heavy'
DEFAULT_PY = HOME / 'miniconda3/envs/gamecraft/bin/python'
PYTHON = os.environ.get('PLAYFORGE_PYTHON', str(DEFAULT_PY if DEFAULT_PY.exists() else 'python3'))
BASE = os.environ.get('PLAYFORGE_API_BASE', 'https://token-plan.ap-southeast-1.maas.aliyuncs.com')
PORT = int(os.environ.get('GAMECRAFT_GATEWAY_PORT', '23813'))
MODELS = {
    'qwen': 'qwen3.8-max',
    'ds1017': 'deepseek-v4.1-flash-1017',
    'astra': 'gpt-6.2-astra',
}
JUDGE = os.environ.get('PLAYFORGE_JUDGE_MODEL', 'deepseek-v4.1-flash-1017')
COMPARISON_ROOT = Path(os.environ.get('PLAYFORGE_LIMITS_ROOT', str(TOP_ROOT)))
PROTOCOL = 'playforge-rewire-v1'


def output_limit(model, route='solver'):
    path = COMPARISON_ROOT / 'provider-limits.json'
    if not path.exists():
        path = Path('/provider-limits.json')
    if not path.exists():
        return 32000
    return int(json.loads(path.read_text())['models'][model][route]['max_tokens'])


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if hasattr(os, 'O_DIRECTORY'):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def clean_env():
    env = {
        k: v for k, v in os.environ.items()
        if not any(s in k.upper() for s in ['PROXY', 'API_KEY', 'AUTH_TOKEN', 'OAUTH_TOKEN', 'ANTHROPIC', 'CLAUDE', 'ALIYUN'])
    }
    env.update({
        'NO_PROXY': '*',
        'no_proxy': '*',
        'PYTHONDONTWRITEBYTECODE': '1',
        'TOKENIZERS_PARALLELISM': 'false',
        'OMP_NUM_THREADS': '2',
        'OPENBLAS_NUM_THREADS': '2',
    })
    return env


def api_key():
    for key in ('PLAYFORGE_API_KEY', 'OPENAI_API_KEY', 'ALIYUN_API_KEY'):
        if os.environ.get(key):
            return os.environ[key]
    cred = Path(os.environ.get('PLAYFORGE_CREDENTIALS_PATH', str(HOME / '.config/game-generation-methods-pilot/credentials.json')))
    return json.loads(cred.read_text())['api_key']
