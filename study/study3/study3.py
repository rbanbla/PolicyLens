"""Study 3: the service's own debate (issues, moderator, one statement per turn) on PERSPECTRA claims, two role cards.

Both conditions share the roles, drawn per topic by one simple prompt (three roles with goal and red_line), and both
carry a value line from Study 2's prompt (the value this person, unlike most people, weighs most on the claim).
  role_value     role card + value line made from the role card alone.
  persona_value  role card + persona (facts and the name-stripped profile) + value line. Each role searches with its own
                 text (claim, name, position, goal, red line) against the persona, professional_persona and
                 cultural_background embeddings: top 50 adults, MMR (0.7) against the people earlier roles took. The value
                 line comes from the person alone (Study 2's prompt and input). Unlike the service, debaters see the profile.
The first run (claim-based retrieval, value lines made with the role card, facts only) is kept in data/study3/v1; this
run reuses its roles and the role condition's value lines.
The debate runs the service's code: its schemas, validation, issue order, moderator rules and caps (server/agents), its
prompts (prompts/common, issues, moderator, debate, references, lang_en) and one repair round, as runner.py does.
Left out: server sources (none fit these topics), the note tool and the user's choices; role 0 opens every issue it
touches. pages is the claim alone. Same model and prompts in both conditions; only the role cards differ.

Run with the project venv (Django is needed for the service modules):
  .venv/Scripts/python.exe study/study3/study3.py prepare | debate | export | import   [--topics 1 9 20] [--only persona_value]
"""
import argparse
import json
import random
import re
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'study' / 'study2')]
from django.conf import settings
settings.configure(USE_I18N=False)
import study2 as s2  # Also puts study1 on the path.
from common import embed, generate, generator_model, load_json, obj, save_json
from judge import check
from server.agents.memory.context import all_issues, assigned_claim, issue_of, numbered_steps, opener, pending_issue, reference_ids, spoken_roles
from server.agents.schemas import moderator as moderator_schema, report
from server.agents.tools.documents import align_citations, numbered_pages
from server.agents.validation import validate_moderator, validate_positions, validate_report, validate_shape

DATA = ROOT / 'data' / 'study3'
CONDITIONS = ('role_value', 'persona_value')
TOPICS = (1, 9, 20)
ROLES = 3
OPENER = 0  # No user here: role 0 stands where the user's role would open each issue.
PROMPTS = {name: (ROOT / 'prompts' / f'{name}.md').read_text(encoding='utf-8') for name in ('common', 'issues', 'moderator', 'debate', 'references', 'lang_en')}
STUDY_NOTE = """Study setting: pages holds one policy claim instead of a full document; cite it exactly as written.
persona comes from Nemotron-Personas-USA, not Korea, and also carries profile, a short narrative about the person: background
like the facts, never to be quoted or imitated. A role card's value is the value this role weighs most, unlike most people;
let it shape what the role defends."""
TEXT = {'type': 'string'}
ROLES_PROMPT = s2.COMMON + """
Identify the three groups whose interests in this policy claim differ the most, so that together they cover the strongest
reasons for and against it; mix those who gain, those who bear costs and those who carry it out where possible. For each:
name (a general group name, at most 30 characters), doc_role (its position under the policy), gains, burdens,
goal (the concrete thing it wants to keep or win under this policy, never a general value such as fairness or
transparency), red_line (what it can hardly give up, equally concrete), impact (what the policy means for it, at most two
sentences) and why_distinct (why its interest differs from the other two)."""
ROLE_FIELDS = ('name', 'doc_role', 'gains', 'burdens', 'goal', 'red_line', 'impact', 'why_distinct')
ROLES_SCHEMA = obj({'roles': {'type': 'array', 'items': obj({f: TEXT for f in ROLE_FIELDS})}})


def role_query(claim, role):
    return f"{claim} {role['name']}: {role['doc_role']} Goal: {role['goal']} Red line: {role['red_line']}"


def value(claim, person, model):
    return generate(s2.VALUE_PROMPT, {'claim': claim, 'person': person}, s2.VALUE, model)[0]['value']


def profile(person):
    # The narratives open with the person's full name; it is removed, as the service removes names before agents see them.
    text = ' '.join(person[f] for f in s2.NARRATIVE)
    name = re.match(r"([A-Z][\w'-]+ [A-Z][\w'-]+)\b", person['persona'])
    for part in ([name.group(1)] + name.group(1).split() if name else []):
        text = re.sub(rf"\b{re.escape(part)}\b(?:'s)?", 'the person', text)
    return re.sub(r'(the person)(?: the person)+', r'\1', text)


