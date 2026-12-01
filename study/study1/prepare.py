"""Download PERSPECTRA, pick the Study 1 topics, and sample Nemotron-Personas-USA. Run once.

PERSPECTRA (Nie et al., ICLR 2026): github.com/caisa-lab/ICLR-2026-Pespectra, Perspectra.json, 100 topics with
Kialo pro/con opinions. The repository states no dataset license, so the data stays local and out of git.
Nemotron-Personas-USA: NVIDIA, CC BY 4.0, 1M synthetic US residents.

Topic screen, fixed before any debate ran: a topic is eligible only when the claim is about whether a government or
public institution should adopt, keep or abolish a rule, programme or law (a ban, legalisation, mandate, regulation,
public service, school curriculum, legal right, or a state's status or past policy decision). Personal choices and
tastes, fiction and entertainment, religion and metaphysics, verdicts on people, and broad value claims are excluded.
"""
import json
import random
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from common import DATA, SEED, TOPICS, save_json

PERSPECTRA_URL = 'https://raw.githubusercontent.com/caisa-lab/ICLR-2026-Pespectra/refs/heads/main/Perspectra.json'
ROWS_URL = 'https://datasets-server.huggingface.co/rows'
PERSONA_DATASET, PERSONA_TOTAL, PERSONA_COUNT, PAGE = 'nvidia/Nemotron-Personas-USA', 1_000_000, 3000, 100
# PERSPECTRA indices that pass the topic screen (42 of 100), read off the full topic list.
ELIGIBLE = (0, 1, 9, 18, 19, 20, 25, 26, 28, 29, 31, 32, 33, 34, 35, 44, 45, 46, 48, 49, 52, 54, 55, 56, 60, 64, 65, 66,
            71, 75, 83, 84, 85, 88, 89, 90, 92, 93, 94, 95, 96, 97)
PERSONA_FIELDS = ('uuid', 'persona', 'professional_persona', 'cultural_background', 'sex', 'age', 'marital_status',
                  'education_level', 'bachelors_field', 'occupation', 'state')


def fetch(url):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers={'User-Agent': 'study-loader'}), timeout=120) as response:
                return json.load(response)
        except URLError:
            time.sleep(5 * 2 ** attempt)
    raise SystemExit(f'Could not fetch {url}')


def topics():
    data = fetch(PERSPECTRA_URL)
    save_json(DATA / 'perspectra.json', data)
    save_json(DATA / 'topic_screen.json', [{'topic_id': i, 'topic': t['topic'], 'eligible': i in ELIGIBLE} for i, t in enumerate(data)])
    chosen = sorted(random.Random(SEED).sample(ELIGIBLE, TOPICS))
    picked = [{'topic_id': index, 'topic': data[index]['topic'],
               'gold': [{'gold_id': f'{side}{n}', 'side': side, 'opinion': item['opinion']}
                        for side, key in (('P', 'pros'), ('C', 'cons')) for n, item in enumerate(data[index][key], 1)]}
              for index in chosen]
    save_json(DATA / 'topics.json', picked)
    print(f'{len(data)} topics in PERSPECTRA, {len(ELIGIBLE)} eligible; picked {len(picked)} with {sum(len(t["gold"]) for t in picked)} gold opinions')


def personas():
    people = {}
    for offset in random.Random(SEED).sample(range(0, PERSONA_TOTAL, PAGE), PERSONA_COUNT // PAGE):
        query = urlencode({'dataset': PERSONA_DATASET, 'config': 'default', 'split': 'train', 'offset': offset, 'length': PAGE})
        for row in fetch(f'{ROWS_URL}?{query}')['rows']:
            people[row['row']['uuid']] = {field: row['row'][field] for field in PERSONA_FIELDS}
        time.sleep(1)
    (DATA / 'personas_usa.jsonl').write_text('\n'.join(json.dumps(p, ensure_ascii=False) for p in people.values()), encoding='utf-8')
    print(f'{len(people)} personas sampled')


if __name__ == '__main__':
    DATA.mkdir(parents=True, exist_ok=True)
    topics()
    if not (DATA / 'personas_usa.jsonl').exists():
        personas()
