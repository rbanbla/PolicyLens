import re

from django.utils.translation import gettext as _, gettext_noop

from .memory.context import added_issues, all_issues, issue_of, numbered_steps, opener, pending_issue
from .planning import MIN_BEFORE_SKIP, next_phase, next_stage, phase_of
from .tools.documents import clean

LABELS = {'independent': gettext_noop('입장 살펴보기'), 'issues': gettext_noop('쟁점 정리'), 'debate': gettext_noop('쟁점 토론'), 'issue_close': gettext_noop('쟁점 마무리'), 'close': gettext_noop('토론 마무리'), 'final': gettext_noop('주의 조항 정리')}


PRIORITY_NOTES = {'높음': gettext_noop('챙겨도 막기 어려워요'), '중간': gettext_noop('챙기면 막을 수 있어요'), '낮음': gettext_noop('불편하거나 불확실해요')}
PRIORITY_RULE = '막을 수 있는지를 본다'  # In the issues and final prompts since 2026-12-03.


def priority_note(run, stage, item):
    # What the level means. A run keeps the prompts it started with, so one graded by the older rule gets no note.
    if PRIORITY_RULE not in run.prompts.get(stage, ''):
        return ''
    if stage == 'issues' and run.selected_role in item.get('low_relevance', []):
        return _('주로 다른 역할이 잃어요')  # The issues step lowers a clause only another role loses by, so its level says nothing about preventing it.
    return _(PRIORITY_NOTES[item['priority']])


def step_label(run, stage, role):
    label = _(LABELS[stage])
    if role is not None:
        label += ' · ' + run.analysis['roles'][role]['name']
    return label


def speaker_name(run, role):
    return run.analysis['roles'][role]['name'] if role is not None else 'PolicyLens'


def issue_result(steps):
    return next((step['result'] for step in steps if step['stage'] == 'issues'), {})


def marked_pages(pages, items):
    # The cited pages cut where a quote begins and ends, so the page can be drawn with the clauses highlighted.
    # Quotes are matched the way check_quote matches them, without spaces and look-alike marks, then mapped back to the page's own text.
    marked = []
    for number, page in enumerate(pages, 1):
        quotes = [(n, clean(item['citation']['quote'])) for n, item in enumerate(items, 1) if item.get('citation', {}).get('page') == number]
        if not quotes:
            continue
        kept = [i for i, char in enumerate(page) if clean(char)]
        text = ''.join(page[i] for i in kept)
        spans = sorted((kept[at], kept[at + len(quote) - 1] + 1, n) for n, quote in quotes if quote and (at := text.find(quote)) >= 0)
        parts, end = [], 0
        for start, stop, n in spans:
            start = max(start, end)  # Two issues may cite overlapping words; the later one marks what is left.
            parts += [{'text': page[end:start]}, {'text': page[start:max(start, stop)], 'number': n}]
            end = max(end, stop)
        marked.append({'number': number, 'parts': parts + [{'text': page[end:]}]})
    return marked


def issue_cards(run, steps):
    # Page 3: the document with the disputed clauses marked, and each issue with every role's one-line opening position.
    result = issue_result(steps)
    result = {**result, 'document': marked_pages(run.pages, result.get('items', []))}
    roles = run.analysis.get('roles', [])
    for item in result.get('items', []):
        item['priority_note'] = priority_note(run, 'issues', item)
        for position in item.get('positions', []):
            position.update(name=roles[position['role']]['name'], is_self=position['role'] == run.selected_role,
                            is_low=position['role'] in item.get('low_relevance', []))
    return result


def numbered_issues(steps):
    # Issues picked up front come first, then the moderator's additions, numbered in that order.
    return {issue['id']: {**issue, 'number': number} for number, issue in enumerate(all_issues(steps), 1)}


def new_issues(steps):
    # Runs made before the note tool: the moderator's added issues, which were debated.
    issues = numbered_issues(steps)
    return [issues[issue['id']] for step in steps for issue in step.get('moderator', {}).get('new_issues', [])]


def issue_notes(run):
    issues = numbered_issues(numbered_steps(run.steps) + added_issues(run))
    debating = next_stage(run.steps) == 'debate'  # Notes can join the debate until it closes.
    return [{'id': f'note-{note.pk}', 'pk': note.pk, 'run': run.pk, 'step': note.step, 'issue': note.issue, 'reason': note.reason, 'page': note.page, 'quote': note.quote,
             'during': issues.get(note.during), 'added': issues.get(f'note-{note.pk}'), 'can_add': debating and note.added_at is None}
            for note in run.notes.order_by('pk')]


