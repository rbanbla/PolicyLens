"""Metrics, tests and the human-review sample for Study 1. Run after judge.py.

Per debate: gold-opinion recall (primary), distinct points, S-Emb (1 - mean pairwise cosine of statement embeddings),
S-BLEU (self-BLEU-4, lower is more diverse), off-topic rate, stance-change rate, points per 1k tokens.
Per topic, the three repetitions are averaged; conditions are compared with the Wilcoxon signed-rank test and the
matched-pairs rank-biserial correlation. Off-topic rate gets a non-inferiority test: B is not worse than A by 5 points.
20% of judged debates go to human_review.csv, blind to condition, for people to check the judge.

Usage: python analyze.py
"""
import csv
import random
import re
from collections import Counter
from itertools import combinations
from math import exp, log, sqrt
from statistics import mean, median
from scipy.stats import rankdata, wilcoxon
from common import DATA, JUDGED, RUNS, SEED, embed, load_json, save_json

RESULTS = DATA / 'results'
EMBEDDINGS = DATA / 'embeddings'
METRICS = ('recall', 'points', 's_emb', 's_bleu', 'off_topic', 'stance_change', 'points_per_1k_tokens')
PAIRS = (('B', 'A'), ('B', 'A_prime'), ('A_prime', 'A'))
MARGIN = 0.05


def statements(run):
    return [e for e in run['transcript'] if e['speaker'] != 'Moderator']


def s_emb(run):
    path = EMBEDDINGS / f'{run["stem"]}.json'
    if not path.exists():
        save_json(path, embed([e['text'] for e in statements(run)]))
    vectors = load_json(path)
    cos = lambda a, b: sum(x * y for x, y in zip(a, b)) / (sqrt(sum(x * x for x in a)) * sqrt(sum(y * y for y in b)))
    return 1 - mean(cos(a, b) for a, b in combinations(vectors, 2))


def bleu(hypothesis, references, n=4):
    # Sentence BLEU-4 with add-one smoothing for n > 1, as in Self-BLEU.
    precisions = []
    for k in range(1, n + 1):
        grams = Counter(tuple(hypothesis[i:i + k]) for i in range(len(hypothesis) - k + 1))
        best = Counter()
        for ref in references:
            best |= Counter(tuple(ref[i:i + k]) for i in range(len(ref) - k + 1))
        hit, total = sum(min(c, best[g]) for g, c in grams.items()), max(sum(grams.values()), 0)
        precisions.append((hit + (k > 1)) / (total + (k > 1)) if total else 0)
    if min(precisions) == 0:
        return 0.0
    closest = min((abs(len(r) - len(hypothesis)), len(r)) for r in references)[1]
    brevity = 1 if len(hypothesis) > closest else exp(1 - closest / max(len(hypothesis), 1))
    return brevity * exp(sum(log(p) for p in precisions) / n)


def s_bleu(run):
    texts = [re.findall(r"[a-z0-9']+", e['text'].lower()) for e in statements(run)]
    return mean(bleu(t, texts[:i] + texts[i + 1:]) for i, t in enumerate(texts))


def stance_change(run):
    by_debater = {}
    for e in statements(run):
        by_debater.setdefault(e['debater'], []).append(e['position'])
    moves = [a != b for positions in by_debater.values() for a, b in zip(positions, positions[1:])]
    return sum(moves) / len(moves)


def row(run, judged, gold_count):
    tokens = run['usage']['input'] + run['usage']['output']
    covered = sum(g['covered'] for g in judged['gold'])
    return {'stem': run['stem'], 'topic_id': run['topic_id'], 'condition': run['condition'], 'rep': run['rep'],
            'recall': covered / gold_count, 'points': len(judged['points']), 's_emb': s_emb(run), 's_bleu': s_bleu(run),
            'off_topic': len(judged['off_topic']) / len(statements(run)), 'stance_change': stance_change(run),
            'points_per_1k_tokens': 1000 * len(judged['points']) / tokens, 'tokens': tokens,
            'judge_fallback': judged['fallback'],
            'persona_occupation_loosened': sum(p['occupation_loosened'] for p in run['personas'] or [])}


