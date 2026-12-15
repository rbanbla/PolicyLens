import json
import random
import time
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext
from .schemas import ANALYSIS, BASELINE_ITEMS, MODERATOR, PRIORITY_ORDER, SOURCE_STAGES, report
from .planning import MIN_BEFORE_SKIP, last_speaker, next_stage, phase_of, role_count
from .memory.context import all_issues, assigned_claim, history, issue_of, numbered_steps, opener, pending_issue, reference_ids, spoken_roles
from .tools.documents import align_citations, flagged_lines, numbered_pages
from .tools import embedding
from .tools.personas import anonymized
from .tools.notes import TOOLS as NOTE_TOOLS, note_issue
from .tools.sources import related
from .validation import align_phrases, keep_found_clauses, validate_moderator, validate_positions, validate_shape, validate_roles, validate_report
from ..integrations import transport
from ..models import IssueNote, ReviewRun, Source

MAX_TOOL_ROUNDS = 3
REPLAY_DELAY = 0.5  # Seconds a played-back run waits before a page change (its start, or a step shown behind a wait screen), so it does not look instant.
CHAT_DELAY = 2.65  # Seconds before a saved debate step; with the page's own 0.35 s pause its first message comes 3 s after the last (review.js spaces the rest).
# 2026-11-30 trial: low cut a statement from 5.7s to 3.7s and statements still answered each other; the moderator lost track below the default.
REASONING = {'debate': 'low'}

def create_run(owner, title, pages, language='ko'):
    _, model = transport.configuration()
    return ReviewRun.objects.create(
        # PostgreSQL cannot store NUL, which PDF text sometimes carries; clean() already ignores it in quotes.
        owner=owner, title=title.strip()[:200] or gettext('정책 검토'), pages=[page.replace('\x00', '') for page in pages], language=language,
        model=model, provider=transport.identity(),
        prompts={p.stem: p.read_text(encoding='utf-8') for p in (settings.BASE_DIR / 'prompts').glob('*.md')})

def ready_key(run):
    key, _ = transport.configuration()
    if not key or not run.model:
        raise ValueError(gettext('모델 API 키와 모델 이름을 .env에 설정하세요.'))
    if run.provider != transport.identity():
        raise ValueError(gettext('모델 제공자 설정이 변경되었습니다. 새 검토를 시작하세요.'))
    return key

def output_text(response):
    if response.get('status') != 'completed':
        raise ValueError(gettext('모델 응답이 완료되지 않았습니다. 다시 시도하세요.'))
    return ''.join(p['text'] for item in response['output'] if item.get('type') == 'message' for p in item.get('content', []) if p.get('type') == 'output_text')

def call_model(run, stage, payload, key, purpose='model', role=None):
    index = len(run.steps) if stage not in ('analysis', 'baseline') else None
    for attempt in (1, 2):
        started = time.monotonic()
        entry = {'stage': stage, 'step_index': index, 'role': role, 'purpose': purpose, 'attempt': attempt}
        if purpose == 'repair':  # Why the first answer was rejected, so repairs can be counted by cause.
            entry['reason'] = json.loads(payload['input']).get('validation_error', '')[:200]
        try:
            response = transport.call(payload, key)
        except Exception as exc:
            entry['error'] = type(exc).__name__
            if attempt == 2 or not isinstance(exc, TimeoutError):
                raise
        else:
            usage = response.get('usage') or {}
            entry.update(tokens=usage.get('total_tokens'),
                         input_tokens=usage.get('input_tokens', usage.get('prompt_tokens')),
                         output_tokens=usage.get('output_tokens', usage.get('completion_tokens')),
                         # How much of the input the model server answered from its prompt cache.
                         cached_tokens=(usage.get('input_tokens_details') or usage.get('prompt_tokens_details') or {}).get('cached_tokens'))
            return response
        finally:
            elapsed = time.monotonic() - started
            entry.update(seconds=round(elapsed, 1), elapsed_ms=round(elapsed * 1000, 2))
            run.calls.append(entry)

