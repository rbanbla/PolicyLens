import csv
import datetime
import json
import random
import re
import secrets
from django.conf import settings
from django.core.files import File
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext, gettext_noop as _  # _ only marks the Korean texts for makemessages.
from .models import ReviewRun, SurveyResponse
from .agents.progress import is_complete
from .agents.runner import analyze
from .agents.tools.documents import read_pages
from .integrations.transport import setting
from .views import AHEAD, attempt, compare_results, new_run, run_ahead

# The user-study survey: each participant gets both survey documents in a random order and, for each, answers the pre-survey,
# goes through a live review (the role questions on page 2 shape it), then rates result A, then result B, then picks between them.
# The state lives in the session and is saved to SurveyResponse after every page.
# The analysis of each document (summary, roles, personas, role questions) is made once by manage.py build_survey, so the review
# starts without a model call; from the role pick on, the server runs the rest and the comparison answer while the participant reads.
SURVEY_FOLDER = settings.BASE_DIR / 'data' / 'survey'
SURVEY_DOCS = [
    {'key': 'savings', 'file': 'savings.pdf', 'title': _('2026년 희망두배 청년통장 신규 참여자 모집 공고'), 'source': _('서울특별시 공고 제2026-1601호 · 2026.5.26 · 8쪽')},
    {'key': 'rent', 'file': 'rent.pdf', 'title': _('2026년 서울시 청년월세지원 모집 공고'), 'source': _('서울특별시 공고 제2026-1440호 · 2026.4.30 · 13쪽')},
]

# Every text below is stored in Korean, so answers and the CSV stay the same in both languages; the page shows them through gettext.
# A short plain summary of each demo document, shown before the participant rates how well they knew the policy.
SUMMARIES = {
    'savings': [_('서울에 사는 일하는 청년이 월 15만 원을 2년 또는 3년 저축하면, 서울시가 같은 금액을 더해 적립해 주는 사업이에요.'),
                _('만 18~34세이고 최근 1년간 3개월 이상 일했으며, 본인 근로소득이 월 평균 255만 원 이하여야 해요.'),
                _('부모(기혼이면 배우자)의 소득과 재산 기준이 있고, 자격을 갖춰도 재산·소득·근로기간 등을 점수로 매겨 10,000명을 뽑아요.'),
                _('약정 기간 동안 서울에 살면서 기간의 절반 이상 일해야 하고, 비슷한 자산형성 지원을 받은 적이 있으면 참여할 수 없어요.')],
    'rent': [_('서울에 사는 청년의 월세 부담을 줄이기 위해 월세 일부를 지원하는 사업이에요.'),
             _('만 19~39세 청년이 대상이며, 월 최대 20만 원을 최대 12개월 동안 받을 수 있어요.'),
             _('소득·재산·임차 조건을 충족한 신청자 가운데 전산 추첨으로 모두 15,000명을 선정해요.'),
             _('온라인으로 서류를 내야 하고, 주택을 가지고 있거나 과거에 비슷한 지원을 받았다면 신청이 제한될 수 있어요.')],
}
SURVEY_STAGES = ('common', 'pre', 'experience', 'post_a', 'post_b', 'post_final', 'ui')  # The pages between consent and the closing page, which show progress and a restart.
ROUND_STAGES = SURVEY_STAGES[1:-1]  # The pages about one policy; 'ui' comes once, after both.
AGREE = [_('전혀 그렇지 않다'), _('그렇지 않다'), _('보통이다'), _('그렇다'), _('매우 그렇다')]
NONE_OPTIONS = [_('특별한 어려움이 없었다'), _('알아보거나 신청을 검토한 적이 없다')]
PRE_COMMON = [
    {'id': '1-1', 'kind': 'one', 'text': _('평소 본인이 이용할 수 있는 청년지원정책에 대해 얼마나 알고 있습니까?'),
     'options': [_('전혀 모른다'), _('거의 모른다'), _('어느 정도 알고 있다'), _('잘 알고 있다'), _('매우 잘 알고 있다')]},
    {'id': '1-2', 'kind': 'one', 'text': _('최근 6개월 동안 청년정책 공고문이나 안내문을 읽어본 적이 몇 번 정도 있습니까?'),
     'options': [_('0회'), _('1~2회'), _('3~5회'), _('6~10회'), _('11회 이상')]},
    {'id': '1-3', 'kind': 'many', 'max': 2, 'other': True, 'text': _('청년정책을 알아보거나 신청을 고려하면서 어떤 어려움을 겪었습니까?'),
     'hint': _('최대 2개까지 선택해 주세요. 단, ‘특별한 어려움이 없었다’와 ‘알아보거나 신청을 검토한 적이 없다’는 다른 항목과 함께 선택할 수 없습니다.'),
     'options': [_('어떤 청년정책이 있는지 알기 어려웠다'), _('정책 정보를 어디에서 찾아야 할지 몰랐다'), _('문서에 사용된 용어나 설명을 이해하기 어려웠다'),
                 _('내가 지원 대상에 해당하는지 판단하기 어려웠다'), _('필요한 서류나 신청 절차를 파악하기 어려웠다'), _('문서가 길어 읽는 데 부담이 되었다'), *NONE_OPTIONS, _('기타')]},
    {'id': '1-4', 'kind': 'one', 'text': _('청년정책에 신청하거나 지원을 받은 경험이 있습니까?'), 'hint': _('여러 번의 경험이 있다면 가장 최근 경험을 기준으로 응답해 주세요.'),
     'options': [_('신청한 적이 없다'), _('신청하여 지원을 받았다'), _('신청했지만 최종적으로 지원을 받지 못했다'), _('현재 심사 결과나 지급을 기다리고 있다'), _('기억나지 않는다')]},
]
PRE_POLICY = {'id': '1-5', 'kind': 'one', 'text': _('이번 실험에 참여하기 전, 이 정책에 대해 얼마나 알고 있었습니까?'),
              'options': [_('전혀 몰랐다'), _('이름만 들어봤다'), _('어떤 지원을 제공하는지 대략 알고 있었다'), _('주요 지원 조건을 알고 있었다'), _('세부 지원 조건과 신청 절차까지 알고 있었다')]}
