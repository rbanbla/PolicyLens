"""Canned model replies for UI work. With POLICYLENS_DUMMY=1 every screen runs without a provider or its cost.

Replies quote the uploaded document so they pass the same server checks as real ones, and they show each
piece of the debate screens once: a low-relevance mark, a moderator note, an issue the moderator closes.
"""
import datetime
import json
import re
import time
import zlib

DELAY = 0.8  # Seconds per call, so typing indicators and message animations show as they would.
ROLES = [('정책 수혜자', 'explicit', '취업 준비생'), ('집행 기관', 'explicit', '행정 사무원'), ('비용 부담자', 'implied', '경영자')]
SIGNALS = ['모호성', '재량 집중', '부담 전가']
PRIORITIES = ['높음', '중간', '낮음']
RESPONSES = ['반박', '제한', '수용']


def quotes(pages, count):
    # Sentences cut straight from the pages, so citations match the document the checks compare against.
    found = []
    for number, text in enumerate(pages, 1):
        for match in re.finditer(r'[^.!?\n]{12,120}[.!?]?', text):
            sentence = match.group().strip()
            if len(sentence.replace(' ', '')) >= 8:
                found.append({'page': number, 'quote': sentence})
    found = found or [{'page': 1, 'quote': pages[0].strip()[:40]}]
    return [dict(found[index % len(found)]) for index in range(count)]


def pages_of(data):
    return [page['text'] for page in data['pages']]


def message(output):
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
    return {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}],
            'usage': {'total_tokens': 0, 'input_tokens': 0, 'output_tokens': 0}}


def analysis(data):
    cites = quotes(pages_of(data), len(ROLES))
    roles = [{'name': name, 'basis': basis, 'doc_role': f'문서에서 {name}의 자리예요.',
              'gains': f'{name} 쪽이 이 정책으로 얻는 혜택이에요.', 'burdens': f'{name} 쪽이 새로 지는 부담이에요.',
              'goal': f'{name} 쪽이 지원 금액과 기한을 예측할 수 있게 하는 것이에요.',
              'red_line': f'{name}에게 알리지 않고 기준을 바꾸는 것은 받아들이기 어려워요.',
              'impact': f'{"추론: " if basis == "implied" else ""}{name}의 일정과 비용이 이 조항에 따라 달라져요.',
              'why_distinct': f'{name} 쪽은 같은 조항에서 다른 것을 얻고 잃어요.', 'citation': cites[index],
              'persona': {'age_group': '30대 초반', 'sex': '여자', 'occupation': occupation, 'education': '4년제 대학교', 'marital_status': '미혼',
                          'profile': '더미 데이터: 화면 확인용으로 지어낸 인물이에요.', 'value': '더미 데이터: 일정을 미리 아는 것을 무겁게 봐요.'}}
             for index, (name, basis, occupation) in enumerate(ROLES)]
    return {'document_type': '정책 안내문', 'policy_field': '청년', 'purpose': '더미 데이터: 정책의 목적 요약이에요.',
            'applies_to': '청년과 관련 기관', 'summary': '더미 데이터예요. 실제 모델이 아니라 화면 확인용으로 만든 요약이에요.',
            'status': 'ok', 'selection_note': '더미 데이터: 수혜자, 집행자, 부담자를 골랐어요.', 'other_stakeholders': ['지역 주민'], 'roles': roles}


def issues(data):
    roles = data['roles']
    cites = quotes(pages_of(data), 3)
    items = []
    for number in range(3):
        low = [roles[-1]['index']] if number == 2 and len(roles) == 3 else []  # One mark so the tag shows.
        items.append({'issue': f'더미 쟁점 {number + 1}: 기준이 문서에 비어 있어요', 'signal': SIGNALS[number], 'priority': PRIORITIES[number],
                      'reason': '조항이 기준을 정하지 않아요. 누가 정하느냐에 따라 결과가 달라져요.',
                      'contested': '수혜자는 넓게 읽고, 집행 기관은 좁게 읽어요. 좁게 읽으면 수혜자가 빠질 수 있어요.',
                      'question': '세부 기준은 언제 누가 정하나요?', 'low_relevance': low, 'search_terms': ['청년월세', '중복 지원'], 'citation': cites[number], 'clause_id': f'c{number + 1}',
                      'positions': [{'role': role['index'], 'stance': f'이 조항은 {role["name"]}의 목표에 직접 닿지 않아요.' if role['index'] in low
                                     else f'{role["name"]} 입장에서 이 문구를 제게 맞게 읽어 주길 요구해요.'} for role in roles]})
    clauses = [{'id': f'c{number + 1}', **cite, 'loses': '수혜자가 지원에서 빠질 수 있어요.'} for number, cite in enumerate(cites)]
    return {'clauses': clauses, 'summary': '더미 데이터: 쟁점 세 개를 골랐어요.', 'items': items, 'excluded': ['시행일 조항은 자명해서 제외했어요.']}


