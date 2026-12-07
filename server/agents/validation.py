import re
from difflib import SequenceMatcher
from django.utils.translation import gettext as _
from .planning import MAX_ISSUES
from .tools.documents import check_quote, clean

HANZI = re.compile(r'[\u3400-\u9fff\uf900-\ufaff]')
PERSON = re.compile(r'[가-힣]{2,4} 씨')  # "서준수 씨": a person's name, which the user must never see.
PROCESS = re.compile(r'사회자|토론|발언|moderator|debate', re.I)  # The review's own steps, which mean nothing to the reader of the final result.


def validate_shape(value, schema):
    kind = schema['type']
    types = {'object': dict, 'array': list, 'string': str, 'integer': int, 'boolean': bool}
    if type(value) is not types[kind]:
        raise ValueError(_('응답 필드의 자료형이 잘못되었습니다.'))
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError(_('응답의 상태 값이 허용된 범위를 벗어났습니다.'))
    if kind == 'object':
        if set(value) != set(schema['properties']):
            raise ValueError(_('응답의 필수 필드 또는 허용 필드를 확인하세요.'))
        for key, field in schema['properties'].items():
            validate_shape(value[key], field)
    elif kind == 'array':
        for item in value:
            validate_shape(item, schema['items'])
    elif kind == 'string' and not value.strip():
        raise ValueError(_('응답에 빈 필드가 있습니다. 해당 사항이 없으면 그 이유를 적어 주세요.'))


def validate_ids(ids, allowed, message):
    if len(ids) != len(set(ids)) or not set(ids) <= set(allowed):
        raise ValueError(message)


def validate_roles(pages, analysis):
    if analysis['status'] == 'insufficient':
        return
    roles = analysis['roles']
    names = {role['name'].strip().casefold() for role in roles}
    if not 2 <= len(roles) <= 3 or len(names) != len(roles):
        raise ValueError(_('이해가 서로 다른 역할을 2~3명 반환해야 합니다.'))
    for role in roles:
        if len(role['name']) > 100 or len(role['impact']) > 2000:
            raise ValueError(_('역할 이름은 100자, 설명은 2000자 이내로 작성하세요.'))
        if PERSON.search(' '.join(role['persona'].values())):
            raise ValueError(_('persona에 사람 이름(○○ 씨)을 쓰지 마세요.'))
        if len(role['questions']) > 3:
            raise ValueError(_('역할마다 사용자에게 물을 질문은 3개 이내로 쓰세요.'))
        check_quote(pages, role['citation'])


def check_text(pages, result):
    # Only plain text fields count, so quotes stay verbatim, and what the document itself says is allowed.
    text = ' '.join([result['summary']] + [value for item in result['items'] for value in item.values() if isinstance(value, str)]
                    + [position['stance'] for item in result['items'] for position in item.get('positions', [])])
    source = ' '.join(pages)
    if set(HANZI.findall(text)) - set(HANZI.findall(source)):
        raise ValueError(_('인용을 뺀 문장에는 한자를 쓰지 말고 한글로 다시 쓰세요.'))
    if set(PERSON.findall(text)) - set(PERSON.findall(source)):
        raise ValueError(_('사람 이름(○○ 씨)이나 특정 인물을 예로 들지 말고 역할 이름으로 다시 쓰세요.'))


def validate_report(pages, result, stage, targets):
    check_text(pages, result)
    if stage == 'final':
        text = ' '.join([result['summary']] + [value for item in result['items'] for value in item.values() if isinstance(value, str)])
        if {word.lower() for word in PROCESS.findall(text)} - {word.lower() for word in PROCESS.findall(' '.join(pages))}:
            raise ValueError(_('사용자는 검토 과정을 모릅니다. 사회자, 토론, 발언 같은 말을 빼고 문서와 사용자에게 생기는 일로 다시 쓰세요.'))
    items = result['items']
    if not items:
        raise ValueError(_('이 단계에는 항목이 하나 이상 필요합니다.'))
    if stage == 'debate' and len(items) > 1:
        raise ValueError(_('한 차례에는 항목을 하나만 작성하세요.'))
    if stage == 'issues' and len(items) > MAX_ISSUES:
        raise ValueError(_('쟁점은 최대 %(n)s개까지 고르세요.') % {'n': MAX_ISSUES})
    for item in items:
        check_quote(pages, item['citation'])
        references = item.get('target_ids', [])
        validate_ids(references, targets, _('현재 단계에서 참조할 수 없는 발언 ID가 있습니다.'))
        if targets and not references and stage != 'final':  # The final step also lists clauses nobody debated, such as eligibility and selection.
            raise ValueError(_('검토한 이전 발언 ID를 연결하세요.'))