POST = [
    {'id': '2-1', 'kind': 'likert', 'text': _('이 결과는 내가 지원 대상인지 확인하는 데 필요한 조건을 이해하는 데 도움이 되었다.')},
    {'id': '2-2', 'kind': 'likert', 'text': _('이 결과는 정책이 내 상황에 미치는 영향을 이해하는 데 도움이 되었다.')},
    # The attention check: which option it asks for and where it sits among the first ratings are drawn per participant and policy.
    {'id': '2-3', 'kind': 'one', 'text': _('이 문항에서는 아래 보기 중 ‘%(n)s번’을 선택해 주세요.'), 'options': [_('1번'), _('2번'), _('3번'), _('4번'), _('5번')]},
    {'id': '2-4', 'kind': 'likert', 'text': _('이 결과는 신청을 검토하기 위해 다음에 무엇을 해야 하는지 파악하는 데 도움이 되었다.')},
    {'id': '2-5', 'kind': 'likert', 'text': _('이 결과는 담당 기관에 추가로 확인해야 할 내용을 파악하는 데 도움이 되었다.')},
    {'id': '2-6', 'kind': 'one', 'text': _('이 정책을 이해하고 신청 여부를 검토하는 데 어느 결과가 더 도움이 되었습니까?'),
     'options': [_('결과 A'), _('결과 B'), _('두 결과가 비슷하다'), _('판단하기 어렵다')]},
    {'id': '2-7', 'kind': 'one', 'other': True, 'text': _('위와 같이 응답한 가장 큰 이유는 무엇입니까?'), 'hint': _('하나만 선택해 주세요.'),
     'options': [_('지원 조건을 이해하기 쉬웠다'), _('내 상황과 관련된 설명이 도움이 되었다'), _('다음에 해야 할 일을 구체적으로 알려주었다'), _('미처 생각하지 못했던 확인사항을 알려주었다'),
                 _('설명이 읽기 편했다'), _('설명에 제시된 근거가 명확했다'), _('두 결과에서 큰 차이를 느끼지 못했다'), _('어느 결과가 더 도움이 되었는지 판단하기 어려웠다'), _('기타')]},
    {'id': '2-8', 'kind': 'text', 'text': _('두 결과를 읽으면서 설명이 부족하다고 느꼈거나 더 알고 싶었던 내용이 있다면 자유롭게 적어 주세요.'),
     'hint': _('선택 응답입니다. 1~2문장으로 작성해 주세요.')},
]

