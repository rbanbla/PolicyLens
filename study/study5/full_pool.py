"""Study 5 on b8 and b9 with the full Nemotron-Personas-USA pool (1M people) instead of the 3,000-person sample.

Only the pool changes. role_only and invented runs are copied unchanged, and each role keeps the real hint (age range,
occupations, situation) and the invented slots from the 3,000-person setup. real, hybrid and hybrid_v1 are redrawn from
every adult in the full set with the same rules and embedding model, then written and judged blind again as five sets.
The full set stays local in data/personas_full/; results go to data/study5_full/.

Usage: .venv/Scripts/python.exe study/study5/full_pool.py embed | prepare | write | export | import | analyze [--batch b8|b9]
"""
import argparse
import shutil
import sys
import time
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import numpy as np
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study5 as s5
from study5 import s2, s3, s4, embed, generator_model, load_json, save_json

ROOT = s5.ROOT
FULL = ROOT / 'data' / 'personas_full'
BASE = s5.DATA
s5.DATA = ROOT / 'data' / 'study5_full'  # study5's write, export, import and analyze then work on this folder.
FIELDS = ('uuid', 'persona', 'professional_persona', 'cultural_background', 'sex', 'age', 'marital_status', 'education_level', 'occupation')
TEXTS = {'narrative': s2.NARRATIVE, 'background': s5.BACKGROUND}  # The two vector sets Study 5 uses (real; hybrid).
CHUNK = 10_000


def persons():
    # Adults only: every Study 5 draw requires age 18 or over, so children are never candidates.
    files = sorted((FULL / 'raw').glob('*.parquet'))
    return [row for f in files for row in pq.read_table(f, columns=list(FIELDS)).to_pylist() if row['age'] >= 18]


PACE = {'lock': Lock(), 'next': 0.0}
TOKENS_PER_SECOND = 20_000  # In chars/4 units, about 0.74 real tokens each: ~890k real tokens a minute, under the 1M limit.


def paced_embed(texts):
    tokens = sum(len(t) for t in texts) / 4
    with PACE['lock']:
        wait = PACE['next'] - time.monotonic()
        PACE['next'] = max(PACE['next'], time.monotonic()) + tokens / TOKENS_PER_SECOND
    time.sleep(max(0, wait))
    while True:
        try:
            return embed(texts)
        except RuntimeError as exc:  # A 429 that outlasted common.post's retries; waiting is enough.
            if '429' not in str(exc) or 'insufficient_quota' in str(exc):
                raise
            time.sleep(30)


def embed_all(args):
    # Saved in 10,000-row chunks so an interrupted run resumes; float16 keeps each set near 3 GB.
    people = persons()
    print(len(people), 'people', flush=True)
    for kind, fields in TEXTS.items():
        folder = FULL / kind
        folder.mkdir(parents=True, exist_ok=True)
        todo = [c for c in range(0, len(people), CHUNK) if not (folder / f'{c // CHUNK:04d}.npy').exists()]

        def chunk(start):
            texts = [' '.join(p[f] for f in fields) for p in people[start:start + CHUNK]]
            vectors = [v for i in range(0, len(texts), 200) for v in paced_embed(texts[i:i + 200])]
            np.save(folder / f'{start // CHUNK:04d}.npy', s2.unit(np.array(vectors, dtype=np.float32)).astype(np.float16))
            return start

        with ThreadPoolExecutor(4) as pool:
            for done, start in enumerate(pool.map(chunk, todo), 1):
                print(f'{kind} {done}/{len(todo)} (row {start})', flush=True)


def vectors(kind):
    return np.concatenate([np.load(f) for f in sorted((FULL / kind).glob('*.npy'))]).astype(np.float32)  # float16 matmul has no BLAS.


def real_from_hint(hint, people, narrative, codes):
    # study4.real_people without its hint call: the 3,000-person hint is reused so the pool is the only change.
    jobs = [j for j in hint['occupations'] if j in codes]
    aged = np.array([max(18, hint['age_min']) <= p['age'] <= hint['age_max'] for p in people])
    pool = aged & (np.array([p['occupation'] in jobs for p in people]) if jobs else True)
    loosened = bool(pool.sum() < s4.PER_ROLE)
    pool = aged if loosened else pool
    sims = np.where(pool, narrative @ np.asarray(s2.unit(np.array(embed([hint['situation']])[0])), dtype=np.float32), -1.0)
    top = list(np.argsort(-sims)[:min(s2.POOL, int(pool.sum()))])
    chosen = [top.pop(0)]
    while len(chosen) < s4.PER_ROLE:
        best = max(top, key=lambda i: s2.MMR_WEIGHT * sims[i] - (1 - s2.MMR_WEIGHT) * max(float(narrative[i] @ narrative[j]) for j in chosen))
        chosen.append(best)
        top.remove(best)
    return loosened, int(pool.sum()), [{'uuid': people[i]['uuid'], 'facts': s2.facts(people[i]), 'profile': s3.profile(people[i]),
                                         'similarity': float(sims[i])} for i in chosen]


def prepare(args):
    people, model = persons(), generator_model()
    narrative, background = vectors('narrative'), vectors('background')
    assert len(narrative) == len(background) == len(people), 'run embed first'
    codes = {p['occupation'] for p in people if p['age'] >= 18}
    base, path = load_json(BASE / 'setup.json'), s5.DATA / 'setup.json'
    setup = load_json(path) if path.exists() else {}

    def build(tid):
        topic = deepcopy(base[str(tid)])
        for group in topic['groups']:
            group['occupation_loosened'], group['filtered_pool'], group['real'] = real_from_hint(group['hint'], people, narrative, codes)
            for p in group['real']:
                p['value'] = s3.value(topic['claim'], {'facts': p['facts'], 'profile': p['profile']}, model)
            group['hybrid'] = s5.hybrid_people(group, people, background, topic['claim'], model)
            group['hybrid_v1'] = s5.hybrid_v1_people(group, people, background, topic['claim'], model)
            print(tid, group['role']['name'], [p['facts']['occupation'] for p in group['real']], flush=True)
        topic['pool'] = f'full ({len(people)} people)'
        for c in ('role_only', 'invented'):  # Unchanged by the pool, so the 3,000-person runs are reused.
            name = f't{int(tid):03d}-{c}.json'
            (s5.DATA / 'runs').mkdir(parents=True, exist_ok=True)
            shutil.copy(BASE / 'runs' / name, s5.DATA / 'runs' / name)
        return tid, topic

    todo = [tid for tid in s5.BATCHES[args.batch] if str(tid) not in setup]
    with ThreadPoolExecutor(3) as executor:  # Few at a time: each draw scans a million rows.
        for tid, topic in executor.map(build, todo):
            setup[str(tid)] = topic
            save_json(path, setup)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=('embed', 'prepare', 'write', 'export', 'import', 'analyze'))
    parser.add_argument('--batch', choices=('b8', 'b9'), default='b8')
    args = parser.parse_args()
    {'embed': embed_all, 'prepare': prepare, 'write': s5.write, 'export': s5.export, 'import': s5.import_answers,
     'analyze': s5.analyze}[args.step](args)


if __name__ == '__main__':
    main()