MIN_STATEMENTS = 3


def validate_moderator(pages, output, count, last, low=(), spoken=(), statements=None):
    check_text(pages, {'summary': output['summary'], 'items': [{'question': output['question']}]})
    if output['close']:
        # An issue ends only after every role it touches has had a say.
        silent = sorted(set(range(count)) - set(low) - set(spoken))
        if silent:
            raise ValueError(_('아직 발언하지 않은 관련 역할(%(roles)s)이 있어 쟁점을 닫을 수 없습니다.') % {'roles': ', '.join(map(str, silent))})
        # Opening and one answer leave the opener no reply to how the clause is applied; it gets one more turn first.
        if statements is not None and len(statements) < MIN_STATEMENTS:
            raise ValueError(_('쟁점마다 발언이 %(n)s개는 있어야 닫을 수 있습니다. 첫 발언자가 앞선 답에 다시 답하게 하세요.') % {'n': MIN_STATEMENTS})
        return
    speaker = output['speaker']
    if not 0 <= speaker < count or speaker == last:
        raise ValueError(_('다음 발언자는 직전 발언자가 아닌 역할 번호(0부터 %(n)s)여야 합니다.') % {'n': count - 1})
    # statements: this issue's statement IDs and who made them. A low-relevance role is called only over another role's statement.
    if speaker in low and (statements or {}).get(output['shifted_by'], speaker) == speaker:
        raise ValueError(_('이 쟁점과 관련이 낮은 역할(%(roles)s)은 다른 역할의 발언이 비용이나 위험을 그 역할에게 옮길 때만, 그 발언 ID를 shifted_by에 넣고 부르세요.') % {'roles': ', '.join(map(str, sorted(low)))})


def validate_relevance(items, count):
    # A debate needs two roles the clause actually touches; the others are marked instead of given an invented stake.
    for item in items:
        low = item['low_relevance']
        if len(low) != len(set(low)) or not set(low) <= set(range(count)) or count - len(low) < 2:
            raise ValueError(_('low_relevance에는 관련이 낮은 역할 번호(0부터 %(n)s)를 한 번씩만 쓰고, 직접 관련된 역할은 둘 이상 남기세요.') % {'n': count - 1})


def validate_positions(result, count):
    for item in result['items']:
        if sorted(position['role'] for position in item['positions']) != list(range(count)):
            raise ValueError(_('쟁점마다 모든 역할(0부터 %(n)s)의 입장을 한 줄씩, 역할마다 하나만 쓰세요.') % {'n': count - 1})
    validate_relevance(result['items'], count)


def keep_found_clauses(pages, result):
    # Each issue must come from the scanned clauses; a scanned clause whose quote is not in the document is dropped rather than failing the step.
    listed = {clause['id'] for clause in result['clauses']}
    missing = [item['clause_id'] for item in result['items'] if item['clause_id'] not in listed]
    if missing:
        raise ValueError(_('쟁점은 clauses에 적은 조항에서 고르고 그 id를 clause_id에 쓰세요: %(ids)s') % {'ids': ', '.join(missing)})
    texts = [clean(page) for page in pages]
    result['clauses'] = [clause for clause in result['clauses'] if clean(clause['quote']) and any(clean(clause['quote']) in text for text in texts)]


def align_phrases(result):
    # The disputed words must be the clause's own words, so both readings are about the same text.
    # A paraphrase is cut back to the longest stretch it shares with the quote instead of failing the final step.
    for item in result['items']:
        quote, phrase = item['citation']['quote'], item['phrase']
        if clean(phrase) in clean(quote):
            continue
        match = SequenceMatcher(None, quote, phrase, autojunk=False).find_longest_match(0, len(quote), 0, len(phrase))
        shared = quote[match.a:match.a + match.size].strip()
        # A scrap like '을 지' would show as the disputed words; less than half the phrase (or under four characters) is dropped instead.
        item['phrase'] = shared if len(clean(shared)) >= max(4, len(clean(phrase)) / 2) else ''