def agent_loop(run, stage, payload, key, tools, handle, role=None):
    # The model picks what to call and when to stop; the server runs the tools and caps the rounds.
    conversation = [{'role': 'user', 'content': payload['input']}]
    for round_number in range(MAX_TOOL_ROUNDS):
        response = call_model(run, stage, {**payload, 'input': conversation, 'tools': tools}, key, 'model' if round_number == 0 else 'tool_followup', role)
        calls = [item for item in response.get('output', []) if item.get('type') == 'function_call']
        if not calls:
            return output_text(response)
        conversation += calls + [{'type': 'function_call_output', 'call_id': call['call_id'], 'output': handle(call)} for call in calls]
    return output_text(call_model(run, stage, {**payload, 'input': conversation, 'tools': tools, 'tool_choice': 'none'}, key, 'tool_followup', role))

def generate(run, stage, data, schema, check, evidence=False, role=None, notes=None):
    key = ready_key(run)
    body = json.dumps(data, ensure_ascii=False)
    instructions = [run.prompts['common'], run.prompts[stage]] + ([run.prompts['references']] if stage not in ('analysis', 'moderator') else []) + ([run.prompts['evidence']] if evidence else []) + ([run.prompts['lang_en']] if run.language == 'en' else [])
    payload = {'model': run.model, 'store': False, 'instructions': '\n'.join(instructions), 'input': body, 'max_output_tokens': 6000, 'text': {'format': {'type': 'json_schema', 'name': 'review', 'strict': True, 'schema': schema}}}
    if stage in REASONING:
        payload['reasoning'] = {'effort': REASONING[stage]}
    # Only the moderator has a tool, to note new issues; the server hands evidence to the others itself.
    tools, handle = (NOTE_TOOLS, lambda call: note_issue(run.pages, notes, call)) if notes is not None else (None, None)
    for retry in (True, False):
        text = agent_loop(run, stage, payload, key, tools, handle, role) if tools else output_text(call_model(run, stage, payload, key, 'model' if retry else 'repair', role))
        try:
            output = json.loads(text)
            validate_shape(output, schema)
            align_citations(run.pages, [entry['citation'] for entry in output.get('roles', output.get('items', []))])
            check(output)
            return output
        except ValueError as exc:
            if not retry:
                raise
            # One repair round: the server's validation result goes back to the model as data.
            payload = {**payload, 'input': json.dumps({**data, 'rejected_output': text, 'validation_error': str(exc)}, ensure_ascii=False)}
            tools = None

def analyze(run):
    result = generate(run, 'analysis', {'pages': numbered_pages(run.pages)}, ANALYSIS, lambda output: validate_roles(run.pages, output))
    if result['status'] == 'insufficient':
        raise ValueError(gettext('이해가 다른 역할을 둘 이상 찾지 못했습니다. ') + result['selection_note'])
    run.analysis = result
    run.personas = [role['persona'] for role in result['roles']]
    run.save(update_fields=['analysis', 'personas', 'calls'])

def uses_sources(run, stage):
    # A run keeps the prompts it started with, so older runs stay on the document alone.
    return stage in SOURCE_STAGES and 'evidence' in run.prompts and Source.objects.exists()

def role_card(run, role):
    # The persona is a person the model invented to stand in for the role; the role itself still comes from the document.
    persona = run.personas[role] if role < len(run.personas) else None
    if persona and 'uuid' in persona:  # Older runs hold a dataset person; those saved before names were deleted still never send one.
        persona = anonymized(dict(persona))
    return {**run.analysis['roles'][role], 'persona': persona}

def stage_input(run, stage, role, context, targets):
    # The speaking role gets only its own card and never learns the user's choice; the issues step, the moderator and the final step are told it.
    data = {'pages': numbered_pages(run.pages), 'history': context, 'allowed_target_ids': targets}
    if role is None:
        data['roles'] = [{'index': index, **role_card(run, index)} for index in range(role_count(run))]
    else:
        data['acting_role'] = role_card(run, role)
    if stage == 'final':
        data['user_role'] = role_card(run, run.selected_role)
        data['noted_issues'] = noted(run)
    return data