def current_issue(run):
    steps = numbered_steps(run.steps)
    issues = numbered_issues(steps + added_issues(run))
    if not issues:
        return None
    if steps[-1]['stage'] in ('close', 'final'):
        return {'ended': True, 'board': issue_board(steps, issues, None)}
    pending, said = pending_issue(steps + added_issues(run))
    debate = [step for step in steps if step['stage'] == 'debate' and 'moderator' in step]
    if not pending and not debate:
        return None
    issue = issues[pending['id'] if pending else issue_of(debate[-1])]
    issue = {**issue, 'board': issue_board(steps, issues, issue['id']), 'members': issue_members(run, issue, debate)}
    if pending:
        # The user may move on once the issue has had enough statements; the last issue then ends the debate.
        issue.update(can_skip=said >= MIN_BEFORE_SKIP and next_stage(run.steps) == 'debate',
                     remaining=max(MIN_BEFORE_SKIP - said, 0), is_last=pending['id'] == list(issues)[-1])
    return issue


def issue_board(steps, issues, now):
    # Every issue of the debate in order: done, under debate or still to come, with the closing words of the ones that are closed.
    closings, order = issue_closings(steps), list(issues)
    at = order.index(now) if now else len(order)
    return [{**issue, 'state': 'done' if n < at else 'now' if n == at else 'next', 'closing': closings.get(key, '')}
            for n, (key, issue) in enumerate(issues.items())]


def issue_closings(steps):
    return {step['moderator']['closed']: step['moderator']['summary'] for step in steps if step['stage'] == 'issue_close'}


def issue_members(run, issue, debate):
    # Who takes part in the issue under debate, how often they spoke and how they last answered.
    members = []
    for index, role in enumerate(run.analysis['roles']):
        said = [step['result']['items'][0] for step in debate if step['role'] == index and issue_of(step) == issue['id']]
        members.append({'index': index, 'name': role['name'], 'is_self': index == run.selected_role, 'is_low': index in issue.get('low_relevance', []),
                        'said': len(said), 'response': said[-1].get('response', '') if said else ''})
    return members


def is_complete(run):
    return bool(run.steps) and run.steps[-1]['stage'] == 'final'


def display_steps(run):
    steps = numbered_steps(run.steps)
    issues = numbered_issues(steps + added_issues(run))
    notes = issue_notes(run)
    opened, previous, known = set(), None, known_evidence(steps)
    for index, step in enumerate(steps):
        step['notes'] = [note for note in notes if note['step'] == index + 1]
        role, stage = step['role'], step['stage']
        issue = issue_of(step) if stage == 'debate' and 'moderator' in step else None
        step.update(label=step_label(run, stage, role), number=index + 1,
                    speaker=speaker_name(run, role),
                    is_self=role is not None and role == run.selected_role,
                    opens=issue is not None and issue not in opened,  # The first statement on an issue states it; later ones answer.
                    issue=issues.get(issue), issue_changed=issue is not None and issue != previous,
                    phase=phase_of(stage))
        opened.add(issue)
        previous = issue or previous
        for item in step['result']['items']:
            item['references'] = [reference(run, steps, target) for target in item.get('target_ids', [])]
            if stage == 'final':
                item['priority_note'] = priority_note(run, 'final', item)
                # Page 5 shows the statements a caution clause came from and how those issues closed.
                cited = {ref['issue_id'] for ref in item['references'] if ref.get('issue_id')}
                item['closings'] = [{**issues[key], 'closing': text} for key, text in issue_closings(steps).items() if key in cited and key in issues]
            item['sources'] = resolved(item, known)
    return steps


def reference(run, steps, target):
    # Name the linked speaker so several links on one message tell apart; an issue card or note has no speaker.
    if target.startswith('note-'):
        return {'id': target, 'page': 'review', 'note': True}  # An added note's card sits under the debate.
    source = steps[int(target.split('-')[0][1:]) - 1]
    item = next((item for item in source['result']['items'] if item['id'] == target), {})
    return {'id': target, 'page': phase_of(source['stage']), 'role': source['role'], 'is_self': source['role'] is not None and source['role'] == run.selected_role,
            'speaker': speaker_name(run, source['role']) if source['role'] is not None else '',
            'issue_id': issue_of(source) if source['stage'] == 'debate' and 'moderator' in source else '',
            'text': item.get('request') or item.get('reason', '')}