def moderator(payload, data):
    body = payload['input']
    followup = isinstance(body, list) and any(item.get('type') == 'function_call_output' for item in body)
    if payload.get('tools') and not followup and not data['noted_issues']:
        # The first moderator call notes one clause, so the notes section has something to show.
        cite = quotes(pages_of(data), 4)[3]
        arguments = {'issue': '더미 메모: 토론 중 새로 부딪힌 조항', 'reason': '앞선 발언이 이 조항과 함께 읽혀요.', 'search_terms': ['청년월세', '임대차 신고'], **cite}
        return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'dummy-note', 'name': 'note_issue', 'arguments': json.dumps(arguments, ensure_ascii=False)}]}
    issue = next(item for item in data['issues'] if item['id'] == data['current_issue_id'])
    relevant = [role['index'] for role in data['roles'] if role['index'] not in issue.get('low_relevance', [])]
    said = sum(1 for step in data['history'] if step['stage'] == 'debate' and step['moderator']['next'][0]['issue_id'] == issue['id'])
    if said >= 3 and set(relevant) <= set(data['spoken_roles']):
        return message({'summary': '더미 데이터: 새 의견이 더 나오지 않아 이 쟁점을 닫아요.', 'close': True, 'speaker': -1,
                        'question': '같은 주장이 되풀이돼 닫아요.', 'shifted_by': 'none'})
    others = [role for role in relevant if role != data['last_speaker']]
    speaker = next((role for role in others if role not in data['spoken_roles']), others[0])
    name = next(role['name'] for role in data['roles'] if role['index'] == speaker)
    return message({'summary': '더미 데이터: 입장 차이를 좁히는 중이에요.', 'close': False, 'speaker': speaker,
                    'question': f'{name} 쪽은 앞 발언을 받아들이면 무엇을 잃나요?', 'shifted_by': 'none'})


def debate(data, schema):
    name = data['acting_role']['name']
    claim = data['assigned_claims'][0]
    item = {'issue': f'{name}에게 불리한 읽기가 남아 있습니다', 'claim_summary': '앞 발언은 기준을 좁게 정하자는 주장입니다.',
            'response': RESPONSES[len(data['history']) % 3], 'stake': f'{name} 쪽이 지원 기한을 예측하는 것',
            'reason': f'더미 데이터입니다. 이 문구를 좁게 읽으면 {name} 쪽이 일정과 비용을 다시 짜야 합니다.',
            'request': f'{name}에게 적용될 기준을 시행 전에 알려 주십시오.',
            'condition': '기준이 미리 알려지면 받아들일 수 있고, 바뀐 뒤에 알리면 받아들일 수 없습니다.',
            'citation': quotes(pages_of(data), 1)[0], 'target_ids': [target for target in claim.values() if target], **cite(schema)}
    return {'summary': '더미 발언', 'items': [item]}


def final(data, schema):
    others = schema['items']['items']['properties']['other_role']['enum']
    targets = data['allowed_target_ids'][:1]
    items = []
    for number, quote in enumerate(quotes(pages_of(data), 3)):
        items.append({'issue': f'더미 주의 조항 {number + 1}: 기준이 비어 있어요', 'signal': SIGNALS[number], 'priority': PRIORITIES[number],
                      'reason': '더미 데이터예요. 문서가 세부 기준을 정하지 않아 담당 기관의 판단에 따라 결과가 달라질 수 있어요.',
                      'impact': '기준이 좁게 정해지면 지원에서 빠질 수 있어요.', 'phrase': quote['quote'][:12].strip(),
                      'my_reading': '이 표현은 넓은 범위를 뜻해요. 그러면 지원 대상이 돼요.', 'other_role': others[number % len(others)],
                      'other_reading': '이 표현은 좁은 범위를 뜻해요. 그러면 지원에서 빠질 수 있어요.',
                      'check': '공고문에서 세부 기준과 기한을 확인하세요.', 'question': '세부 기준은 언제 공개되나요?',
                      'uncertainty': '세부 기준이 문서에 없어요.', 'citation': quote, 'target_ids': targets, **cite(schema)})
    return {'summary': '더미 데이터: 주의 조항을 정리했어요.', 'items': items}


