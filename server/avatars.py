"""Character faces for roles: DiceBear Notionists (CC0), grouped by the kind of role they suit."""
import random
from pathlib import Path

from django.templatetags.static import static

ROOT = Path(__file__).resolve().parent / 'static' / 'avatars'
KINDS = ('youth', 'citizen', 'official')
POOLS = {kind: sorted(path.name for path in (ROOT / kind).glob('*.svg')) for kind in KINDS}
# Institutions and businesses get the shirt-and-tie faces; matched on the end of the role name.
OFFICIAL_ENDINGS = ('부', '청', '처', '위원회', '공단', '공사', '기관', '정부', '지자체', '센터', '기업', '회사', '사업자', '사업주',
                    '법인', '은행', '협회', '학교', '시', '군', '구', '도')
OFFICIAL_WORDS = ('government', 'ministry', 'agency', 'authority', 'office', 'council', 'company', 'employer', 'bank', 'school', 'city', 'county')
YOUTH_WORDS = ('청년', '학생', '청소년', '아동', '신혼', '대학', 'youth', 'student', 'young')


YOUNG_AGES = ('10대', '20대', '30대 초반', 'teen', '20s', 'early 30s')


def kind_of(role):
    name = role.get('name', '').strip()
    hint = role.get('persona_hint') or {}  # Runs before invented personas kept an age range and keywords.
    persona = role.get('persona') or {}
    about = ' '.join([*hint.get('keywords', []), persona.get('occupation', '')])
    lowered = name.lower()
    if name.endswith(OFFICIAL_ENDINGS) or '공무원' in about or any(word in lowered for word in OFFICIAL_WORDS):
        return 'official'
    young = (hint.get('age_max') or 99) <= 34 or persona.get('age_group', '').lower().startswith(YOUNG_AGES)
    if any(word in lowered for word in YOUTH_WORDS) or young:
        return 'youth'
    return 'citizen'


def cast_for(run):
    # Seeded by the run, so one review keeps its faces on every page while the next review gets new ones.
    rng = random.Random(run.pk)
    taken = {kind: [] for kind in KINDS}
    urls = []
    for role in run.analysis.get('roles', []):
        kind = kind_of(role)
        free = [name for name in POOLS[kind] if name not in taken[kind]] or POOLS[kind]
        name = rng.choice(free)
        taken[kind].append(name)
        urls.append(static(f'avatars/{kind}/{name}'))
    return urls


def sample_cast():
    return [static(f'avatars/{kind}/{random.choice(POOLS[kind])}') for kind in KINDS]


def decorate(run, avatars, steps, issues):
    # Templates cannot look up a role's face by index or name, so the face rides on each item that shows one.
    by_name = {role['name']: url for role, url in zip(run.analysis.get('roles', []), avatars)}
    mine = avatars[run.selected_role] if run.selected_role is not None and run.selected_role < len(avatars) else ''
    for item in issues.get('items', []):
        for position in item.get('positions', []):
            position['avatar'] = avatars[position['role']] if position['role'] < len(avatars) else ''
    for step in steps:
        if step.get('role') is not None and step['role'] < len(avatars):
            step['avatar'] = avatars[step['role']]
        if step['stage'] == 'final':
            for item in step['result']['items']:
                item.update(my_avatar=mine, other_avatar=by_name.get(item.get('other_role', ''), ''))
