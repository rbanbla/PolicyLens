import gzip
import hashlib
import json
from django.conf import settings
from django.core.management.base import BaseCommand
from server.agents.tools.sources import compact
from server.models import Source

BATCH = 500
FIELDS = ('kind', 'title', 'issuer', 'version', 'source_url', 'published_on', 'pages', 'search_text', 'digest')


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def briefing(path):
    # Policy briefing news written by collect_briefing, which judges the technical and rights gates itself.
    if not path.exists():
        return []
    with gzip.open(path, 'rt', encoding='utf-8') as lines:
        return [json.loads(line) for line in lines if line.strip()]


class Command(BaseCommand):
    help = 'data/reviewed의 검수 통과 자료를 서버 자료로 적재한다.'

    def handle(self, *args, **options):
        data = settings.BASE_DIR / 'data'
        loaded = {}
        for doc in rows(data / 'reviewed' / 'documents.jsonl'):
            if doc['gate']['technical'] == 'pass' and doc['gate']['rights'] == 'pass' and doc['external_send_ok']:
                # PostgreSQL cannot store NUL, which PDF text sometimes carries.
                pages = [page['text'].replace('\x00', '') for page in json.loads((data / 'processed' / doc['doc_id'] / 'pages.json').read_text(encoding='utf-8'))]
                loaded[doc['doc_id']] = {'kind': doc['kind'], 'title': doc['title'], 'issuer': doc['issuer'], 'version': doc['version'],
                                         'source_url': doc['source_url'], 'published_on': doc['published_on'] or None, 'pages': pages}
        for opinion in rows(data / 'reviewed' / 'opinions.jsonl'):
            parent = loaded.get(opinion['doc_id'])
            if parent and opinion['review_status'] == 'reviewed':
                loaded[opinion['opinion_id']] = {'kind': 'opinion', 'title': f'{parent["title"]} 관련 {opinion["source_type"]}',
                                                 'issuer': opinion['author_group'], 'version': opinion['submitted_on'],
                                                 'source_url': opinion['source_url'], 'published_on': opinion['submitted_on'] or None,
                                                 'pages': [opinion['text']]}
        for row in briefing(data / 'reviewed' / 'briefing.jsonl.gz'):
            if row['gate']['technical'] == 'pass' and row['gate']['rights'] == 'pass':
                loaded[row['doc_id']] = {'kind': row['kind'], 'title': row['title'], 'issuer': row['issuer'], 'version': row['version'],
                                         'source_url': row['source_url'], 'published_on': row['published_on'] or None, 'pages': [row['text']]}
        for fields in loaded.values():
            fields['search_text'] = compact(' '.join([fields['title'], fields['issuer'], *fields['pages']]))
            fields['digest'] = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        # The container loads on every start, so only new and changed rows are written.
        stored = dict(Source.objects.values_list('doc_id', 'digest'))
        Source.objects.bulk_create([Source(doc_id=doc_id, **fields) for doc_id, fields in loaded.items() if doc_id not in stored], batch_size=BATCH)
        changed = Source.objects.in_bulk([doc_id for doc_id, fields in loaded.items() if stored.get(doc_id, fields['digest']) != fields['digest']], field_name='doc_id')
        for doc_id, source in changed.items():
            for name in FIELDS:
                setattr(source, name, loaded[doc_id][name])
        Source.objects.bulk_update(changed.values(), FIELDS, batch_size=BATCH)
        # A document that lost its gate must stop reaching the model.
        stale = [doc_id for doc_id in stored if doc_id not in loaded]
        for start in range(0, len(stale), BATCH):
            Source.objects.filter(doc_id__in=stale[start:start + BATCH]).delete()
        self.stdout.write(f'서버 자료 {len(loaded)}건 적재 (새 자료 {len(loaded) - len(stored) + len(stale)}, 바뀐 자료 {len(changed)}, 지운 자료 {len(stale)})')