def baseline(data):
    # The single prompt fills the same fields as the final step, so the comparison screen shows both sides alike.
    return {'items': [{'issue': f'더미 단일 답변 {number + 1}: 기준이 문서에 없어요', 'reason': '더미 데이터예요. 문서가 세부 기준을 정하지 않았어요.',
                       'page': cite['page'], 'quote': cite['quote'], 'impact': '신청 전에 기준을 확인해야 해요.', 'phrase': cite['quote'][:12].strip(),
                       'my_reading': '이 표현은 넓은 범위를 뜻해요. 그러면 지원 대상이 돼요.', 'other_role': '집행 기관',
                       'other_reading': '이 표현은 좁은 범위를 뜻해요. 그러면 지원에서 빠질 수 있어요.', 'check': '공고문에서 세부 기준을 확인하세요.',
                       'question': '세부 기준은 언제 공개되나요?', 'uncertainty': '세부 기준이 문서에 없어요.'}
                      for number, cite in enumerate(quotes(pages_of(data), 2))]}


def respond(payload):
    time.sleep(DELAY)
    schema = payload['text']['format']['schema']['properties']
    body = payload['input']
    data = json.loads(body[0]['content'] if isinstance(body, list) else body)
    if 'roles' in schema:
        return message(analysis(data))
    if 'speaker' in schema:
        return moderator(payload, data)
    if payload['text']['format']['name'] == 'baseline':
        return message(baseline(data))
    if 'excluded' in schema:
        return message(issues(data))
    if 'response' in schema['items']['items']['properties']:
        return message(debate(data, schema))
    return message(final(data, schema))


def cite(schema):
    # Cite the first evidence the server gave, when it gave any.
    field = schema['items']['items']['properties'].get('evidence')
    return {'evidence': [{'id': field['items']['properties']['id']['enum'][0], 'finding': '더미 데이터: 자료에서 확인한 내용이에요.'}]} if field else {}


NOTICE = ('이 자료는 텍스트에 한하여 「공공누리 제1유형(출처표시)」의 조건에 따라 자유롭게 이용이 가능합니다. '
          '단, 텍스트를 제외한 사진·이미지·일러스트·동영상 등 자료의 대부분은 정책브리핑이 저작권을 보유하고 있지 않으므로 '
          '이용 전 해당 저작권자의 허락을 반드시 받으셔야 합니다. 기사 이용 시에는 출처를 반드시 표기해야 하며, '
          '위반 시 저작권법 제37조 및 제138조 에 따라 처벌될 수 있습니다. <자료출처=정책브리핑 www.korea.kr>')

