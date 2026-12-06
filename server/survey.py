import csv
import random
import re
import secrets
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop as _  # _ only marks the Korean texts for makemessages.
from .models import ReviewRun, SurveyResponse
from .agents.progress import is_complete
from .integrations.transport import setting
from .views import DEMO_DOCS

# The user-study survey wraps the demo: each participant gets both demo documents in a random order and,
# for each, answers the pre-survey, goes through the demo review and its result comparison, then the post-survey.
# The state lives in the session and is saved to SurveyResponse after every page.

# Every text below is stored in Korean, so answers and the CSV stay the same in both languages; the page shows them through gettext.
# A short plain summary of each demo document, shown before the participant rates how well they knew the policy.
SUMMARIES = {
    'stipend': [_('이공계 대학원생이 연구와 학업에 전념할 수 있도록 매월 일정 금액 이상의 학생지원금을 보장하는 사업이에요.'),
                _('석사과정은 매월 80만 원, 박사과정은 매월 110만 원 이상을 받도록 하고, 부족한 금액은 사업비로 채워 줘요.'),
                _('지원 기간은 2026년 3월부터 2027년 2월까지이고, 50개 이상의 대학이 참여해 대학이 학생별 지급을 관리해요.'),
                _('연구 활동을 하는 전일제 대학원생이 대상이며, 취업이나 학적 변동이 있으면 지원에서 빠질 수 있어요.')],
    'rent': [_('서울에 사는 청년의 월세 부담을 줄이기 위해 월세 일부를 지원하는 사업이에요.'),
             _('만 19~39세 청년이 대상이며, 월 최대 20만 원을 최대 12개월 동안 받을 수 있어요.'),
             _('소득·재산·임차 조건을 충족한 신청자 가운데 전산 추첨으로 모두 15,000명을 선정해요.'),
             _('온라인으로 서류를 내야 하고, 주택을 가지고 있거나 과거에 비슷한 지원을 받았다면 신청이 제한될 수 있어요.')],
}
SURVEY_STAGES = ('common', 'pre', 'experience', 'post')  # The pages between consent and the closing page, which show progress and a restart.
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
    {'id': '2-3', 'kind': 'one', 'text': _('이 문항에서는 아래 보기 중 ‘3번’을 선택해 주세요.'), 'options': [_('1번'), _('2번'), _('3번'), _('4번'), _('5번')]},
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


def collect(post, questions):
    # Reads and checks one page of answers; returns the answers and the ids of questions left unanswered or invalid.
    answers, errors = {}, []
    for q in questions:
        name, options = q['id'], q.get('options', [])
        if q['kind'] == 'likert':
            value = {side: post.get(f'{name}-{side}') for side in 'AB'}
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


def form_view(questions, post, errors):
    # The questions with what the participant already picked, so a page with an error keeps their answers.
    shown = []
    for q in questions:
        name = q['id']
        item = {**q, 'text': gettext(q['text']), 'hint': gettext(q.get('hint', '')) if q.get('hint') else '',
                'choices': [{'value': option, 'label': gettext(option)} for option in q.get('options', [])],
                'error': name in errors, 'chosen': post.getlist(name) if post else [], 'other_text': post.get(f'{name}-other', '') if post else '',
                'value': post.get(name, '') if post else ''}
        if q['kind'] == 'likert':
            item['rows'] = [{'side': side, 'name': f'{name}-{side}', 'chosen': post.get(f'{name}-{side}', '') if post else '',
                             'scale': [{'value': str(n), 'label': gettext(label)} for n, label in enumerate(AGREE, 1)]} for side in 'AB']
        shown.append(item)
    return shown


def demo_run(request, key):
    pk = request.session.get('demo_runs', {}).get(key)
    return ReviewRun.objects.filter(pk=pk, owner=request.session.session_key or '').first() if pk else None