# The post-survey in three pages: result A alone, then result B alone, each rated on the same statements, then the choice between them.
ATTENTION = next(q for q in POST if q['id'] == '2-3')  # Shown among the first ratings, at the place and with the number record['attention'] holds.
POST_B = [q for q in POST if q['kind'] == 'likert']
POST_FINAL = [q for q in POST if q['id'] in ('2-6', '2-7', '2-8')]
RATED_SIDE = {'post_a': 'A', 'post_b': 'B'}
# After both policies, a few questions on PolicyLens itself: the two UMUX-Lite statements, the debate screen, and what got in the way.
# Only PolicyLens has a screen of its own, so these describe the service and are never set against the A/B ratings.
UI = [
    {'id': '3-1', 'kind': 'one', 'text': _('PolicyLens는 내가 정책을 살펴보는 데 필요한 것을 해 주었다.'), 'options': AGREE},
    {'id': '3-2', 'kind': 'one', 'text': _('PolicyLens는 사용하기 쉬웠다.'), 'options': AGREE},
    {'id': '3-3', 'kind': 'one', 'text': _('여러 역할이 서로 다른 입장에서 토론하는 화면은 정책 내용을 이해하는 데 도움이 되었다.'), 'options': AGREE},
    {'id': '3-4', 'kind': 'text', 'text': _('PolicyLens를 쓰면서 불편했던 점이나 바라는 점이 있다면 자유롭게 적어 주세요.'), 'hint': _('선택 응답입니다. 1~2문장으로 작성해 주세요.')},
]


def collect(post, questions, sides='AB'):
    # Reads and checks one page of answers; returns the answers and the ids of questions left unanswered or invalid.
    answers, errors = {}, []
    for q in questions:
        name, options = q['id'], q.get('options', [])
        if q['kind'] == 'likert':
            value = {side: post.get(f'{name}-{side}') for side in sides}
            ok = all(v in ('1', '2', '3', '4', '5') for v in value.values())
            value = {side: int(v) for side, v in value.items()} if ok else value
        elif q['kind'] == 'text':
            value, ok = post.get(name, '').strip()[:1000], True
        else:
            picked = [v for v in post.getlist(name) if v in options]
            if q['kind'] == 'one':
                picked = picked[:1]
            ok = bool(picked) and len(picked) <= q.get('max', 1) and not (len(picked) > 1 and set(picked) & set(NONE_OPTIONS))
            other = post.get(f'{name}-other', '').strip()[:300]
            if '기타' in picked:
                ok = ok and bool(other)
                picked = [f'기타: {other}' if v == '기타' else v for v in picked]
            value = picked[0] if q['kind'] == 'one' and picked else picked
        answers[name] = value
        if not ok:
            errors.append(name)
    return answers, errors


def first_ratings(record):
    # Drawn once, the first time the page is shown, so a page shown again with an error asks the same.
    attention = record.setdefault('attention', {'answer': random.randint(1, 5), 'position': random.randrange(len(POST_B) + 1)})
    questions = [*POST_B]
    questions.insert(attention['position'], {**ATTENTION, 'n': attention['answer']})
    return questions


def form_view(questions, post, errors, sides='AB'):
    # The questions with what the participant already picked, so a page with an error keeps their answers.
    shown = []
    for q in questions:
        name = q['id']
        item = {**q, 'text': gettext(q['text']) % {'n': q['n']} if 'n' in q else gettext(q['text']), 'hint': gettext(q.get('hint', '')) if q.get('hint') else '',
                'choices': [{'value': option, 'label': gettext(option)} for option in q.get('options', [])],
                'error': name in errors, 'chosen': post.getlist(name) if post else [], 'other_text': post.get(f'{name}-other', '') if post else '',
                'value': post.get(name, '') if post else ''}
        if q['kind'] == 'likert':
            item['rows'] = [{'side': side, 'name': f'{name}-{side}', 'chosen': post.get(f'{name}-{side}', '') if post else '',
                             'scale': [{'value': str(n), 'label': gettext(label)} for n, label in enumerate(AGREE, 1)]} for side in sides]
        shown.append(item)
    return shown