# Shaped like real briefing news (title, subtitle lines, body, contact, license notice), so the screens see real lengths.
POLICIES = [
    ('청년 월세 지원 대상 확대…부모와 따로 사는 무주택 청년 월 20만 원', '국토교통부', [
        '소득 기준 중위 60%→70%로 완화, 지원 기간 12개월→24개월 연장',
        '부모 소득 합산 기준은 유지…독립 1년 미만 청년은 서류 추가 제출'], [
        '국토교통부는 부모와 따로 사는 무주택 청년의 주거비 부담을 덜기 위해 청년 월세 특별지원 대상을 넓히고 지원 기간을 늘린다고 밝혔다.',
        '지원 대상은 만 19세부터 34세까지 부모와 별도로 거주하는 무주택 청년으로, 청년가구 소득이 기준 중위소득 70% 이하이고 원가구 소득이 기준 중위소득 100% 이하인 경우다. 그동안 청년가구 소득 기준은 중위소득 60% 이하였으나 이번에 70% 이하로 완화됐다.',
        '임차보증금 5천만 원 이하, 월세 70만 원 이하 주택에 거주하는 청년은 실제 월세 범위에서 월 최대 20만 원을 받을 수 있다. 지원 기간은 기존 12개월에서 24개월로 늘어나며, 한 번 지원받은 청년도 남은 기간만큼 다시 신청할 수 있다.',
        '다만 부모와 따로 산 지 1년이 되지 않은 청년은 독립 여부를 확인하기 위해 임대차계약서와 전입신고 내역 외에 공과금 납부 내역을 추가로 내야 한다. 월세를 3개월 이상 연체하거나 주민등록 주소와 실제 거주지가 다른 것으로 확인되면 지원이 중단되고 받은 금액을 돌려줘야 한다.',
        '신청은 복지로 누리집과 주소지 행정복지센터에서 받으며, 지자체가 소득·재산 조사를 마치면 신청한 달부터 소급해 매달 지급한다.',
        '국토교통부 관계자는 "청년이 주거비 걱정 없이 학업과 취업 준비에 집중할 수 있도록 지원을 이어가겠다"고 말했다.']),
    ('청년 일자리 첫걸음 지원…첫 취업 청년 고용한 중소기업에 1년간 960만 원', '고용노동부', [
        '6개월 이상 실업 상태인 만 15~34세 청년 정규직 채용 시 월 80만 원 지원',
        '기업당 최대 30명…채용 후 6개월 안에 퇴사하면 지원금 환수'], [
        '고용노동부는 졸업 후 첫 일자리를 찾지 못한 청년의 취업을 돕기 위해 청년 일자리 첫걸음 지원사업을 시행한다고 밝혔다.',
        '이 사업은 6개월 이상 실업 상태인 만 15세부터 34세까지의 청년을 정규직으로 채용하고 6개월 이상 고용을 유지한 우선지원대상기업에 1년 동안 월 80만 원, 최대 960만 원을 지원한다. 기업당 지원 한도는 피보험자 수의 50% 범위에서 최대 30명이다.',
        '채용일 기준 3개월 전부터 고용조정으로 인한 이직이 있었던 기업이나 임금체불 명단이 공개된 기업은 지원 대상에서 제외된다. 채용한 청년이 6개월 안에 회사의 사정으로 퇴사하면 이미 받은 지원금을 돌려줘야 한다.',
        '청년 본인에게는 2년 근속 시 별도로 장기근속 인센티브 최대 480만 원을 지급한다. 다만 같은 기간 다른 정부 고용장려금이나 청년 자산형성 지원을 중복으로 받으면 인센티브는 지급되지 않는다.',
        '참여 기업은 고용24 누리집에서 운영기관을 선택해 신청하며, 청년을 채용한 날이 속한 달의 다음 달부터 6개월 안에 지원금을 신청해야 한다.']),
    ('청년 마음건강 바우처 확대…만 19~34세 누구나 전문 심리상담 8회', '보건복지부', [
        '소득 기준 없이 신청 가능…본인부담금은 소득에 따라 0~30%',
        '자립준비청년·고립은둔 청년은 우선 선정하고 본인부담 면제'], [
        '보건복지부는 우울과 불안을 겪는 청년이 이른 시기에 전문 상담을 받을 수 있도록 청년 마음건강 지원사업을 전국으로 넓힌다고 밝혔다.',
        '만 19세부터 34세까지 청년은 소득과 관계없이 신청할 수 있으며, 선정되면 전문 심리상담사의 일대일 상담을 회당 50분씩 최대 8회 받을 수 있다. 상담 전후에는 마음건강 검사를 함께 받는다.',
        '서비스 가격은 회당 7만 원에서 8만 원으로, 본인부담금은 기준 중위소득에 따라 0%에서 30%까지 차등 적용된다. 예약한 상담에 연락 없이 두 번 이상 나오지 않으면 남은 회차의 이용이 제한될 수 있다.',
        '보호가 끝난 자립준비청년과 고립·은둔 청년, 정신건강복지센터나 대학 상담센터에서 의뢰한 청년은 우선 선정하며 본인부담금을 면제한다.',
        '신청은 주소지 읍면동 행정복지센터나 복지로 누리집에서 할 수 있으며, 예산이 소진되면 연중 신청이 마감될 수 있다.']),
]


def latest_policies():
    now = datetime.datetime.now().replace(microsecond=0)
    return [{'id': f'dummy-{number}', 'title': f'[더미] {title}', 'category': ministry, 'hue': zlib.crc32(ministry.encode()) % 360,
             'approved': now - datetime.timedelta(days=number),
             'text': '\n\n'.join([f'[더미] {title}', '\n'.join(points), *body, f'문의: {ministry}(000-0000-0000)', NOTICE]),
             'points': points, 'body': '\n\n'.join([*body, f'문의: {ministry}(000-0000-0000)']), 'kogl': '1'}
            for number, (title, ministry, points, body) in enumerate(POLICIES)]