def for_model(evidence):
    return [{'id': e['id'], 'kind': e['kind'], 'title': e['title'], 'issuer': e['issuer'], 'date': e['published_on'] or e['version'], 'excerpt': e['excerpt'],
             **({'edition': 'other_round'} if e.get('edition') else {})} for e in evidence]  # Evidence saved before the flag has none.

def with_evidence(data, key, evidence):
    # Evidence sits right after the document, so every turn on one issue opens with the same text and the model server can cache it.
    return {'pages': data['pages'], key: for_model(evidence), **data}

def issue_evidence(run, issue):
    # Looked up once, when the issue is first debated; every later statement on it reads the list saved with that first one.
    debated = [step for step in run.steps if step['stage'] == 'debate']
    saved = next((step['evidence'] for step in debated if 'evidence' in step and issue_of(step) == issue['id']), None)
    if saved is not None:
        return saved, None
    terms = issue.get('search_terms', [])  # A note from before the note tool asked for terms has none: only vector search, from its sentence and quote, finds its evidence.
    started = time.monotonic()
    mode = 'words+vector' if embedding.enabled() and embedding.loaded() else 'lexical'  # The same test related() makes.
    # The clause's own words find sources on the same programme better than the issue sentence alone.
    query = f"{issue['issue']} {issue.get('citation', {}).get('quote', '')}".strip()
    found = related(run.pages, terms, run.as_of, 1 + sum(len(step.get('evidence', [])) for step in debated), issue=query)
    return found, {'terms': terms, 'found': len(found), 'elapsed_ms': round((time.monotonic() - started) * 1000, 2), 'mode': mode}

def cited_evidence(run):
    # The final step reads only what the debate cited, each page once though several issues found it, which keeps its input short.
    known = {e['id']: e for step in run.steps if step['stage'] == 'debate' for e in step.get('evidence', [])}
    cited = [known[ref['id']] for step in run.steps if step['stage'] == 'debate' for item in step['result']['items']
             for ref in item.get('evidence', []) if ref['id'] in known]
    pages = {}
    for e in cited:
        pages.setdefault((e['source_id'], e['page']), e)
    return list(pages.values())

def save_step(run, step):
    run.steps = numbered_steps(run.steps + [step])
    run.error = ''
    run.save(update_fields=['steps', 'error', 'calls'])

def advance(run):
    stage = next_stage(run.steps)
    if stage == 'debate':
        return debate(run)
    context = history(run, stage)
    targets = reference_ids(context, stage, None)
    data = stage_input(run, stage, None, context, targets)
    if stage == 'issues':
        data['flagged_lines'] = flagged_lines(run.pages)  # The server's own scan, so clauses in notes and tables are not skimmed past.
        data['user_role'] = role_card(run, run.selected_role)  # The debate exists to show the user what to watch for.
    evidence = uses_sources(run, stage)
    cited = cited_evidence(run) if evidence else []
    if evidence:
        data = with_evidence(data, 'evidence', cited)
    def check(output):
        validate_report(run.pages, output, stage, targets)
        if stage == 'issues':
            validate_positions(output, role_count(run))
            keep_found_clauses(run.pages, output)
        if stage == 'final':
            align_phrases(output)
    others = [role['name'] for index, role in enumerate(run.analysis['roles']) if index != run.selected_role]
    result = generate(run, stage, data, report(stage, others, [e['id'] for e in cited]), check, evidence)
    result['items'].sort(key=lambda item: PRIORITY_ORDER.index(item['priority']))
    save_step(run, {'stage': stage, 'role': None, 'result': result, **({'evidence': cited} if evidence else {})})

def noted(run):
    return [{'issue': note.issue, 'reason': note.reason, 'citation': {'page': note.page, 'quote': note.quote}, 'added': note.added_at is not None}
            for note in run.notes.order_by('pk')]