def demo_run(request, key):
    pk = request.session.get('demo_runs', {}).get(key)
    return ReviewRun.objects.filter(pk=pk, owner=request.session.session_key or '').first() if pk else None


def start_run(request, doc):
    # A live run of the survey document, starting from the analysis build_survey saved for this language; without it, analysis runs live.
    path = SURVEY_FOLDER / f'{doc["key"]}.{request.session.get("language", "ko")}.json'
    saved = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    if saved:
        pages = saved['pages']  # The pages the saved analysis cited, so its quotes match.
    else:
        with open(SURVEY_FOLDER / doc['file'], 'rb') as file:
            pages = read_pages(File(file, doc['file']), '')
    run = new_run(request, gettext(doc['title']), pages)
    if saved:
        run.analysis, run.personas = saved['analysis'], saved['personas']
        run.save(update_fields=['analysis', 'personas'])
    else:
        attempt(run, analyze)
    request.session['demo_runs'] = {**request.session.get('demo_runs', {}), doc['key']: run.pk}
    return run


def survey(request):
    if request.GET.get('lang') in ('ko', 'en'):
        request.session['language'] = request.GET['lang']
        return redirect('survey')
    state = request.session.get('survey')
    if state and (state.get('stage') not in ('intro', 'thanks', 'done', *SURVEY_STAGES) or not set(state.get('order', [])) <= {doc['key'] for doc in SURVEY_DOCS}):
        state = None  # A session begun under an earlier survey (other documents or pages) starts over instead of failing.
    if request.method == 'POST' and request.POST.get('action') == 'reset':
        request.session.pop('survey', None)
        return redirect('survey')
    if not state:
        state = start(request)  # Saved only once the participant consents.
    if request.method == 'POST' and state['stage'] in ('intro', 'thanks'):
        error = closing(request, state) if state['stage'] == 'thanks' else '' if request.POST.get('consent') == 'yes' else gettext('개인정보 수집·이용에 동의해야 설문에 참여할 수 있어요.')
        if not error:
            if state['stage'] == 'intro':
                state['consented_at'] = timezone.now().isoformat()
                state['language'] = request.session.get('language', 'ko')  # The language the participant started in, for the analysis.
            state['stage'] = 'common' if state['stage'] == 'intro' else 'done'
            request.session['survey'] = state
            save(state)
            return redirect('survey')
        request.session['survey'] = state
        return render(request, 'survey.html', {'state': state, 'form_error': error, 'phone': request.POST.get('phone', ''), 'survey_stages': SURVEY_STAGES, 'demo': True, 'survey': True, 'step_number': 1}, status=400)
    doc = next(doc for doc in SURVEY_DOCS if doc['key'] == state['order'][state['round']]) if state['stage'] in ROUND_STAGES else None
    run = demo_run(request, doc['key']) if doc else None
    if request.method == 'POST' and state['stage'] == 'experience' and request.POST.get('action') == 'start' and not run:
        return redirect('review', pk=start_run(request, doc).pk)
    complete = bool(run and is_complete(run))
    if state['stage'] == 'experience' and complete:
        state['stage'] = 'post_a'
        save(state)
    side = RATED_SIDE.get(state['stage'])
    if side and not run.baseline and run.pk not in AHEAD and (not run.error or request.POST.get('action') == 'retry'):
        run_ahead(run.pk)  # The comparison answer is normally ready by now; if not, the server makes it while the page waits.
    result = next((result for result in compare_results(run) if result['label'] == side), None) if side else None
    questions = {'common': PRE_COMMON, 'pre': [PRE_POLICY], 'post_a': first_ratings(state['rounds'][state['round']]) if doc else [], 'post_b': POST_B,
                 'post_final': POST_FINAL, 'ui': UI}.get(state['stage'], [])
    errors = []
    if request.method == 'POST' and questions and (result or not side):
        answers, errors = collect(request.POST, questions, side or 'AB')
        if not errors:
            record = state['rounds'][state['round']] if state['stage'] in ROUND_STAGES else None
            if state['stage'] == 'common':  # Asked once, before the first policy is shown.
                state['common'] = answers
                state['stage'] = 'pre'
            elif state['stage'] == 'ui':  # Asked once, after both policies.
                state['ui'] = answers
                state['stage'] = 'thanks'
            elif state['stage'] == 'pre':
                record['pre'] = answers
                state['stage'] = 'experience'
            else:
                post = record.setdefault('post', {})
                for key, value in answers.items():  # Each rating page adds its side to the same {'A': …, 'B': …} as before.
                    post[key] = {**post.get(key, {}), **value} if isinstance(value, dict) else value
                record['policylens_label'] = run.evaluation.get('pipeline')  # Which of 결과 A·B the participant saw was PolicyLens.
                record['run'] = run.pk
                if state['stage'] == 'post_final':
                    state['round'] += 1
                    state['stage'] = 'ui' if state['round'] == len(state['order']) else 'pre'
                else:
                    state['stage'] = 'post_b' if state['stage'] == 'post_a' else 'post_final'
            request.session['survey'] = state
            save(state)
            return redirect('survey')
    request.session['survey'] = state
    if doc:
        doc = {**doc, 'title': gettext(doc['title']), 'source': gettext(doc['source'])}
    context = {'state': state, 'doc': doc, 'summary': [gettext(line) for line in SUMMARIES.get(doc['key'], [])] if doc else [], 'run': None, 'survey_run': run, 'survey_stages': SURVEY_STAGES, 'complete': complete, 'demo': True, 'survey': True, 'step_number': 1,
               'side': side, 'result': result, 'preparing': bool(side and not result and run.pk in AHEAD),
               'questions': form_view(questions, request.POST if errors else None, errors, side or 'AB'), 'errors': errors}
    return render(request, 'survey.html', context, status=400 if errors else 200)


