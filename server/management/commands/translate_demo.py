import json
import re
from concurrent.futures import ThreadPoolExecutor
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from server.agents.runner import output_text
from server.integrations import transport
from server.views import DEMO_DOCS

HANGUL = re.compile('[가-힣]')
# Left in Korean, as an English run leaves them: quotes and phrases are checked against the Korean pages, search terms look up
# Korean sources, the enums are stored in Korean and translated on screen, and server evidence is source data.
KEEP = {'pages', 'quote', 'phrase', 'search_terms', 'terms', 'signal', 'priority', 'response', 'basis', 'status', 'excerpt', 'issuer', 'kind', 'version', 'model', 'built_at'}
BATCH = 30
INSTRUCTIONS = ('Translate each Korean string of a policy-review app into clear, polite English for a non-Korean university student. '
                'Keep the meaning, numbers, dates, page numbers and IDs such as E1 exactly. Write money as won (e.g. 200,000 won). '
                'Leave text inside quotation marks that copies the Korean document as it is. Return one translation per input, in the same order.\n'
                'Use these names consistently:\n')
SCHEMA = {'type': 'object', 'properties': {'translations': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['translations'], 'additionalProperties': False}


def strings(value, key='', in_evidence=False, found=None):
    # The Korean strings to translate, walking the saved run as translate() will rewrite it.
    found = [] if found is None else found
    if key in KEEP or (in_evidence and key == 'title'):
        return found
    if isinstance(value, dict):
        for k, v in value.items():
            strings(v, k, in_evidence or key == 'evidence', found)
    elif isinstance(value, list):
        for v in value:
            strings(v, key, in_evidence, found)
    elif key == 'baseline' and isinstance(value, str) and value.startswith('{'):
        strings(json.loads(value), '', False, found)
    elif isinstance(value, str) and HANGUL.search(value):
        found.append(value)
    return found


def translate(value, done, key='', in_evidence=False):
    if key in KEEP or (in_evidence and key == 'title'):
        return value
    if isinstance(value, dict):
        return {k: translate(v, done, k, in_evidence or key == 'evidence') for k, v in value.items()}
    if isinstance(value, list):
        return [translate(v, done, key, in_evidence) for v in value]
    if key == 'baseline' and isinstance(value, str) and value.startswith('{'):
        return json.dumps(translate(json.loads(value), done), ensure_ascii=False)
    return done.get(value, value) if isinstance(value, str) else value


def ask(texts, glossary, key, model):
    payload = {'model': model, 'store': False, 'instructions': INSTRUCTIONS + glossary, 'input': json.dumps(texts, ensure_ascii=False), 'max_output_tokens': 16000,
               'text': {'format': {'type': 'json_schema', 'name': 'translations', 'strict': True, 'schema': SCHEMA}}}
    for attempt in range(3):
        try:
            result = json.loads(output_text(transport.call(payload, key)))['translations']
        except (ValueError, KeyError, OSError):
            continue
        if len(result) == len(texts):
            return dict(zip(texts, result))
    raise CommandError(f'translation failed for a batch starting with {texts[0][:40]!r}')


def translated(saved, key, model):
    # The saved run or analysis in English: role and stakeholder names first, so every later batch uses the same English names.
    names = list(dict.fromkeys([role['name'] for role in saved['analysis']['roles']] + saved['analysis'].get('other_stakeholders', [])))
    done = ask(names, '', key, model)
    glossary = '\n'.join(f'{ko} = {en}' for ko, en in done.items())
    todo = [text for text in dict.fromkeys(strings(saved)) if text not in done]
    with ThreadPoolExecutor(6) as pool:
        for part in pool.map(lambda batch: ask(batch, glossary, key, model), [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]):
            done.update(part)
    return translate(saved, done), len(done)


class Command(BaseCommand):
    help = 'Translates the saved demo runs (data/demo/<key>.json) into English (data/demo/<key>.en.json), which the demo plays in English.'

    def add_arguments(self, parser):
        parser.add_argument('keys', nargs='*', help='Demo document keys; all when omitted.')

    def handle(self, *args, keys, **options):
        if transport.dummy_mode():
            raise CommandError('Set POLICYLENS_DUMMY=0: translation needs the real model.')
        key, model = transport.configuration()
        folder = settings.BASE_DIR / 'data' / 'demo'
        for doc in [doc for doc in DEMO_DOCS if not keys or doc['key'] in keys]:
            english, count = translated(json.loads((folder / f'{doc["key"]}.json').read_text(encoding='utf-8')), key, model)
            (folder / f'{doc["key"]}.en.json').write_text(json.dumps({**english, 'translated_from': f'{doc["key"]}.json'}, ensure_ascii=False), encoding='utf-8')
            self.stdout.write(f'{doc["key"]}: {count} strings translated')
