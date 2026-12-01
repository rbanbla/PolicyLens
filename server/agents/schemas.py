from django.utils.translation import gettext_noop


def obj(fields):
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}
def array(item):
    return {'type': 'array', 'items': item}
def enum(*values):
    return {'type': 'string', 'enum': list(values)}
TEXT = {'type': 'string'}
CITATION = obj({'page': {'type': 'integer'}, 'quote': TEXT})
SOURCE_STAGES = ('debate', 'final')  # The stages that receive server evidence.
# Stored and validated in Korean; the screen translates them (gettext_noop only tells makemessages to collect them).
SIGNAL = enum(gettext_noop('이해 충돌'), gettext_noop('모호성'), gettext_noop('재량 집중'), gettext_noop('경계·배제'), gettext_noop('부담 전가'), gettext_noop('누락'))
PRIORITY_ORDER = (gettext_noop('높음'), gettext_noop('중간'), gettext_noop('낮음'))
PRIORITY = enum(*PRIORITY_ORDER)
# Filters on the persona data's own values; an empty list filters nothing. situation ranks the people who pass them.
PERSONA_HINT = obj({'age_min': {'type': 'integer'}, 'age_max': {'type': 'integer'},
                    'provinces': array(enum('서울', '부산', '대구', '인천', '광주', '대전', '울산', '세종', '경기', '강원', '충청북', '충청남',
                                            '전북', '전라남', '경상북', '경상남', '제주')),
                    'occupations': array(TEXT), 'family_types': array(TEXT),
                    'housing_types': array(enum('아파트', '단독주택', '다세대주택', '연립주택', '비주거용 건물 내 주택', '주택 이외의 거처')),
                    'situation': TEXT})
ANALYSIS = obj({
    'document_type': TEXT, 'policy_field': TEXT, 'purpose': TEXT, 'applies_to': TEXT, 'summary': TEXT,
    'status': enum('ok', 'insufficient'), 'selection_note': TEXT, 'other_stakeholders': array(TEXT),
    'roles': array(obj({'name': TEXT, 'basis': enum('explicit', 'implied'), 'doc_role': TEXT, 'gains': TEXT,
                        'burdens': TEXT, 'goal': TEXT, 'red_line': TEXT, 'impact': TEXT, 'why_distinct': TEXT, 'citation': CITATION,
                        'persona_hint': PERSONA_HINT})),
})
ITEM_FIELDS = {
    # low_relevance: role indices this clause barely touches; they get no turn on the issue.
    # search_terms: words for the server to find policy documents on this issue with.
    'issues': {'issue': TEXT, 'signal': SIGNAL, 'priority': PRIORITY, 'reason': TEXT, 'contested': TEXT, 'question': TEXT, 'low_relevance': array({'type': 'integer'}),
               'search_terms': array(TEXT)},
    # stake: the speaker's own goal or red_line this statement defends.
    'debate': {'issue': TEXT, 'claim_summary': TEXT, 'response': enum(gettext_noop('수용'), gettext_noop('제한'), gettext_noop('반박')), 'stake': TEXT, 'reason': TEXT, 'request': TEXT, 'condition': TEXT},
    'final': {'issue': TEXT, 'signal': SIGNAL, 'priority': PRIORITY, 'reason': TEXT, 'impact': TEXT,
              'phrase': TEXT, 'my_reading': TEXT, 'other_role': TEXT, 'other_reading': TEXT, 'check': TEXT, 'question': TEXT, 'uncertainty': TEXT},
}


# The single-prompt answer, asked for in the same fields as the final step; page and quote stand in for the citation.
BASELINE_ITEMS = obj({'items': array(obj({'issue': TEXT, 'reason': TEXT, 'page': {'type': 'integer'}, 'quote': TEXT, 'impact': TEXT,
                                          'phrase': TEXT, 'my_reading': TEXT, 'other_role': TEXT, 'other_reading': TEXT, 'check': TEXT, 'question': TEXT,
                                          'uncertainty': TEXT}))})


def report(stage, others=(), evidence_ids=()):
    fields = {**ITEM_FIELDS[stage], 'citation': CITATION}
    if stage == 'final':
        fields['other_role'] = enum(*others)  # Another role's name, never the user's own.
    if stage == 'issues':
        fields['positions'] = array(obj({'role': {'type': 'integer'}, 'stance': TEXT}))  # Each role's one-line opening position.
        fields['clause_id'] = TEXT  # The scanned clause this issue is about.
    else:
        # Statement IDs are checked by the server, not listed here: the schema heads the model server's prompt cache, and a list
        # that grows every turn left debate and moderator calls uncached (2026-12-01: one more value, 0 of 10,553 tokens cached).
        fields['target_ids'] = array(TEXT)
    if evidence_ids:  # Cited by the number the server gave; the server keeps the passage itself. Fixed for every turn on one issue.
        fields['evidence'] = array(obj({'id': enum(*evidence_ids), 'finding': TEXT}))
    # The issues step first lists every clause that sets money, eligibility, duties or deadlines, then picks from that list;
    # the list comes before the items so the model writes it first. The final step reads it for clauses the debate left out.
    top = {'clauses': array(obj({'id': TEXT, 'page': {'type': 'integer'}, 'quote': TEXT, 'loses': TEXT}))} if stage == 'issues' else {}
    top |= {'summary': TEXT, 'items': array(obj(fields))}
    if stage == 'issues':
        top['excluded'] = array(TEXT)
    return obj(top)


# Within the issue the server picked, the moderator closes it or names the next speaker; new issues go to the note tool.
# shifted_by: the statement on this issue that moves a cost onto a low-relevance role, which is the only way to call that role.
# It is plain text for the same cache reason as target_ids; validate_moderator checks it when it calls such a role.
MODERATOR = obj({'summary': TEXT, 'close': {'type': 'boolean'}, 'speaker': {'type': 'integer'}, 'question': TEXT, 'shifted_by': TEXT})