def closing(request, state):
    # The optional phone number for the prize; kept in its own column, never in the answers or the session. Returns an error message or ''.
    phone = re.sub(r'[\s-]', '', request.POST.get('phone', ''))
    if phone and not re.fullmatch(r'01\d{8,9}', phone):
        return gettext('휴대전화 번호를 010-1234-5678 형식으로 적어 주세요.')
    if phone and request.POST.get('phone_consent') != 'yes':
        return gettext('경품 지급을 위한 전화번호 수집·이용에 동의해 주세요. 원하지 않으면 번호를 비워 두세요.')
    state['phone_given'] = bool(phone)
    SurveyResponse.objects.filter(participant=state['participant']).update(phone=phone)
    return ''


def save(state):
    SurveyResponse.objects.update_or_create(participant=state['participant'], defaults={'order': state['order'], 'stage': state['stage'], 'data': state})


def researcher(request):
    # The researchers' pages exist only with SURVEY_EXPORT_TOKEN set and given.
    token = setting('SURVEY_EXPORT_TOKEN')
    if not token or not secrets.compare_digest(request.GET.get('token', ''), token):
        raise Http404


def export(request):
    # The researchers' CSV of every response, one row per participant; with since, only the responses started from then.
    researcher(request)
    if request.GET.get('phones') == '1':  # The prize list on its own, so the answers file never carries phone numbers.
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="survey_phones.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow(['participant', 'stage', 'phone'])
        writer.writerows(SurveyResponse.objects.exclude(phone='').order_by('created_at').values_list('participant', 'stage', 'phone'))
        return response
    head = ['participant', 'stage', 'language', 'created_at', 'updated_at', 'consented_at', 'phone_given'] + [q['id'] for q in PRE_COMMON]
    for number in (1, 2):
        head += [f'p{number}_policy', f'p{number}_run', f'p{number}_policylens_label', f'p{number}_1-5', f'p{number}_2-3_expected']
        for q in POST:
            if q['kind'] == 'likert':  # Each score twice: as shown (A·B) and by method, for the paired tests.
                head += [f'p{number}_{q["id"]}_{side}' for side in ('A', 'B', 'policylens', 'llm')]
            else:
                head.append(f'p{number}_{q["id"]}')
    head += [q['id'] for q in UI]
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="survey_responses.csv"'
    response.write('﻿')  # Excel reads the Korean text as UTF-8 only with this mark.
    writer = csv.writer(response)
    writer.writerow(head)
    responses = SurveyResponse.objects.order_by('created_at')
    if parse_datetime(request.GET.get('since', '')):
        responses = responses.filter(created_at__gte=parse_datetime(request.GET['since']))
    for saved in responses:
        data = saved.data
        row = {'participant': saved.participant, 'stage': saved.stage, 'created_at': saved.created_at.isoformat(), 'updated_at': saved.updated_at.isoformat(),
               'language': data.get('language', 'ko'), 'consented_at': data.get('consented_at', ''), 'phone_given': data.get('phone_given', ''),
               **{key: '; '.join(value) if isinstance(value, list) else value for key, value in data.get('common', {}).items()}, **data.get('ui', {})}
        for number, record in enumerate(data.get('rounds', []), 1):
            label = record.get('policylens_label')
            row.update({f'p{number}_policy': record.get('policy'), f'p{number}_run': record.get('run'), f'p{number}_policylens_label': label,
                        f'p{number}_1-5': record.get('pre', {}).get('1-5'),
                        f'p{number}_2-3_expected': f'{record["attention"]["answer"]}번' if 'attention' in record else '3번'})  # Before the draw it always asked for 3.
            for key, value in record.get('post', {}).items():
                if isinstance(value, dict):
                    row.update({f'p{number}_{key}_{side}': score for side, score in value.items()})
                    if label in ('A', 'B'):
                        row[f'p{number}_{key}_policylens'] = value[label]
                        row[f'p{number}_{key}_llm'] = value['B' if label == 'A' else 'A']
                else:
                    row[f'p{number}_{key}'] = value
        writer.writerow([row.get(column, '') for column in head])
    return response