def progress(run):
    stage = next_stage(run.steps)
    next_label, next_name, next_role = '', '', None
    if stage and run.selected_role is not None:
        # Only an issue's opening speaker is known ahead; after that the moderator decides inside the step.
        issue, said = pending_issue(numbered_steps(run.steps) + added_issues(run))
        if stage == 'debate' and issue and not said:
            next_role = opener(issue, run.selected_role, len(run.analysis['roles']))
        next_label = step_label(run, stage, next_role)
        next_name = speaker_name(run, next_role)
    return {'cursor': len(run.steps), 'complete': is_complete(run), 'next_phase': next_phase(run.steps),
            'next_label': next_label, 'next_name': next_name,
            'next_is_self': next_role is not None and next_role == run.selected_role,
            'error': run.error}


DOCUMENT = ('source_id', 'kind', 'title', 'issuer', 'version', 'source_url')


def known_evidence(steps):
    return {e['id']: e for step in steps for e in step.get('evidence', [])}


def resolved(item, known):
    # A cited evidence number drawn the way older runs stored their copied sources, so one template shows both.
    return item.get('sources') or [{**known[ref['id']], 'quote': known[ref['id']]['excerpt'], 'finding': ref['finding']}
                                   for ref in item.get('evidence', []) if ref['id'] in known]


def evidence(run):
    # Page 5: only the documents the agents cited, in the order first cited, each with who cited it and what they found.
    documents, known = {}, known_evidence(run.steps)
    for step in run.steps:
        label = step_label(run, step['stage'], step['role'])
        for item in step['result']['items']:
            for source in resolved(item, known):
                documents.setdefault(source['source_id'], {**{key: source.get(key, '') for key in DOCUMENT}, 'cites': []})['cites'].append({'label': label, **source})
    return list(documents.values())


def plain_text(text):
    # Raw markdown marks would reveal which side of the blind comparison is the single prompt.
    text = re.sub(r'(?m)^\s*\|?[\s:|-]*-{3,}[\s:|-]*\n?', '', text)
    text = re.sub(r'(?m)^(#+|>)\s*', '', text).replace('**', '').replace('`', '')
    text = re.sub(r'(?m)^\|\s*|\s*\|\s*$', '', text).replace(' | ', ' / ')
    return re.sub(r'\n{3,}', '\n\n', text)


def caution_text(items):
    # Both sides of the comparison use these lines, so the layout does not reveal which result is which. Empty fields are left out.
    fields = [(_('영향: %(text)s'), 'impact'), (_('내 해석: %(text)s'), 'my_reading'), (None, 'other_reading'), (_('확인할 것: %(text)s'), 'check'),
              (_('물어볼 질문: %(text)s'), 'question'), (_('불확실한 부분: %(text)s'), 'uncertainty')]
    lines = []
    for number, item in enumerate(items, 1):
        page, quote = item['citation']['page'], item['citation']['quote']
        lines.append(f'{number}. {item["issue"]}')
        if item['reason'].strip():
            lines.append(item['reason'])
        if quote.strip():
            lines.append((_('원문(%(page)s쪽): %(quote)s') if page else _('원문: %(quote)s')) % {'page': page, 'quote': quote})
        for label, key in fields:
            if key == 'my_reading' and item.get('phrase', '').strip():  # The disputed words come right before the readings.
                lines.append(_('갈리는 표현: "%(text)s"') % {'text': item['phrase']})
            if item.get(key, '').strip():
                # The other reading carries the name of the role who reads it that way.
                values = {'text': item[key], 'name': item.get('other_role', '').strip() or _('상대')}
                lines.append((label or _('%(name)s의 해석: %(text)s')) % values)
        lines.append('')  # No server-source lines: only PolicyLens has them, so they would give its side away. Page 5 shows them.
    return '\n'.join(lines)


def pipeline_text(run):
    return caution_text(run.steps[-1]['result']['items'])


def baseline_text(run):
    # Runs compared before the answer was copied into fields still show the answer itself.
    if not run.baseline_items:
        return plain_text(run.baseline)
    return plain_text(caution_text([{**item, 'citation': {'page': item['page'], 'quote': item['quote']}} for item in run.baseline_items]))