def save_notes(run, notes, number):
    IssueNote.objects.bulk_create([IssueNote(run=run, step=number, during=note['during'], issue=note['issue'], reason=note['reason'],
                                             page=note['citation']['page'], quote=note['citation']['quote'], search_terms=note['search_terms']) for note in notes])

def moderate(run, context, issue, notes):
    count = role_count(run)
    last = last_speaker(run.steps)
    spoken = spoken_roles(context, issue['id'])
    data = {'pages': numbered_pages(run.pages), 'roles': [{'index': index, **role_card(run, index)} for index in range(count)],
            'history': context, 'issues': all_issues(context), 'current_issue_id': issue['id'], 'spoken_roles': spoken,
            'last_speaker': last, 'noted_issues': list(notes), 'user_role_index': run.selected_role}
    low = issue.get('low_relevance', [])
    statements = {step['result']['items'][0]['id']: step['role'] for step in context
                  if step['stage'] == 'debate' and 'moderator' in step and issue_of(step) == issue['id']}
    return generate(run, 'moderator', data, MODERATOR,
                    lambda output: validate_moderator(run.pages, output, count, last, low, spoken, statements), notes=notes)

def debate(run):
    context = history(run, 'debate')
    issue, said = pending_issue(context)
    if issue is None:
        return save_step(run, {'stage': 'close', 'role': None, 'result': {'summary': gettext('모든 쟁점의 토론을 마쳤어요.'), 'items': []}})
    notes = []
    if said:
        known = noted(run)
        notes = known[:]  # The tool skips clauses already noted; only the ones added now are saved.
        output = moderate(run, context, issue, notes)
        notes = [{**note, 'during': issue['id']} for note in notes[len(known):]]
        if output['close']:
            # The moderator saw nothing new left to say on this issue.
            save_step(run, {'stage': 'issue_close', 'role': None, 'result': {'summary': output['summary'], 'items': []},
                            'moderator': {'summary': output['summary'], 'closed': issue['id'], 'question': output['question'], 'by': 'moderator'}})
            return save_notes(run, notes, len(run.steps))
        decision = {'summary': output['summary'], 'next': [{'speaker': output['speaker'], 'issue_id': issue['id'], 'question': output['question'],
                                                            'shifted_by': output['shifted_by']}]}
    else:
        # The user's role opens every issue it is part of; the moderator picks who speaks after it.
        decision = {'summary': '', 'next': [{'speaker': opener(issue, run.selected_role, role_count(run)), 'issue_id': issue['id'], 'question': ''}]}
    turn = decision['next'][0]
    role = turn['speaker']
    targets = reference_ids(context, 'debate', role)
    data = stage_input(run, 'debate', role, context, targets)
    data['assigned_claims'] = [assigned_claim(context, turn['issue_id'], role)]
    data['moderator_question'] = turn['question']
    required = [target for target in data['assigned_claims'][0].values() if target]
    evidence = uses_sources(run, 'debate')
    found, search = issue_evidence(run, issue) if evidence else ([], None)
    if evidence:
        data = with_evidence(data, 'issue_evidence', found)
    def check(output):
        # The server assigned the issue and the claims to answer, so it links any the model left out instead of failing the turn.
        for item in output['items']:
            item['target_ids'] = list(dict.fromkeys(required + item['target_ids']))
        validate_report(run.pages, output, 'debate', targets)
    result = generate(run, 'debate', data, report('debate', evidence_ids=[e['id'] for e in found]), check, evidence, role)
    save_step(run, {'stage': 'debate', 'role': role, 'result': result, 'moderator': decision, **({'evidence': found, 'search': search} if search else {})})
    save_notes(run, notes, len(run.steps))

def replay(run, saved):
    # A demo run plays back the steps a full run of the same document and role saved ahead (manage.py build_demo).
    number = len(run.steps) + 1
    step = saved['steps'][number - 1]
    time.sleep(CHAT_DELAY if phase_of(step['stage']) == 'review' else REPLAY_DELAY)
    save_step(run, step)
    save_notes(run, [note for note in saved['notes'] if note['step'] == number], number)

