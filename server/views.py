import json
import logging
import threading
import time
from functools import lru_cache, partial
from pathlib import Path
from django.conf import settings
from django.core.cache import cache
from django.core.files import File
from django.db import close_old_connections, transaction, OperationalError
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _, gettext_noop
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_GET
from .models import ReviewRun, SavedPolicy
from .avatars import cast_for, decorate, sample_cast
from .agents.runner import REPLAY_DELAY, add_note, analyze, advance, baseline, create_run, replay, replay_baseline, skip_issue
from .agents.planning import ORDER, next_phase, role_count
from .agents.progress import progress, baseline_text, compare_items, current_issue, display_steps, evidence, is_complete, issue_cards, issue_notes, new_issues, note_outcomes
from .agents.tools.documents import read_pages
from .integrations.policy_suggest import EXCLUDED_MINISTRIES, newest_youth_policies
from .integrations.transport import dummy_mode

MODEL_ERRORS = (ValueError, KeyError, TypeError, OSError)
HOME_POLICIES = 5  # Cards on the home page; server/background.py saves as many.
CONFLICT = gettext_noop('다른 요청에서 단계가 진행되었습니다. 저장된 상태에서 다시 시작하세요.')
STEP_NUMBER = {'summary': 2, 'discussion': 3, 'review': 4, 'proposal': 5}  # Lights the header pipeline up to this page.
# The user-study demo offers these two documents instead of an upload; a participant reviews each once.
DEMO_DOCS = [
    {'key': 'stipend', 'file': 'stipend.pdf', 'title': gettext_noop('2026년 이공계 연구생활장려금 지원 사업 시행계획'), 'source': gettext_noop('과학기술정보통신부 · 2025.12 · 33쪽')},
    {'key': 'rent', 'file': 'rent.pdf', 'title': gettext_noop('2026년 서울시 청년월세지원 모집 공고'), 'source': gettext_noop('서울특별시 공고 제2026-1440호 · 2026.4.30 · 13쪽')},
]


def demo_template(key, language='ko'):
    # A home page policy the server saved (server/background.py), or a demo document's file; in English the translated copy when there is one.
    saved = SavedPolicy.objects.filter(pk=key).values_list('data', 'data_en').first()
    if saved:
        return saved[1] if language == 'en' and saved[1] else saved[0]
    return shipped_template(key, language)


@lru_cache(maxsize=None)
def shipped_template(key, language):
    # The full runs manage.py build_demo saved, one per role; without the file the demo calls the model live.
    # In English, the copy manage.py translate_demo made of them, when there is one.
    folder = settings.BASE_DIR / 'data' / 'demo'
    path = folder / f'{key}.en.json' if language == 'en' and (folder / f'{key}.en.json').exists() else folder / f'{key}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


def saved_role(run):
    template = demo_template(run.demo, run.language) if run.demo else None
    return template['roles'][run.selected_role] if template and run.selected_role is not None else None


def attempt(run, action):
    try:
        action(run)
    except MODEL_ERRORS as exc:
        run.error = str(exc)
        run.save(update_fields=['error', 'calls'])


# Survey runs a server thread takes to the end, steps and then the comparison answer, so the participant reads while it runs.
# The server is one process (waitress threads), so this set is the whole picture; a run whose thread stopped goes on from the browser.
AHEAD = set()
AHEAD_LOCK = threading.Lock()
AHEAD_TRIES = 3  # Failed calls in a row before the thread leaves the run to the browser's retry.


def run_ahead(pk):
    with AHEAD_LOCK:
        if pk in AHEAD:
            return
        AHEAD.add(pk)
    threading.Thread(target=drive, args=(pk,), daemon=True).start()


def drive(pk):
    failures = 0
    try:
        while failures < AHEAD_TRIES:
            run = ReviewRun.objects.get(pk=pk)
            translation.activate(run.language)
            done = is_complete(run)
            if done and run.baseline:
                break
            with transaction.atomic():
                # The same claims the step and comparison views make, so a browser request never runs the same call twice.
                claim = ReviewRun.objects.filter(pk=pk, baseline='') if done else ReviewRun.objects.filter(pk=pk, steps=run.steps)
                if claim.update(error=''):
                    attempt(run, baseline if done else advance)
            failures = failures + 1 if run.error else 0
    except Exception:
        logging.getLogger(__name__).exception('survey run %s stopped ahead', pk)
    finally:
        with AHEAD_LOCK:
            AHEAD.discard(pk)
        translation.deactivate()
        close_old_connections()


def start_saved(request, title, template, key):
    # A run that plays back a saved one: its analysis now, its steps one by one as the page asks (runner.replay).
    run = new_run(request, title, template['pages'])  # The pages the saved run cited, so its quotes match what is shown.
    run.analysis, run.personas, run.demo = template['analysis'], template['personas'], key
    run.save(update_fields=['analysis', 'personas', 'demo'])
    time.sleep(REPLAY_DELAY)
    return run


