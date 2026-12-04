import re

from django.utils.translation import gettext as _, gettext_noop

from ..avatars import cast_for
from .memory.context import added_issues, all_issues, issue_of, numbered_steps, opener, pending_issue
from .planning import MIN_BEFORE_SKIP, next_phase, next_stage, phase_of

LABELS = {'independent': gettext_noop('입장 살펴보기'), 'issues': gettext_noop('쟁점 정리'), 'debate': gettext_noop('쟁점 토론'), 'issue_close': gettext_noop('쟁점 마무리'), 'close': gettext_noop('토론 마무리'), 'final': gettext_noop('주의 조항 정리')}


def step_label(run, stage, role):
    label = _(LABELS[stage])
    if role is not None:
        label += ' · ' + run.analysis['roles'][role]['name']
    return label


def speaker_name(run, role):
    return run.analysis['roles'][role]['name'] if role is not None else 'PolicyLens'


def issue_result(steps):
    return next((step['result'] for step in steps if step['stage'] == 'issues'), {})


def issue_cards(run, steps):
    # Page 3: each issue with every role's one-line opening position under it.
    result = issue_result(steps)
    roles = run.analysis.get('roles', [])
    for item in result.get('items', []):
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
             'during': issues.get(note.during), 'added': issues.get(f'note-{note.pk}'), 'can_add': debating and note.added_at is None and not run.demo}
            for note in run.notes.order_by('pk')]


def note_outcomes(run):
    # Page 5: each note with the caution items that cite statements made on it. Only a note the user added was debated,
    # so only those can be traced; the final step may still use an undebated note, but nothing records which.
    steps = numbered_steps(run.steps)
    said_on = {item['id']: issue_of(step) for step in steps if step['stage'] == 'debate' and 'moderator' in step for item in step['result']['items']}
    final = steps[-1]['result']['items'] if steps and steps[-1]['stage'] == 'final' else []
    notes = issue_notes(run)
    for note in notes:
        note['cited_by'] = [{'id': item['id'], 'number': number} for number, item in enumerate(final, 1)
                            if any(said_on.get(target) == note['id'] for target in item.get('target_ids', []))]
    return notes


def current_issue(run):
    steps = numbered_steps(run.steps)
    issues = numbered_issues(steps + added_issues(run))
    if not issues:
        return None
    if steps[-1]['stage'] in ('close', 'final'):
        return {'ended': True}
    pending, said = pending_issue(steps + added_issues(run))
    if pending:
        # The user may move on once the issue has had enough statements; the last issue then ends the debate.
        # A played-back demo run cannot be skipped, so it shows no skip bar.
        return {**issues[pending['id']], 'can_skip': said >= MIN_BEFORE_SKIP and next_stage(run.steps) == 'debate' and not run.demo,
                'remaining': 0 if run.demo else max(MIN_BEFORE_SKIP - said, 0), 'is_last': pending['id'] == list(issues)[-1]}
    debate = [step for step in steps if step['stage'] == 'debate' and 'moderator' in step]
    return issues[issue_of(debate[-1])] if debate else None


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
            item['sources'] = resolved(item, known)
    return steps


def reference(run, steps, target):
    # Name the linked speaker so several links on one message tell apart; an issue card or note has no speaker.
    if target.startswith('note-'):
        return {'id': target, 'page': 'review', 'note': True}  # An added note's card sits under the debate.
    source = steps[int(target.split('-')[0][1:]) - 1]
    return {'id': target, 'page': phase_of(source['stage']),
            'speaker': speaker_name(run, source['role']) if source['role'] is not None else ''}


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
    avatars = cast_for(run)
    return {'cursor': len(run.steps), 'complete': is_complete(run), 'next_phase': next_phase(run.steps),
            'next_label': next_label, 'next_name': next_name,
            'next_avatar': avatars[next_role] if next_role is not None and next_role < len(avatars) else '',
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


def compare_items(items):
    # Both sides of the comparison show the same fields with no markdown marks, so the layout does not reveal which result is which.
    # No server sources: only PolicyLens has them, so they would give its side away. Page 5 shows them.
    keys = ('issue', 'reason', 'quote', 'phrase', 'my_reading', 'other_role', 'other_reading', 'impact', 'check', 'question', 'uncertainty')
    flat = [{**item.get('citation', {}), **item} for item in items]  # PolicyLens keeps page and quote in its citation.
    return [{'page': item.get('page'), **{key: plain_text(item.get(key, '')).strip() for key in keys}} for item in flat]


def baseline_text(run):
    # Runs compared before the answer was copied into fields still show the answer itself.
    return plain_text(run.baseline)