def rank_biserial(diffs):
    nonzero = [d for d in diffs if d]
    ranks = rankdata([abs(d) for d in nonzero])  # Tied differences share their average rank.
    plus = sum(rank for d, rank in zip(nonzero, ranks) if d > 0)
    minus = sum(rank for d, rank in zip(nonzero, ranks) if d < 0)
    return (plus - minus) / (plus + minus) if plus + minus else 0.0


def write_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def human_sample(runs, gold):
    # Blind codes, so reviewers cannot tell the condition either.
    picked = random.Random(SEED).sample(runs, max(1, round(len(runs) * 0.2)))
    codes = {run['stem']: f'H{n:03d}' for n, run in enumerate(picked, 1)}
    rows = []
    for run in picked:
        judged = load_json(JUDGED / f'{run["stem"]}.json')
        text = {e['id']: e['text'] for e in statements(run)}
        for g in judged['gold']:
            opinion = next(x['opinion'] for x in gold[run['topic_id']] if x['gold_id'] == g['gold_id'])
            rows.append({'code': codes[run['stem']], 'claim': run['claim'], 'gold_id': g['gold_id'], 'gold_opinion': opinion,
                         'judge_covered': g['covered'], 'evidence': ' || '.join(text[i] for i in g['statement_ids']),
                         'human_covered': '', 'note': ''})
    write_csv(RESULTS / 'human_review.csv', rows)
    save_json(RESULTS / 'human_review_key.json', codes)  # Kept apart; open only after the review.
    return len(picked)


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    gold = {t['topic_id']: t['gold'] for t in load_json(DATA / 'topics.json')}
    runs = []
    for path in sorted(JUDGED.glob('*.json')):
        run = load_json(RUNS / path.name)
        runs.append({**run, 'stem': path.stem})
    rows = [row(run, load_json(JUDGED / f'{run["stem"]}.json'), len(gold[run['topic_id']])) for run in runs]
    write_csv(RESULTS / 'per_run.csv', rows)
    topics = {}
    for r in rows:
        topics.setdefault((r['topic_id'], r['condition']), []).append(r)
    per_topic = [{'topic_id': t, 'condition': c, 'runs': len(rs), **{m: mean(x[m] for x in rs) for m in METRICS}}
                 for (t, c), rs in sorted(topics.items())]
    write_csv(RESULTS / 'per_topic.csv', per_topic)
    value = {(r['topic_id'], r['condition']): r for r in per_topic}
    lines = [f'# Study 1 results\n\n{len(rows)} judged debates, {len({r["topic_id"] for r in rows})} topics.\n',
             '| comparison | metric | topics | median diff | W | p | rank-biserial r |', '|---|---|---|---|---|---|---|']
    for left, right in PAIRS:
        shared = sorted({t for t, c in value if c == left} & {t for t, c in value if c == right})
        for m in METRICS:
            diffs = [value[(t, left)][m] - value[(t, right)][m] for t in shared]
            if len(diffs) < 6 or not any(diffs):
                lines.append(f'| {left} - {right} | {m} | {len(diffs)} | {median(diffs) if diffs else 0:.3f} | | | |')
                continue
            test = wilcoxon(diffs)
            lines.append(f'| {left} - {right} | {m} | {len(diffs)} | {median(diffs):.3f} | {test.statistic:.1f} | {test.pvalue:.4f} | {rank_biserial(diffs):.3f} |')
    shared = sorted({t for t, c in value if c == 'B'} & {t for t, c in value if c == 'A'})
    shifted = [value[(t, 'B')]['off_topic'] - value[(t, 'A')]['off_topic'] - MARGIN for t in shared]
    if len(shifted) >= 6 and any(shifted):
        test = wilcoxon(shifted, alternative='less')
        verdict = 'non-inferior' if test.pvalue < 0.05 else 'not shown non-inferior'
        lines.append(f'\nOff-topic non-inferiority (B - A < {MARGIN:.0%} points): one-sided Wilcoxon p = {test.pvalue:.4f} -> {verdict}.')
    fallbacks = sum(r['judge_fallback'] for r in rows)
    loosened = sum(r['persona_occupation_loosened'] for r in rows)
    lines.append(f'\nJudge fallbacks to another model: {fallbacks}. Persona occupation filters loosened: {loosened}.')
    lines.append(f'Human review sample: {human_sample(runs, gold)} debates in human_review.csv.')
    (RESULTS / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
