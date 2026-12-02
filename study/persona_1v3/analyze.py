"""Open the key and compare the two arms. Run only after answers.json is saved."""
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

D = Path(__file__).resolve().parents[2] / 'data' / 'persona_1v3'
load = lambda name: json.loads((D / name).read_text(encoding='utf-8'))
answers, key = load('answers.json'), load('key.json')
rows = []
for code, judged in answers['sets'].items():
    doc, arm, rep, status = key[code]
    r = load(f'{doc}-{arm}-{rep}.json')
    loop = [c for c in r['calls'] if c['stage'] != 'analysis']
    extra = r['extra_calls']
    tok = lambda calls, k: sum(c.get(k) or 0 for c in calls)
    debate = [s for s in r['steps'] if s['stage'] == 'debate']
    per_issue = defaultdict(int)
    for s in debate:
        per_issue[s['moderator']['next'][0]['issue_id']] += 1
    responses = [s['result']['items'][0]['response'] for s in debate]
    rows.append({'doc': doc, 'arm': arm, 'rep': rep, 'code': code, 'points': len(judged['points']), 'names': judged['points'],
                 'items': len(judged['quality']), 'quality': mean(judged['quality']), 'statements': len(debate),
                 'cap': sum(n >= 10 for n in per_issue.values()), 'issues': len(r['steps'][0]['result']['items']), 'clauses': len(r['steps'][0]['result']['clauses']),
                 'calls': len(loop) + len(extra), 'input': tok(loop, 'input_tokens') + tok(extra, 'input_tokens'),
                 'output': tok(loop, 'output_tokens') + tok(extra, 'output_tokens'), 'extra_input': tok(extra, 'input_tokens'),
                 'seconds': r['seconds'], 'repairs': sum(c['purpose'] == 'repair' for c in loop), 'failures': len(r['failures']),
                 'extra_errors': sum('error' in c for c in extra), 'responses': {x: responses.count(x) for x in set(responses)},
                 'issue_list': [i['issue'] for i in r['steps'][0]['result']['items']], 'notes': len(r['notes'])})
rows.sort(key=lambda r: (r['doc'], r['rep'], r['arm']))
for r in rows:
    print(r['doc'][-5:], r['rep'], f"{r['arm']:5s}", 'points', r['points'], r['names'], 'q', round(r['quality'], 2), 'items', r['items'], '| stmts', r['statements'], 'cap', r['cap'],
          '| calls', r['calls'], 'in', r['input'] // 1000, 'k (extra', r['extra_input'] // 1000, 'k) out', r['output'] // 1000, 'k', r['seconds'], 's', 'repairs', r['repairs'], 'fail', r['failures'], 'xerr', r['extra_errors'])
print()
for metric in ('points', 'items', 'quality', 'statements', 'cap', 'clauses', 'calls', 'input', 'output', 'seconds', 'repairs', 'failures'):
    one, three = ([r[metric] for r in rows if r['arm'] == a] for a in ('one', 'three'))
    pairs = [t - o for t, o in zip(three, one)]
    print(f'{metric:10s} one {mean(one):10.2f}  three {mean(three):10.2f}  diff {mean(pairs):+10.2f}  pairs up/same/down {sum(p > 0 for p in pairs)}/{sum(p == 0 for p in pairs)}/{sum(p < 0 for p in pairs)}')
print()
for doc in dict.fromkeys(r['doc'] for r in rows):
    got = {a: set().union(*(r['names'] for r in rows if r['doc'] == doc and r['arm'] == a)) for a in ('one', 'three')}
    print(doc, 'one', sorted(got['one']), 'three', sorted(got['three']), '| only one', sorted(got['one'] - got['three']), 'only three', sorted(got['three'] - got['one']))
    for arm in ('one', 'three'):
        a, b = ([set(r['names']) for r in rows if r['doc'] == doc and r['arm'] == arm])
        print('   same arm overlap', arm, round(len(a & b) / len(a | b), 2))
    for rep in (1, 2):
        a, b = ([set(r['names']) for r in rows if r['doc'] == doc and r['rep'] == rep])
        print('   cross arm overlap rep', rep, round(len(a & b) / len(a | b), 2))
for r in rows:
    print(r['doc'][-5:], r['rep'], r['arm'], r['issue_list'], r['responses'])
