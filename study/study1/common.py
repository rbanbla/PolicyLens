"""Shared paths, settings and the OpenAI call for Study 1 (PERSPECTRA, persona vs no persona).

Generation runs on OPENAI_API_KEY from the local .env against api.openai.com directly; the VibeHub key (MINIAPP_*)
and OPENAI_BASE_URL are never used. Judging needs no API: judge.py exports blind packets for a Claude session.
"""
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data' / 'study1'  # Kept out of git: the dataset carries no stated license.
RUNS, JUDGED = DATA / 'runs', DATA / 'judged'
CONDITIONS = ('A', 'A_prime', 'B')
TOPICS, REPS, ROUNDS, DEBATERS = 30, 3, 4, 3
SEED = 0
OPENAI_URL = 'https://api.openai.com/v1'


def setting(name, default=''):
    return dotenv_values(ROOT / '.env').get(name) or default


def openai_key():
    # The local .env key only; the MINIAPP_* key VibeHub injects is never read here.
    key = setting('OPENAI_API_KEY').strip()
    if not key:
        raise SystemExit('Set OPENAI_API_KEY in .env first.')
    return key


def generator_model():
    return setting('STUDY_MODEL', setting('POLICYLENS_SUMMARY_MODEL', 'gpt-4.1')).strip()


def post(path, body, tries=6):
    # 429 and 5xx come back now and then under parallel runs; the same request works after a pause.
    data = json.dumps(body).encode()
    for attempt in range(tries):
        request = Request(f'{OPENAI_URL}{path}', data=data, method='POST',
                          headers={'Authorization': f'Bearer {openai_key()}', 'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=300) as response:
                return json.load(response)
        except HTTPError as exc:
            body = exc.read()[:500]
            # An empty credit balance also answers 429, but waiting never fixes it.
            if exc.code != 429 and exc.code < 500 or b'insufficient_quota' in body or attempt == tries - 1:
                raise RuntimeError(f'OpenAI {exc.code}: {body!r}') from exc
        except (URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(min(60, 2 ** attempt * 3))


def obj(fields):
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def generate(instructions, data, schema, model):
    """One structured call. Returns (output dict, usage dict)."""
    result = post('/responses', {
        'model': model, 'store': False, 'instructions': instructions, 'input': json.dumps(data, ensure_ascii=False),
        'max_output_tokens': 6000, 'text': {'format': {'type': 'json_schema', 'name': 'out', 'strict': True, 'schema': schema}}})
    text = next(part['text'] for item in result['output'] if item['type'] == 'message' for part in item['content'] if part['type'] == 'output_text')
    usage = result.get('usage', {})
    return json.loads(text), {'input': usage.get('input_tokens', 0), 'output': usage.get('output_tokens', 0)}


def embed(texts, model='text-embedding-3-small'):
    result = post('/embeddings', {'model': model, 'input': texts})
    return [item['embedding'] for item in sorted(result['data'], key=lambda item: item['index'])]


def run_path(topic, condition, rep):
    return RUNS / f't{topic:03d}-{condition}-r{rep}.json'


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(path)  # A crash never leaves a half-written run that looks finished.