def prepare(args):
    persons, model = s2.people(), generator_model()
    if load_json(s2.DATA / 'persona_ids.json') != [p['uuid'] for p in persons]:
        raise SystemExit('Study 2 persona vectors do not match personas_usa.jsonl.')
    vectors = np.load(s2.DATA / 'persona_vectors.npy')
    adult = np.array([p['age'] >= 18 for p in persons])
    topics = {t['topic_id']: t for t in load_json(s2.STUDY1 / 'topics.json')}
    path = DATA / 'setup.json'
    setup = load_json(path) if path.exists() else {}
    # Roles and the role condition's value lines are kept from the first run, so only the persona side changes.
    reused = load_json(DATA / 'v1' / 'setup.json') if (DATA / 'v1' / 'setup.json').exists() else {}
    for tid in args.topics:
        if str(tid) in setup:
            continue
        claim = topics[tid]['topic']
        previous = reused.get(str(tid))
        if previous:
            roles, role_values = previous['roles'], previous['values']['role_value']
        else:
            roles = generate(ROLES_PROMPT, {'claim': claim}, ROLES_SCHEMA, model)[0]['roles']
            if len(roles) < ROLES:
                raise SystemExit(f'topic {tid}: fewer than {ROLES} roles')
            roles = roles[:ROLES]
            role_values = [value(claim, {'role': r}, model) for r in roles]
        claim_vector, *role_vectors = s2.unit(np.array(embed([claim] + [role_query(claim, r) for r in roles])))
        # Each role searches with its own text: top 50 adults, MMR (0.7) against the people the earlier roles took.
        order = []
        for rv in role_vectors:
            sims = np.where(adult, vectors @ rv, -1)
            sims[order] = -1
            pool = list(np.argsort(-sims)[:s2.POOL])
            order.append(max(pool, key=lambda i: s2.MMR_WEIGHT * sims[i] - (1 - s2.MMR_WEIGHT) * max([vectors[i] @ vectors[j] for j in order], default=0)))
        people = [persons[i] for i in order]
        setup[str(tid)] = {
            'claim': claim, 'roles': roles, 'model': model, 'prompts': {'roles': ROLES_PROMPT, 'value': s2.VALUE_PROMPT},
            'personas': [{'uuid': p['uuid'], 'facts': s2.facts(p), 'profile': profile(p), 'claim_similarity': float(vectors[i] @ claim_vector),
                          'role_similarity': float(vectors[i] @ rv)} for p, i, rv in zip(people, order, role_vectors)],
            # The persona's value line comes from the person alone, as in Study 2; the role card is not shown.
            'values': {'role_value': role_values, 'persona_value': [value(claim, s2.card(p), model) for p in people]}}
        save_json(path, setup)
        print(f'topic {tid}: roles {[r["name"] for r in roles]}; people {[p["occupation"] for p in people]}')


def cards(topic, condition):
    # The service's role card (runner.role_card) plus the value line; persona facts only in the persona condition.
    return [{**role, 'value': line, **({'persona': {**person['facts'], 'profile': person['profile']}} if condition == 'persona_value' else {})}
            for role, line, person in zip(topic['roles'], topic['values'][condition], topic['personas'])]