def replay_baseline(run, saved):
    # Answers saved before the count was asked for may list more items; the comparison keeps as many as PolicyLens gave.
    run.baseline, run.baseline_items = saved['baseline'], saved['baseline_items'][:len(run.steps[-1]['result']['items'])]
    run.evaluation = {'pipeline': random.choice('AB')}
    run.error = ''
    run.save(update_fields=['baseline', 'baseline_items', 'evaluation', 'error'])

def fixed(run):
    # A played-back run only has the saved debate, so the user cannot change its course.
    if run.demo:
        raise ValueError(gettext('미리 만든 데모 토론은 쟁점을 넘기거나 메모를 더할 수 없어요.'))

def skip_issue(run):
    # The user ends the current issue without a model call, once it has had enough statements to judge.
    fixed(run)
    issue, said = pending_issue(history(run, 'debate')) if next_stage(run.steps) == 'debate' else (None, 0)
    if issue is None or said < MIN_BEFORE_SKIP:
        raise ValueError(gettext('발언이 %(n)s개 이상 나온 쟁점만 넘길 수 있어요.') % {'n': MIN_BEFORE_SKIP})
    summary = gettext('사용자가 충분하다고 보고 다음 쟁점으로 넘겼어요.')
    save_step(run, {'stage': 'issue_close', 'role': None, 'result': {'summary': summary, 'items': []},
                    'moderator': {'summary': summary, 'closed': issue['id'], 'by': 'user'}})

def add_note(run, pk):
    # The user picks a note to debate after the issues picked up front; the closing step settles what was debated, so only before it.
    fixed(run)
    if next_stage(run.steps) != 'debate' or not run.notes.filter(pk=pk, added_at__isnull=True).update(added_at=timezone.now()):
        raise ValueError(gettext('토론이 끝났거나 이미 추가한 메모예요.'))

def baseline(run):
    # The comparison arm: same model and document, the question a user would type, answered in one call into the same caution fields.
    # No roles, debate, sources, quote checks or repair: only the shape is checked, so both sides of the comparison show the same fields.
    # It is asked for as many items as PolicyLens gave, so the two sides are compared item for item, not by length.
    # What the user told about themself goes in too, so both sides answer the same person.
    role, count = run.analysis['roles'][run.selected_role]['name'], len(run.steps[-1]['result']['items'])
    persona = run.personas[run.selected_role] if run.selected_role < len(run.personas) else None
    me = persona.get('user_answers') if persona else None
    payload = {'model': run.model, 'store': False, 'instructions': run.prompts['baseline_en' if run.language == 'en' else 'baseline'].replace('{role}', role).replace('{count}', str(count)),
               'input': json.dumps({'pages': numbered_pages(run.pages), **({'me': me} if me else {})}, ensure_ascii=False), 'max_output_tokens': 6000,
               'text': {'format': {'type': 'json_schema', 'name': 'baseline', 'strict': True, 'schema': BASELINE_ITEMS}}}
    text = output_text(call_model(run, 'baseline', payload, ready_key(run))).strip()
    output = json.loads(text) if text else {'items': []}
    validate_shape(output, BASELINE_ITEMS)
    if not output['items']:
        raise ValueError(gettext('모델 응답이 비어 있습니다. 다시 시도하세요.'))
    if len(output['items']) < count:
        raise ValueError(gettext('단일 프롬프트가 주의할 조항을 %(count)s개보다 적게 골랐어요. 다시 시도하세요.') % {'count': count})
    run.baseline, run.baseline_items = text, output['items'][:count]  # Items come in order of importance, so extra ones are the least important.
    run.evaluation = {'pipeline': random.choice('AB')}
    run.error = ''
    run.save(update_fields=['baseline', 'baseline_items', 'evaluation', 'error', 'calls'])