RESULTS_SINCE = '2026-12-07T16:26:00+09:00'  # The last prompt change of the study went out just before; earlier responses ran older rules.
LIKERT = [q for q in POST if q['kind'] == 'likert']
CHOICE_NAMES = {'결과 A': 'A', '결과 B': 'B'}
SHORT_NAMES = {'rent': '청년월세', 'savings': '희망두배'}  # The survey documents by short name, so the results table stays readable.
KST = datetime.timezone(datetime.timedelta(hours=9))  # The study runs in Korea; the server's default zone is not.


def mean(values):
    return round(sum(values) / len(values), 2) if values else None


def compare(pairs):
    # pairs: (PolicyLens, single prompt) scores of one statement.
    return {'n': len(pairs), 'policylens': mean([a for a, _ in pairs]), 'llm': mean([b for _, b in pairs]), 'diff': mean([a - b for a, b in pairs]),
            'wins': sum(a > b for a, b in pairs), 'ties': sum(a == b for a, b in pairs), 'losses': sum(a < b for a, b in pairs)}


def counts(values):
    return sorted(((value, values.count(value)) for value in set(values)), key=lambda item: -item[1])


def spread(question, answers):
    # Every option with how many picked it, in the question's order; a 1-3 answer is a list, and '기타' answers count as 기타.
    picked = [value.split(':')[0] for answer in answers for value in (answer if isinstance(answer, list) else [answer]) if value]
    return [(option, picked.count(option)) for option in question['options']]


def result_run(request, pk):
    # One participant's run: result A and result B as they saw them, with which one was PolicyLens.
    researcher(request)
    run = ReviewRun.objects.filter(pk=pk).first()
    if not run:
        raise Http404
    sides = compare_results(run) if is_complete(run) else []
    return render(request, 'survey_results_run.html', {'run': run, 'results': sides, 'rows': max([len(side['items']) for side in sides] + [0]) + 1,
                                                       'role': run.analysis['roles'][run.selected_role]['name'] if run.selected_role is not None else '',
                                                       'created': timezone.localtime(run.created_at, KST).strftime('%Y-%m-%d %H:%M')})