def survey(request):
    if request.GET.get('lang') in ('ko', 'en'):
        request.session['language'] = request.GET['lang']
        return redirect('survey')
    state = request.session.get('survey')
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
    doc = next(doc for doc in DEMO_DOCS if doc['key'] == state['order'][state['round']]) if state['stage'] in ('pre', 'experience', 'post') else None
    run = demo_run(request, doc['key']) if doc else None
    complete = bool(run and is_complete(run))
    ready = complete and bool(run.baseline)
    if state['stage'] == 'experience' and ready:
        state['stage'] = 'post'
        save(state)
    questions = {'common': PRE_COMMON, 'pre': [PRE_POLICY], 'post': POST}.get(state['stage'], [])
    errors = []
    if request.method == 'POST' and questions:
        answers, errors = collect(request.POST, questions)
        if not errors:
            record = state['rounds'][state['round']]
            if state['stage'] == 'common':  # Asked once, before the first policy is shown.
                state['common'] = answers
                state['stage'] = 'pre'
            elif state['stage'] == 'pre':
                record['pre'] = answers
                state['stage'] = 'experience'
            else:
                record['post'] = answers
                record['policylens_label'] = run.evaluation.get('pipeline')  # Which of 결과 A·B the participant saw was PolicyLens.
                record['run'] = run.pk
                state['round'] += 1
                state['stage'] = 'thanks' if state['round'] == len(state['order']) else 'pre'
            request.session['survey'] = state
            save(state)
            return redirect('survey')
    request.session['survey'] = state
    if doc:
        doc = {**doc, 'title': gettext(doc['title']), 'source': gettext(doc['source'])}
    context = {'state': state, 'doc': doc, 'summary': [gettext(line) for line in SUMMARIES.get(doc['key'], [])] if doc else [], 'run': None, 'survey_run': run, 'survey_stages': SURVEY_STAGES, 'complete': complete, 'demo': True, 'survey': True, 'step_number': 1,
               'questions': form_view(questions, request.POST if errors else None, errors), 'errors': errors}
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


def export(request):
    # The researchers' CSV of every response, one row per participant; without SURVEY_EXPORT_TOKEN set the page does not exist.
    token = setting('SURVEY_EXPORT_TOKEN')
    if not token or not secrets.compare_digest(request.GET.get('token', ''), token):
        raise Http404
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
        head += [f'p{number}_policy', f'p{number}_run', f'p{number}_policylens_label', f'p{number}_1-5']
        for q in POST:
            if q['kind'] == 'likert':  # Each score twice: as shown (A·B) and by method, for the paired tests.
                head += [f'p{number}_{q["id"]}_{side}' for side in ('A', 'B', 'policylens', 'llm')]
            else:
                head.append(f'p{number}_{q["id"]}')
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="survey_responses.csv"'
    response.write('﻿')  # Excel reads the Korean text as UTF-8 only with this mark.
    writer = csv.writer(response)
    writer.writerow(head)
    for saved in SurveyResponse.objects.order_by('created_at'):
        data = saved.data
        row = {'participant': saved.participant, 'stage': saved.stage, 'created_at': saved.created_at.isoformat(), 'updated_at': saved.updated_at.isoformat(),
               'language': data.get('language', 'ko'), 'consented_at': data.get('consented_at', ''), 'phone_given': data.get('phone_given', ''),
               **{key: '; '.join(value) if isinstance(value, list) else value for key, value in data.get('common', {}).items()}}
        for number, record in enumerate(data.get('rounds', []), 1):
            label = record.get('policylens_label')
            row.update({f'p{number}_policy': record.get('policy'), f'p{number}_run': record.get('run'), f'p{number}_policylens_label': label,
                        f'p{number}_1-5': record.get('pre', {}).get('1-5')})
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


def start(request):
    # A new participant gets a random ID and a coin flip for which demo document comes first, so each order has a 50% chance.
    order = [doc['key'] for doc in DEMO_DOCS]
    if random.random() < 0.5:
        order.reverse()
    request.session['demo'] = True
    request.session['demo_runs'] = {}  # Earlier demo runs of this browser are not this participant's.
    return {'participant': f'P-{secrets.token_hex(4).upper()}', 'order': order, 'round': 0, 'stage': 'intro', 'rounds': [{'policy': key} for key in order]}
