"""Rule-based measures of whether each debate stays on its purpose, per run and per condition.

Purpose (docs/PRODUCT_PLAN.md, page 4): show what the user's role may lose on the clause, why another role reads it
differently, and what to check. Off purpose: negotiating new rules or promises, and closing an issue as if the agents' agreement
decided the policy. Patterns are Korean surface forms found in the saved demo debates; they count, they do not judge.

Usage: .venv/Scripts/python.exe -X utf8 data/purpose_study/analyze.py  -> data/purpose_study/metrics.json and a table on stdout
"""
import json
import re
import statistics
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]

# A moderator question asking a role to offer a new rule, exception, guarantee or concession.
NEGOTIATE_Q = re.compile(r'제시할 수|제시해 주|밝혀 주세요.*기준|허용할|보전할|보전|마련할 수|약속|받아들일 수 있|인정할 수|수용할 수|재개할|소급|예외를 둘|기한을 제시|범위를 밝혀|범위를 제시|기준과 기한')
# A closing sentence that reports agreement or a settled rule, as if the debate decided the policy.
SETTLED = re.compile(r'확인되어|확인돼|동의했|동의해|합의|정리되어|정해져|수용했|받아들였|모였')
# A closing sentence that names the user's loss, the other reading or what to check.
PURPOSE = re.compile(r'잃|손실|탈락|소멸|환수|감액|불리|다르게|해석|확인할|확인해야|물어|문의|질문')
# A request that asks for a change or concession, against one that asks the agency to say how it reads or applies the clause.
CHANGE_REQ = re.compile(r'허용해|보전해|배제해|인정해|완화|소급|늘려|줄여|추가로|면제|유예해|예외로|바꿔|조정해|재개해|지급해|제외해|빼 주|않도록 해|해 주세요')
CHECK_REQ = re.compile(r'밝혀|알려|명시|공고에|안내해|확인해 주|적어 주|공개해')


def demo_runs():
    for doc in ('rent', 'stipend'):
        saved = json.loads((ROOT / 'data' / 'demo' / f'{doc}.json').read_text(encoding='utf-8'))
        for role, entry in enumerate(saved['roles']):
            if entry:
                yield {'name': f'{doc}-{role}-D', 'setting': f'{doc}-{role}', 'condition': 'D', 'steps': entry['steps'],
                       'roles': [r['name'] for r in saved['analysis']['roles']], 'selected_role': role, 'complete': True, 'calls': []}


def study_runs():
    for path in sorted((OUT / 'runs').glob('*.json')):
        run = json.loads(path.read_text(encoding='utf-8'))
        yield {**run, 'name': path.stem}


def issues_of(run):
    # Debate statements and the closing step, grouped by the issue they belong to, in order.
    issues = {}
    for number, step in enumerate(run['steps'], 1):
        if step['stage'] == 'debate':
            issue = step['moderator']['next'][0]['issue_id']
            issues.setdefault(issue, {'statements': [], 'close': None})['statements'].append((number, step))
        elif step['stage'] == 'issue_close':
            issues.setdefault(step['moderator']['closed'], {'statements': [], 'close': None})['close'] = step
    return issues


def words(text):
    return {w for w in re.findall(r'[가-힣A-Za-z0-9]{2,}', text)}


def repeats(item, earlier):
    # A request that shares most of its words with an earlier request on the same issue says the same thing again.
    mine = words(item['request'])
    return any(len(mine & words(e['request'])) / max(len(mine), 1) >= 0.5 for e in earlier)