def run_debate(tid, condition, topic, model):
    pages, roles, steps, usage = [topic['claim']], cards(topic, condition), [], {'input': 0, 'output': 0, 'calls': 0, 'repairs': 0}

    def call(stage, data, schema, extra_check):
        # runner.generate without tools: common + stage prompt (+ references) + English, then one repair round.
        instructions = '\n'.join([PROMPTS['common'], PROMPTS[stage]] + ([PROMPTS['references']] if stage != 'moderator' else [])
                                 + [PROMPTS['lang_en'], STUDY_NOTE])
        body = data
        for retry in (True, False):
            out, used = generate(instructions, body, schema, model)
            usage.update(input=usage['input'] + used['input'], output=usage['output'] + used['output'], calls=usage['calls'] + 1)
            try:
                validate_shape(out, schema)
                align_citations(pages, [entry['citation'] for entry in out.get('items', [])])
                extra_check(out)
                return out
            except ValueError as exc:
                if not retry:
                    raise
                usage['repairs'] += 1
                body = {**data, 'rejected_output': json.dumps(out, ensure_ascii=False), 'validation_error': str(exc)}

    def history(stage):
        allowed = {'moderator': ('issues', 'debate', 'issue_close'), 'debate': ('issues', 'debate', 'issue_close')}[stage]
        return [{'stage': s['stage'], 'role': s['role'], 'result': s['result'], 'speaker': 'PolicyLens' if s['role'] is None else roles[s['role']]['name'],
                 **({'moderator': s['moderator']} if 'moderator' in s else {})} for s in numbered_steps(steps) if s['stage'] in allowed]

    everyone = [{'index': i, **card} for i, card in enumerate(roles)]
    issues = call('issues', {'pages': numbered_pages(pages), 'history': [], 'allowed_target_ids': [], 'roles': everyone}, report('issues', []),
                  lambda out: (validate_report(pages, out, 'issues', []), validate_positions(out, ROLES)))
    steps.append({'stage': 'issues', 'role': None, 'result': issues})
    while True:
        context = history('debate')
        issue, said = pending_issue(context)
        if issue is None:
            break
        if said:
            last = next((s['role'] for s in reversed(steps) if s['stage'] == 'debate'), None)
            spoken = spoken_roles(context, issue['id'])
            low = issue.get('low_relevance', [])
            statements = {s['result']['items'][0]['id']: s['role'] for s in context if s['stage'] == 'debate' and 'moderator' in s and issue_of(s) == issue['id']}
            data = {'pages': numbered_pages(pages), 'roles': everyone, 'history': history('moderator'), 'issues': all_issues(context),
                    'current_issue_id': issue['id'], 'spoken_roles': spoken, 'last_speaker': last, 'noted_issues': []}
            out = call('moderator', data, moderator_schema(list(statements)),
                       lambda out: validate_moderator(pages, out, ROLES, last, low, spoken, statements))
            if out['close']:
                steps.append({'stage': 'issue_close', 'role': None, 'result': {'summary': out['summary'], 'items': []},
                              'moderator': {'summary': out['summary'], 'closed': issue['id'], 'question': out['question'], 'by': 'moderator'}})
                continue
            decision = {'summary': out['summary'], 'next': [{'speaker': out['speaker'], 'issue_id': issue['id'], 'question': out['question'], 'shifted_by': out['shifted_by']}]}
        else:
            decision = {'summary': '', 'next': [{'speaker': opener(issue, OPENER, ROLES), 'issue_id': issue['id'], 'question': ''}]}
        turn = decision['next'][0]
        role = turn['speaker']
        targets = reference_ids(context, 'debate', role)
        claim = assigned_claim(context, turn['issue_id'], role)
        data = {'pages': numbered_pages(pages), 'history': context, 'allowed_target_ids': targets, 'acting_role': roles[role],
                'assigned_claims': [claim], 'moderator_question': turn['question']}
        required = [target for target in claim.values() if target]

        def debate_check(out):
            for item in out['items']:
                item['target_ids'] = list(dict.fromkeys(required + item['target_ids']))
            validate_report(pages, out, 'debate', targets)
        result = call('debate', data, report('debate', targets), debate_check)
        steps.append({'stage': 'debate', 'role': role, 'result': result, 'moderator': decision})
    return {'topic_id': tid, 'claim': topic['claim'], 'condition': condition, 'model': model, 'cards': roles,
            'prompts': {**PROMPTS, 'study_note': STUDY_NOTE}, 'steps': numbered_steps(steps), 'usage': usage}


def debate(args):
    setup, model = load_json(DATA / 'setup.json'), generator_model()
    jobs = [(tid, c) for tid in args.topics for c in (args.only or CONDITIONS) if not (DATA / 'debates' / f't{tid:03d}-{c}.json').exists()]
    print(f'model {model}; {len(jobs)} debates to run')
    with ThreadPoolExecutor(max(1, len(jobs))) as pool:
        futures = {pool.submit(run_debate, tid, c, setup[str(tid)], model): (tid, c) for tid, c in jobs}
        for future in as_completed(futures):
            tid, c = futures[future]
            try:
                result = future.result()
                save_json(DATA / 'debates' / f't{tid:03d}-{c}.json', result)
                said = sum(s['stage'] == 'debate' for s in result['steps'])
                print(f't{tid:03d}-{c}: {said} statements, {result["usage"]["calls"]} calls, {result["usage"]["repairs"]} repairs', flush=True)
            except Exception:
                (DATA / 'errors').mkdir(parents=True, exist_ok=True)
                (DATA / 'errors' / f't{tid:03d}-{c}.txt').write_text(traceback.format_exc(), encoding='utf-8')
                print(f't{tid:03d}-{c}: FAILED (see data/study3/errors)', flush=True)