def healthz(request):
    # The platform probe may send any Host header, so this must not touch request.get_host() or the DB.
    return JsonResponse({'ok': True})


@require_GET
def latest(request):
    return render(request, 'latest_policies.html', {'policies': home_policies(request.session.get('language')), 'startable': 'demo' not in request.GET})


def latest_policies():
    # Cached so a home visit does not call the briefing API each time; the start check reads the same list.
    key = 'latest_policies:dummy' if dummy_mode() else 'latest_policies'  # Toggling the dummy mode never serves the other list.
    policies = cache.get(key)
    if policies is None:
        policies = newest_youth_policies(k=HOME_POLICIES)
        cache.set(key, policies, 30 * 60)
    return policies


def home_policies(language):
    # Always five cards: the policies the server saved (server/background.py) replay at once, and while fewer than five are
    # saved (a first deploy, a build still running or failed) the newest ones from the briefing fill the rest and run live.
    saved = [{'id': p.id, 'title': (p.title_en if language == 'en' else '') or p.title, 'category': p.category, 'hue': p.hue,
              'approved': p.approved, 'text': p.text} for p in SavedPolicy.objects.defer('data', 'data_en').exclude(category__in=EXCLUDED_MINISTRIES).order_by('rank')]
    if len(saved) >= HOME_POLICIES:
        return saved[:HOME_POLICIES]
    known = {p['id'] for p in saved}
    try:
        live = [{**p, 'approved': p['approved'].date()} for p in latest_policies() if p['id'] not in known]
    except (ValueError, OSError):
        live = []  # The picker is optional; the saved cards still show.
    return sorted(saved + live, key=lambda p: p['approved'], reverse=True)[:HOME_POLICIES]


def home(request):
    if request.GET.get('lang') in ('ko', 'en'):
        request.session['language'] = request.GET['lang']
        return redirect('home')
    error = ''
    if request.method == 'POST':
        try:
            upload = request.FILES.get('document')
            # A picked policy plays back the full run the server saved for it; one not saved yet is fetched again and runs live,
            # so the run stores the source text, not a client copy.
            picked = request.POST.get('policy')
            template = demo_template(picked, request.session.get('language', 'ko')) if picked else None
            policy = next((p for p in latest_policies() if p['id'] == picked), None) if picked and not template else None
            if picked and not template and not policy:
                raise ValueError(_('선택한 정책을 다시 찾지 못했습니다. 목록을 새로 불러와 주세요.'))
            if template:
                run = start_saved(request, template['title'], template, picked)
            else:
                pages = read_pages(None if policy else upload, policy['text'] if policy else request.POST.get('text', ''))
                title = policy['title'] if policy else Path(upload.name).stem.replace('_', ' ') if upload else ''
                run = new_run(request, title, pages)
        except (ValueError, OSError) as exc:
            error = str(exc)
        else:
            if not run.demo:
                attempt(run, analyze)
            return redirect('review', pk=run.pk)
    request.session.pop('demo', None)  # Leaving the demo: the header and the last page link back here again.
    return render(request, 'home.html', {'error': error, 'cast': sample_cast(), 'step_number': 1})


def new_run(request, title, pages):
    if not request.session.session_key:
        request.session.create()
    return create_run(request.session.session_key, title, pages, request.session.get('language', 'ko'))


def demo(request):
    if request.GET.get('lang') in ('ko', 'en'):
        request.session['language'] = request.GET['lang']
        return redirect('demo')
    error = ''
    if request.method == 'POST':
        doc = next((doc for doc in DEMO_DOCS if doc['key'] == request.POST.get('sample')), None)
        try:
            if not doc:
                raise ValueError(_('문서를 다시 골라 주세요.'))
            template = demo_template(doc['key'], request.session.get('language', 'ko'))
            if template:
                run = start_saved(request, _(doc['title']), template, doc['key'])
            else:
                with open(settings.BASE_DIR / 'data' / 'demo' / doc['file'], 'rb') as file:
                    run = new_run(request, _(doc['title']), read_pages(File(file, doc['file']), ''))
        except (ValueError, OSError) as exc:
            error = str(exc)
        else:
            request.session['demo_runs'] = {**request.session.get('demo_runs', {}), doc['key']: run.pk}
            if not run.demo:
                attempt(run, analyze)
            return redirect('review', pk=run.pk)
    request.session['demo'] = True
    started = request.session.get('demo_runs', {})
    finished = {run.pk for run in ReviewRun.objects.filter(pk__in=started.values(), owner=request.session.session_key or '') if is_complete(run)}
    docs = [{**doc, 'title': _(doc['title']), 'source': _(doc['source']), 'done': started.get(doc['key']) in finished} for doc in DEMO_DOCS]
    return render(request, 'demo.html', {'error': error, 'docs': docs, 'demo': True, 'cast': sample_cast(), 'step_number': 1})

