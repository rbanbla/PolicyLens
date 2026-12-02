"""Study 5 reanalysis: does ONE person per role still differ from the role card alone?

No new generation or judging. The judged batches b1-b9 (54 topics) say which of a role's five arguments make each gold
opinion and concern, so the value for k arguments per role is computed exactly: the mean over every way to draw k of five
per role. A gold opinion missed by all three roles' draws is uncovered; a concern counts once when any drawn argument makes it.
  k = 1  the service's situation (one agent per role). "first" uses argument 1 only, since the service invents one person,
         not five that must differ; the main row averages over which of the five is drawn.
Measures per topic: recall (gold coverage), concerns (distinct, all roles), outside (concerns outside the gold set), new
(concerns none of role_only's five arguments make; for role_only itself it is 0 by definition, so it is shown, not tested),
drift (share of arguments that contradict the role). Wilcoxon signed-rank over topics, two-sided, rank-biserial r.
The judge saw five-argument sets, and role_only's near-identical arguments are recognizable, so blinding is incomplete.

Usage: .venv/Scripts/python.exe study/study5/one_person.py
"""
import csv
import json
from collections import defaultdict
from math import comb
from pathlib import Path
from statistics import mean

from scipy.stats import rankdata, wilcoxon

DATA = Path(__file__).resolve().parents[2] / 'data' / 'study5'
BATCHES = ('judge',) + tuple(f'judge_b{n}' for n in range(2, 10))  # Read directly: study5.py imports service code that has since changed.
KINDS = ('special', 'everyday')
CONDITIONS = ('role_only', 'invented', 'real')
PAIRS = (('invented', 'role_only'), ('real', 'role_only'), ('invented', 'real'))
METRICS = ('recall', 'concerns', 'outside', 'drift')


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def hit(made, k, first):
    # Chance that k of the role's five arguments include one of the `made` numbers.
    if first:
        return float(1 in made)
    return 1 - comb(5 - len(made), k) / comb(5, k)


def by_role(ids):
    groups = defaultdict(set)
    for i in ids:
        g, a = i.split('-a')
        groups[g].add(int(a))
    return groups


def any_role(ids, k, first):
    miss = 1.0
    for made in by_role(ids).values():
        miss *= 1 - hit(made, k, first)
    return 1 - miss


def local(ids, code):
    return [i.split(':')[1] for i in ids if i.split(':')[0] == code]


def rows(k, first=False):
    out = {}
    for batch in BATCHES:
        packet, key = (load_json(DATA / batch / f'{n}.json') for n in ('packet', 'key'))
        answers = load_json(DATA / 'judged' / ('answers' + batch.removeprefix('judge') + '.json'))
        for code, topic in packet.items():
            judged, sets = answers[code], {key[s].split('-', 1)[1]: s for s in topic['sets']}
            for condition in CONDITIONS:
                s, base = sets[condition], sets['role_only']
                assert len(topic['sets'][s]) == 15
                raised = [(any_role(local(c['statement_ids'], s), k, first), c) for c in judged['concerns'] if local(c['statement_ids'], s)]
                drift = by_role(local(judged['drift'], s))
                out[key[code], condition] = {
                    'batch': batch, 'kind': load_json(DATA / 'runs' / f'{key[s]}.json')['kind'],
                    'recall': mean(any_role(g['statement_ids'], k, first) for g in judged['gold'][s]),
                    'concerns': sum(p for p, _ in raised),
                    'outside': sum(p for p, c in raised if c['gold_id'] == 'none'),
                    'new': sum(p for p, c in raised if not local(c['statement_ids'], base)),
                    'new_outside': sum(p for p, c in raised if c['gold_id'] == 'none' and not local(c['statement_ids'], base)),
                    'drift': sum((1 in made) if first else len(made) / 5 for made in drift.values()) / 3}
    return out


def compare(data, a, b, metric, kinds=KINDS):
    topics = sorted({t for t, _ in data if data[t, a]['kind'] in kinds})
    diff = [data[t, a][metric] - data[t, b][metric] for t in topics]
    nonzero = [d for d in diff if abs(d) > 1e-12]
    if not nonzero:
        return 0.0, 1.0, 0.0, len(topics)
    ranks = rankdata([abs(d) for d in nonzero])
    r = sum(rank if d > 0 else -rank for rank, d in zip(ranks, nonzero)) / sum(ranks)
    return mean(diff), wilcoxon(nonzero).pvalue, r, len(topics)


def main():
    table = []
    for label, k, first in [('1, any of five', 1, False), ('1, first only', 1, True), ('2', 2, False), ('3', 3, False), ('4', 4, False), ('5', 5, False)]:
        data = rows(k, first)
        print(f'\n== people per role: {label}  (topics {len(data) // len(CONDITIONS)})')
        for c in CONDITIONS:
            values = [data[t, c] for t, x in data if x == c]
            print(f'  {c:10s}', '  '.join(f'{m} {mean(v[m] for v in values):.3f}' for m in METRICS + ('new', 'new_outside')))
        for a, b in PAIRS:
            print(f'  {a} - {b}:', '  '.join('{} {:+.3f} (p={:.3g}, r={:+.2f})'.format(m, *compare(data, a, b, m)[:3]) for m in METRICS))
        if k == 1:
            for kind in KINDS:
                print(f'    {kind}: invented - role_only', '  '.join('{} {:+.3f} (p={:.3g})'.format(m, *compare(data, 'invented', 'role_only', m, (kind,))[:2]) for m in METRICS))
        table += [{'people': label, 'topic_id': t, 'condition': c, **{m: round(v, 4) if isinstance(v, float) else v for m, v in row.items()}} for (t, c), row in data.items()]
    path = DATA / 'results' / 'one_person.csv'
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, table[0])
        writer.writeheader()
        writer.writerows(table)


if __name__ == '__main__':
    main()
