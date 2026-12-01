import re
from collections import Counter
from math import log
from django.db.models import Q
from ...models import Persona

SNAPSHOT = ('uuid', 'persona', 'professional_persona', 'family_persona', 'sex', 'age', 'marital_status', 'family_type',
            'housing_type', 'education_level', 'occupation', 'district', 'province')
TEXTS = ('persona', 'professional_persona', 'family_persona')
TOP = 20  # How many of the best-ranked candidates the representative is picked from.
TYPICAL = ('sex', 'marital_status', 'family_type', 'housing_type', 'education_level')


def any_of(field, words, exact=False):
    query = Q()
    for word in filter(None, map(str.strip, words)):
        query |= Q(**{field if exact else f'{field}__contains': word})
    return query


def bigrams(text):
    # Korean glues particles to words, so two-letter pieces match "대학생" in "대학생이라" without a morphological analyzer.
    text = re.sub(r'\s+', '', text)
    return [text[i:i + 2] for i in range(len(text) - 1)]


def bm25(query, texts, k1=1.5, b=0.75):
    terms = set(bigrams(query))
    docs = [Counter(bigrams(text)) for text in texts]
    lengths = [sum(doc.values()) for doc in docs]
    average = sum(lengths) / len(docs) or 1
    df = {term: sum(term in doc for doc in docs) for term in terms}
    return [sum(log(1 + (len(docs) - df[term] + .5) / (df[term] + .5)) * doc[term] * (k1 + 1) / (doc[term] + k1 * (1 - b + b * length / average))
                for term in terms if doc[term]) for doc, length in zip(docs, lengths)]


def match_persona(hint, taken=()):
    # Exact filters first: age, region and job never loosen, since a person outside them would speak for someone else.
    hard = Persona.objects.filter(any_of('province', hint['provinces'], exact=True), any_of('occupation', hint['occupations']),
                                  age__gte=hint['age_min'], age__lte=hint['age_max']).exclude(uuid__in=taken).order_by('uuid')
    people = list(hard.filter(any_of('family_type', hint['family_types']), any_of('housing_type', hint['housing_types'], exact=True))) or list(hard)
    if not people:
        return None
    scores = bm25(hint['situation'], [' '.join(getattr(person, field) for field in TEXTS) for person in people])
    top = sorted(zip(scores, people), key=lambda pair: -pair[0])[:TOP]
    # The most typical of the best matches stands in for the role, rather than whoever wrote the most matching words.
    common = {field: Counter(getattr(person, field) for _, person in top) for field in TYPICAL}
    common['age'] = Counter(person.age // 10 for _, person in top)
    def typical(pair):
        score, person = pair
        return sum(common[field][getattr(person, field)] for field in TYPICAL) + common['age'][person.age // 10], score
    person = max(top, key=typical)[1]
    return anonymized({field: getattr(person, field) for field in SNAPSHOT})


def anonymized(snapshot):
    # Every text opens with "<name> 씨는". The name is deleted before the run stores it, so no agent can say it.
    name = re.match(r'(\S+) 씨', snapshot['persona'])
    if name:
        names = '|'.join(map(re.escape, (name.group(1), name.group(1)[1:])))
        pattern = re.compile(rf'(?:{names}) 씨(?:는|가|를|와|의|에게|도)?\s*')
        for field in TEXTS:
            snapshot[field] = pattern.sub('', snapshot[field]).replace(name.group(1), '')
    return snapshot


def facts(snapshot, regional):
    # Agents get the person's circumstances only. The narrative texts and, outside regional policy, the region invite an imitated voice.
    age = snapshot['age']
    part = '초반' if age % 10 < 4 else '중반' if age % 10 < 7 else '후반'
    card = {'age_group': f'{age // 10 * 10}대 {part}', 'sex': snapshot['sex'], 'occupation': snapshot['occupation'],
            'household': snapshot['family_type'], 'housing': snapshot['housing_type'], 'marital_status': snapshot['marital_status'],
            'education': snapshot['education_level']}
    return {**card, 'province': snapshot['province']} if regional else card


def match_personas(roles):
    personas = []
    for role in roles:
        personas.append(match_persona(role['persona_hint'], [p['uuid'] for p in personas if p]))
    return personas