def in_survey(request):
    # A participant mid-survey (server/survey.py) rates the results there, so the review and compare pages send them back to it.
    return request.session.get('survey', {}).get('stage') not in (None, 'done')

def owned(request, pk):
    run = get_object_or_404(ReviewRun, pk=pk, owner=request.session.session_key or '')
    translation.activate(run.language)
    return run

def review(request, pk):
    run = owned(request, pk)
    return review_page(request, run)

def review_page(request, run, error='', status=200):
    current = next_phase(run.steps)
    default_page = current or 'proposal'
    page = request.GET.get('page', default_page)
    if page not in ('summary',) + ORDER[:-1]:
        page = default_page
    if run.selected_role is None:
        page = 'summary'
    steps = display_steps(run)
    issues = issue_cards(run, steps)
    avatars = cast_for(run)
    decorate(run, avatars, steps, issues)
    reached = ORDER.index(current)
    context = {
        'phase': page, 'step_number': STEP_NUMBER[page],
        'phase_done': page == 'summary' or ORDER.index(page) < reached, 'phase_ready': page == 'summary' or ORDER.index(page) <= reached,
        'display_steps': steps, 'issues': issues, 'current': current_issue(run), 'new_issues': new_issues(steps), 'notes': issue_notes(run),
        'evidence': evidence(run), 'note_outcomes': note_outcomes(run) if page == 'proposal' and is_complete(run) else [],
        'form_error': error, 'run': run, 'complete': is_complete(run),
        'final': run.steps[-1]['result'] if is_complete(run) else None,
        'cast': [{**role, 'avatar': avatar} for role, avatar in zip(run.analysis.get('roles', []), avatars)],
        'my_avatar': avatars[run.selected_role] if run.selected_role is not None else '',
        'starting': request.GET.get('start') == '1',  # Just picked a role: the issue step starts at once, so its wait screen shows from the first paint.
        'selected': run.analysis['roles'][run.selected_role]['name'] if run.selected_role is not None else '',
        'demo': request.session.get('demo', False), 'survey': in_survey(request),
    }
    return render(request, 'review.html', context, status=status)


@require_POST
def select(request, pk):
    run = owned(request, pk)
    if run.selected_role is not None:
        return redirect('review', pk=pk)
    role = request.POST.get('role')
    if role not in map(str, range(role_count(run))):
        return review_page(request, run, _('자신의 입장을 선택해 주세요.'), status=400)
    personas, index = run.personas, int(role)
    # The user's optional answers to the analysis step's questions for this role join its persona; a demo replays saved results, so it takes none.
    questions = [] if run.demo else run.analysis['roles'][index].get('questions', [])
    answers = [{'question': question, 'answer': request.POST.get(f'answer-{index}-{number}', '').strip()[:500]} for number, question in enumerate(questions)]
    answers = [answer for answer in answers if answer['answer']]
    if answers and index < len(personas) and personas[index]:
        personas = [*personas]
        personas[index] = {**personas[index], 'user_answers': answers}
    ReviewRun.objects.filter(pk=run.pk, selected_role=None).update(selected_role=index, personas=personas)
    if in_survey(request):
        run_ahead(run.pk)
    return redirect(reverse('review', args=[pk]) + '?start=1')

def step_response(request, run, status=200, message=''):
    if request.get_preferred_type(['text/html', 'application/json']) == 'application/json':
        data = progress(run)
        data['message'] = message
        steps = display_steps(run)
        issues = issue_cards(run, steps)
        decorate(run, cast_for(run), steps, issues)
        data['steps_html'] = render_to_string('review_steps.html', {'display_steps': steps, 'all_steps': True})
        data['issues_html'] = render_to_string('issue_cards.html', {'issues': issues})
        current = current_issue(run)
        data['current_issue_html'] = render_to_string('current_issue.html', {'current': current})
        data['skip_html'] = render_to_string('skip_bar.html', {'current': current})
        data['new_issues_html'] = render_to_string('new_issues.html', {'new_issues': new_issues(steps), 'notes': issue_notes(run)})
        response = JsonResponse(data, status=status)
        response['Cache-Control'] = 'no-store'
        return response
    return redirect('review', pk=run.pk)


@require_GET
def status(request, pk):
    return step_response(request, owned(request, pk))