def results(request):
    # The researchers' summary of the responses, behind the same token as the CSV; by default only responses started after RESULTS_SINCE.
    researcher(request)
    since = parse_datetime(request.GET.get('since') or RESULTS_SINCE)
    responses = SurveyResponse.objects.order_by('created_at')
    if since and request.GET.get('all') != '1':
        responses = responses.filter(created_at__gte=since)
    keep_failed = request.GET.get('attention') == '0'
    pairs = {(q['id'], key): [] for q in LIKERT for key in ('all', *[doc['key'] for doc in SURVEY_DOCS])}
    choices, reasons, comments, failed, rated = {}, [], [], 0, 0
    rows, common, known = [], [], {}
    for saved in responses:
        data = saved.data
        if data.get('common'):
            common.append(data['common'])
        for record in data.get('rounds', []):
            if record.get('pre', {}).get('1-5'):
                known.setdefault(record['policy'], []).append(record['pre']['1-5'])
        rows.append({'participant': saved.participant, 'stage': saved.stage, 'created_at': timezone.localtime(saved.created_at, KST).strftime('%m-%d %H:%M'),
                     'order': ' → '.join(data.get('order', [])), 'runs': [record.get('run') for record in data.get('rounds', []) if record.get('run')]})
        for record in data.get('rounds', []):
            post, label = record.get('post', {}), record.get('policylens_label')
            if label not in ('A', 'B') or '2-6' not in post:
                continue  # Not rated to the end, or the side is unknown.
            rated += 1
            expected = f'{record["attention"]["answer"]}번' if 'attention' in record else '3번'
            if post.get('2-3') != expected:
                failed += 1
                if not keep_failed:
                    continue
            other = 'B' if label == 'A' else 'A'
            for q in LIKERT:
                score = post.get(q['id'], {})
                if label in score and other in score:
                    for key in ('all', record['policy']):
                        pairs[(q['id'], key)].append((score[label], score[other]))
            side = CHOICE_NAMES.get(post['2-6'])
            pick = 'PolicyLens' if side == label else '단순 프롬프트' if side else post['2-6']
            choices.setdefault(record['policy'], []).append(pick)
            choices.setdefault('all', []).append(pick)
            reasons.append(post.get('2-7', ''))
            if post.get('2-8'):
                comments.append({'policy': SHORT_NAMES.get(record['policy'], record['policy']), 'pick': pick, 'text': post['2-8']})
    ui = [data.get('ui', {}) for data in responses.values_list('data', flat=True) if data.get('ui')]
    context = {
        'since': timezone.localtime(since, KST).strftime('%Y-%m-%d %H:%M') if since and request.GET.get('all') != '1' else None, 'keep_failed': keep_failed, 'token': request.GET['token'],
        'total': len(rows), 'stages': counts([row['stage'] for row in rows]), 'rated': rated, 'failed': failed,
        'ratings': [{'id': q['id'], 'text': q['text'], 'groups': [{'name': SHORT_NAMES.get(key, '전체'), **compare(pairs[(q['id'], key)])}
                                                                    for key in ('all', *SHORT_NAMES)]} for q in LIKERT],
        'choices': [{'name': SHORT_NAMES.get(key, '전체'), 'counts': counts(values)} for key, values in sorted(choices.items(), key=lambda item: item[0] != 'all')],
        'reasons': counts([reason for reason in reasons if reason]), 'comments': comments,
        'ui': [{'id': q['id'], 'text': q['text'], 'mean': mean([AGREE.index(answer[q['id']]) + 1 for answer in ui if answer.get(q['id']) in AGREE]),
                'counts': [(option, sum(answer.get(q['id']) == option for answer in ui)) for option in AGREE]} for q in UI if q['kind'] == 'one'],
        'ui_comments': [answer['3-4'] for answer in ui if answer.get('3-4')], 'ui_n': len(ui), 'rows': rows,
        'common_n': len(common), 'languages': counts([data.get('language', 'ko') for data in responses.values_list('data', flat=True)]),
        'pre': [{'id': q['id'], 'text': q['text'], 'counts': spread(q, [answer.get(q['id']) for answer in common])} for q in PRE_COMMON]
               + [{'id': '1-5', 'text': f"{PRE_POLICY['text']} ({SHORT_NAMES[key]})", 'counts': spread(PRE_POLICY, values)} for key, values in sorted(known.items())],
        'export_since': request.GET.get('since') or RESULTS_SINCE if request.GET.get('all') != '1' else '',
    }
    return render(request, 'survey_results.html', context)


def start(request):
    # A new participant gets a random ID and a coin flip for which demo document comes first, so each order has a 50% chance.
    order = [doc['key'] for doc in SURVEY_DOCS]
    if random.random() < 0.5:
        order.reverse()
    request.session['demo'] = True
    request.session['demo_runs'] = {}  # Earlier demo runs of this browser are not this participant's.
    return {'participant': f'P-{secrets.token_hex(4).upper()}', 'order': order, 'round': 0, 'stage': 'intro', 'rounds': [{'policy': key} for key in order]}