def transcript(run):
    # What a reader of the service screen sees: each issue's opening positions, then the moderator's questions and statements.
    names = [card['name'] for card in run['cards']]
    out = []
    for step in run['steps']:
        if step['stage'] == 'issues':
            for item in step['result']['items']:
                out.append({'id': f'{item["id"]}-q', 'speaker': 'Moderator', 'text': f'Issue: {item["issue"]} ({item["contested"]})'})
                out += [{'id': f'{item["id"]}-p{p["role"]}', 'speaker': names[p['role']], 'text': p['stance']} for p in item['positions']]
        elif step['stage'] == 'debate':
            item, question = step['result']['items'][0], step['moderator']['next'][0]['question']
            if question:
                out.append({'id': f'{item["id"]}-q', 'speaker': 'Moderator', 'text': question})
            out.append({'id': item['id'], 'speaker': names[step['role']],
                        'text': f'[{item["response"]}] {item["issue"]} {item["reason"]} Stake: {item["stake"]} Request: {item["request"]} Condition: {item["condition"]}'})
        elif step['stage'] == 'issue_close':
            out.append({'id': f'close-{step["moderator"]["closed"]}', 'speaker': 'Moderator', 'text': f'(closed) {step["moderator"]["question"]}'})
    return out


def export(args):
    gold = {t['topic_id']: t['gold'] for t in load_json(s2.STUDY1 / 'topics.json')}
    stems = sorted(p.stem for p in (DATA / 'debates').glob('t*.json'))
    random.SystemRandom().shuffle(stems)  # A fixed seed gave every rerun the same codes, so a judge who saw an earlier key knew them.
    key, packet = {}, {}
    for n, stem in enumerate(stems, 1):
        run, code = load_json(DATA / 'debates' / f'{stem}.json'), f'E{n:02d}'
        key[code] = stem
        packet[code] = {'claim': run['claim'], 'reference_opinions': [{'gold_id': g['gold_id'], 'opinion': g['opinion']} for g in gold[run['topic_id']]],
                        'transcript': transcript(run)}
    save_json(DATA / 'judge' / 'packet.json', packet)
    save_json(DATA / 'judge' / 'key.json', key)  # Open only after answers.json is written.
    print(f'{len(packet)} debates in data/study3/judge/packet.json')


def import_answers(args):
    packet, answers, key = (load_json(DATA / 'judge' / f'{name}.json') for name in ('packet', 'answers', 'key'))
    if set(answers) != set(packet):
        raise SystemExit('answers must cover exactly the packet codes')
    rows = []
    for code, judgment in sorted(answers.items(), key=lambda pair: key[pair[0]]):
        check(judgment, packet[code])
        run = load_json(DATA / 'debates' / f'{key[code]}.json')
        save_json(DATA / 'judged' / f'{key[code]}.json', {**judgment, 'judge_model': 'Claude Opus 5.5 (Claude Code session, blind packet)', 'code': code})
        rows.append({'debate': key[code], 'statements': sum(s['stage'] == 'debate' for s in run['steps']),
                     'issues': len(run['steps'][0]['result']['items']), 'covered': sum(g['covered'] for g in judgment['gold']),
                     'gold': len(judgment['gold']), 'points': len(judgment['points']), 'tokens': run['usage']['input'] + run['usage']['output']})
    (DATA / 'results').mkdir(parents=True, exist_ok=True)
    s2.write_csv(DATA / 'results' / 'debates.csv', rows)
    for r in rows:
        print(r)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=('prepare', 'debate', 'export', 'import'))
    parser.add_argument('--topics', type=int, nargs='+', default=list(TOPICS))
    parser.add_argument('--only', nargs='+', choices=CONDITIONS)
    args = parser.parse_args()
    {'prepare': prepare, 'debate': debate, 'export': export, 'import': import_answers}[args.step](args)


if __name__ == '__main__':
    main()