@require_POST
def step(request, pk):
    run = owned(request, pk)
    if run.selected_role is None:
        return step_response(request, run, 400, _('먼저 자신의 입장을 선택하세요.'))
    if is_complete(run):
        return step_response(request, run)
    if run.pk in AHEAD:  # The server is already running it; the page waits and reads the status.
        return step_response(request, run, 409, _(CONFLICT))
    if request.POST.get('cursor') != str(len(run.steps)):
        return step_response(request, run, 409, _(CONFLICT))
    try:
        with transaction.atomic():
            # Claim the observed snapshot with a write before calling the provider.
            claimed = ReviewRun.objects.filter(pk=run.pk, steps=run.steps).update(error='')
            if claimed:
                saved = saved_role(run)
                attempt(run, partial(replay, saved=saved) if saved else advance)
        if not claimed:
            run.refresh_from_db()
            return step_response(request, run, 409, _(CONFLICT))
    except OperationalError:
        return step_response(request, run, 503, _('서버가 다른 작업을 저장 중입니다. 잠시 후 다시 시작하세요.'))
    return step_response(request, run, 502 if run.error else 200)


@require_POST
def skip(request, pk):
    run = owned(request, pk)
    if request.POST.get('cursor') != str(len(run.steps)):
        return step_response(request, run, 409, _(CONFLICT))
    try:
        with transaction.atomic():
            # The same snapshot claim as a step, so a skip never lands between a step's read and its save.
            if not ReviewRun.objects.filter(pk=run.pk, steps=run.steps).update(error=''):
                run.refresh_from_db()
                return step_response(request, run, 409, _(CONFLICT))
            skip_issue(run)
    except ValueError as exc:
        return step_response(request, run, 400, str(exc))
    return step_response(request, run)


@require_POST
def debate_note(request, pk, note):
    run = owned(request, pk)
    if request.POST.get('cursor') != str(len(run.steps)):
        return step_response(request, run, 409, _(CONFLICT))
    try:
        with transaction.atomic():
            # The same snapshot claim as a skip, so a note never joins after the step that closes the debate has read the issues.
            if not ReviewRun.objects.filter(pk=run.pk, steps=run.steps).update(error=''):
                run.refresh_from_db()
                return step_response(request, run, 409, _(CONFLICT))
            add_note(run, note)
    except ValueError as exc:
        return step_response(request, run, 400, str(exc))
    return step_response(request, run)


@require_POST
def retry_analysis(request, pk):
    with transaction.atomic():
        run = owned(request, pk)
        if ReviewRun.objects.filter(pk=run.pk, analysis={}).update(error=''):
            attempt(run, analyze)
    return redirect('review', pk=pk)


def compare_results(run):
    # Result A and result B, one of them PolicyLens by the run's coin flip; empty until the comparison answer exists.
    if not run.baseline:
        return []
    label = run.evaluation['pipeline']
    return sorted([{'label': label, 'source': 'PolicyLens', 'items': compare_items(run.steps[-1]['result']['items'])},
                   {'label': 'B' if label == 'A' else 'A', 'source': _('단일 프롬프트'), 'items': compare_items(run.baseline_items),
                    'text': '' if run.baseline_items else baseline_text(run)}],
                  key=lambda result: result['label'])


def compare_page(request, run, error='', status=200):
    results = compare_results(run)
    return render(request, 'compare.html', {'run': run, 'results': results, 'form_error': error, 'count': len(run.steps[-1]['result']['items']),
                  'rows': max([len(result['items']) for result in results] + [0]) + 1,
                  'rated': 'preferred' in run.evaluation, 'step_number': 6, 'demo': request.session.get('demo', False), 'survey': in_survey(request),
                  'my_avatar': cast_for(run)[run.selected_role] if run.selected_role is not None else '',
                  'selected': run.analysis['roles'][run.selected_role]['name'] if run.selected_role is not None else ''}, status=status)


@require_GET
def compare(request, pk):
    run = owned(request, pk)
    if not is_complete(run):
        return redirect('review', pk=pk)
    return compare_page(request, run)


@require_POST
def compare_run(request, pk):
    with transaction.atomic():
        run = owned(request, pk)
        if run.pk not in AHEAD and is_complete(run) and ReviewRun.objects.filter(pk=run.pk, baseline='').update(error=''):
            saved = saved_role(run)
            attempt(run, partial(replay_baseline, saved=saved) if saved and saved.get('baseline') else baseline)
    return redirect('compare', pk=pk)


@require_POST
def compare_rate(request, pk):
    run = owned(request, pk)
    preferred = request.POST.get('preferred')
    if not run.baseline or preferred not in ('A', 'B', '비슷함'):
        return compare_page(request, run, _('더 도움이 된 결과를 선택해 주세요.'), status=400)
    if 'preferred' not in run.evaluation:
        run.evaluation = {**run.evaluation, 'preferred': preferred, 'note': request.POST.get('note', '').strip()[:2000]}
        run.save(update_fields=['evaluation'])
    return redirect('compare', pk=pk)