def measure(run):
    user, roles = run['selected_role'], run['roles']
    rows = []
    for issue_id, issue in issues_of(run).items():
        statements = [step for _, step in issue['statements']]
        if not issue['close'] and len(statements) < 10:
            continue  # Unfinished: the run stopped mid-issue (credits ran out), so it says nothing about how the issue ends.
        questions = [s['moderator']['next'][0]['question'] for s in statements if s['moderator']['next'][0]['question']]
        to_user = [s for s in statements[1:] if s['role'] == user]
        items = [s['result']['items'][0] for s in statements]
        close = issue['close']
        reason = (close['moderator'].get('question') or '') if close else ''
        summary = (close['moderator'].get('summary') or '') if close else ''
        # A stretch where neither of two consecutive speakers is the user's role: the others negotiating between themselves.
        others_only = sum(1 for a, b in zip(statements, statements[1:]) if a['role'] != user and b['role'] != user)
        rows.append({
            'issue': issue_id, 'statements': len(statements), 'closed_by': close['moderator'].get('by', 'moderator') if close else 'cap',
            'questions': len(questions), 'negotiate_q': sum(bool(NEGOTIATE_Q.search(q)) for q in questions),
            'user_called': len(to_user), 'others_only_pairs': others_only,
            'requests': len(items), 'change_req': sum(bool(CHANGE_REQ.search(i['request'])) and not CHECK_REQ.search(i['request']) for i in items),
            'check_req': sum(bool(CHECK_REQ.search(i['request'])) for i in items),
            'close_settled': bool(SETTLED.search(reason)), 'close_purpose': bool(PURPOSE.search(reason)),
            'summary_purpose': bool(PURPOSE.search(summary)),
            'close_reason': reason, 'close_summary': summary,
            'responses': [i['response'] for i in items],
            # Debate quality: did replies push back, and did a speaker say again what was already said on this issue?
            'pushback': sum(i['response'] in ('제한', '반박') for i in items[1:]),
            'replies': len(items) - 1,
            'repeat': sum(repeats(items[n], items[:n]) for n in range(1, len(items))),
            'cites_source': sum(bool(i.get('evidence')) for i in items),
        })
    final = next((s for s in run['steps'] if s['stage'] == 'final'), None)
    tokens = sum(c.get('tokens') or 0 for c in run.get('calls', []))
    return {'name': run['name'], 'setting': run['setting'], 'condition': run['condition'], 'complete': run['complete'],
            'user_role': roles[user], 'issues': rows, 'final_items': len(final['result']['items']) if final else None,
            'calls': len(run.get('calls', [])), 'tokens': tokens}


def rate(rows, part, whole):
    total = sum(r[whole] for r in rows) if isinstance(rows[0][whole], int) and not isinstance(rows[0][whole], bool) else len(rows)
    return round(sum(r[part] for r in rows) / total, 2) if total else None


def summarize(measured):
    table = {}
    for condition in sorted({m['condition'] for m in measured}):
        runs = [m for m in measured if m['condition'] == condition]
        rows = [r for m in runs for r in m['issues']]
        closed = [r for r in rows if r['closed_by'] == 'moderator']
        table[condition] = {
            'runs': len(runs), 'complete': sum(m['complete'] for m in runs), 'issues': len(rows),
            'statements_per_issue': round(statistics.mean(r['statements'] for r in rows), 2),
            'statements_max': max(r['statements'] for r in rows),
            'hit_cap': sum(r['closed_by'] == 'cap' for r in rows),
            'negotiate_q_rate': rate(rows, 'negotiate_q', 'questions'),
            'change_req_rate': rate(rows, 'change_req', 'requests'),
            'check_req_rate': rate(rows, 'check_req', 'requests'),
            'others_only_pairs_per_issue': round(statistics.mean(r['others_only_pairs'] for r in rows), 2),
            'close_settled_rate': round(sum(r['close_settled'] for r in closed) / len(closed), 2) if closed else None,
            'close_purpose_rate': round(sum(r['close_purpose'] for r in closed) / len(closed), 2) if closed else None,
            'pushback_rate': rate(rows, 'pushback', 'replies'),
            'repeat_rate': rate(rows, 'repeat', 'replies'),
            'final_items': [m['final_items'] for m in runs],
            'tokens_median': statistics.median([m['tokens'] for m in runs]) if runs[0]['tokens'] else None,
            'calls_median': statistics.median([m['calls'] for m in runs]) if runs[0]['calls'] else None,
        }
    return table


if __name__ == '__main__':
    only_demo = '--demo' in sys.argv
    measured = [measure(run) for run in demo_runs()] + ([] if only_demo else [measure(run) for run in study_runs()])
    table = summarize(measured)
    (OUT / ('metrics_demo.json' if only_demo else 'metrics.json')).write_text(
        json.dumps({'table': table, 'runs': measured}, ensure_ascii=False, indent=1), encoding='utf-8')
    keys = list(next(iter(table.values())))
    print('cond ' + ' | '.join(keys))
    for condition, row in table.items():
        print(condition, ' | '.join(str(row[k]) for k in keys))
