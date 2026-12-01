import gzip
import hashlib
import json
import numpy
from django.conf import settings
from django.core.management.base import BaseCommand
from server.agents.tools.chunks import replace_chunks, wants_chunks
from server.agents.tools.sources import compact
from server.models import Source

BATCH = 500
FIELDS = ('kind', 'title', 'issuer', 'version', 'source_url', 'published_on', 'pages', 'search_text', 'digest')
PROBE = '청년 월세 지원 대상의 소득 기준'  # embed_sources saves its vector; the server compares its own, so laptop and server vectors are known to agree.


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def briefing(path):
    # Policy briefing news written by collect_briefing, which judges the technical and rights gates itself.
    if not path.exists():
        return []
    with gzip.open(path, 'rt', encoding='utf-8') as lines:
        return [json.loads(line) for line in lines if line.strip()]


def passed(row):
    return row['gate']['technical'] == 'pass' and row['gate']['rights'] == 'pass'


def briefing_fields(row):
    # A collect_briefing row as Source fields; the server's own refresh builds news the same way.
    return {'kind': row['kind'], 'title': row['title'], 'issuer': row['issuer'], 'version': row['version'],
            'source_url': row['source_url'], 'published_on': row['published_on'] or None, 'pages': [row['text']]}


def with_digest(fields):
    fields['search_text'] = compact(' '.join([fields['title'], fields['issuer'], *fields['pages']]))
    fields['digest'] = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return fields


def collect(data):
    # Every document, opinion and news row that passed its gates, as the Source fields it loads into.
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
        if passed(row):
            loaded[row['doc_id']] = briefing_fields(row)
    return {doc_id: with_digest(fields) for doc_id, fields in loaded.items()}


def saved_vectors(data):
    # embed_sources writes the chunk hashes in order and their float16 vectors in files of at most 20,000 rows (no file near GitHub's 100MB).
    folder = data / 'reviewed' / 'chunks'
    if not (folder / 'hashes.json').exists():
        return {}
    hashes = json.loads((folder / 'hashes.json').read_text(encoding='utf-8'))
    vectors = numpy.concatenate([numpy.load(path) for path in sorted(folder.glob('vectors-*.npy'))]) if hashes else []
    return dict(zip(hashes, vectors))


class Command(BaseCommand):
    help = 'data/reviewed의 검수 통과 자료를 서버 자료로 적재한다.'

    def handle(self, *args, **options):
        data = settings.BASE_DIR / 'data'
        loaded = collect(data)
        # The container loads on every start, so only new and changed rows are written.
        stored = dict(Source.objects.values_list('doc_id', 'digest'))
        created = Source.objects.bulk_create([Source(doc_id=doc_id, **fields) for doc_id, fields in loaded.items() if doc_id not in stored], batch_size=BATCH)
        changed = Source.objects.in_bulk([doc_id for doc_id, fields in loaded.items() if stored.get(doc_id, fields['digest']) != fields['digest']], field_name='doc_id')
        for doc_id, source in changed.items():
            for name in FIELDS:
                setattr(source, name, loaded[doc_id][name])
        Source.objects.bulk_update(changed.values(), FIELDS, batch_size=BATCH)
        # A document that lost its gate must stop reaching the model. News the server fetched itself is in no file and stays.
        in_file = {row['doc_id'] for row in briefing(data / 'reviewed' / 'briefing.jsonl.gz')}
        stale = [doc_id for doc_id in stored if doc_id not in loaded and (doc_id in in_file or not doc_id.startswith('briefing-'))]
        for start in range(0, len(stale), BATCH):
            Source.objects.filter(doc_id__in=stale[start:start + BATCH]).delete()
        # New and changed sources get fresh chunks; so does any wanted source left without them (the first load after the chunk table appeared).
        # Only ids are kept and sources are read back in batches: holding every page twice peaked at 464MB in a 512MB container.
        summary = f'서버 자료 {len(loaded)}건 적재 (새 자료 {len(created)}, 바뀐 자료 {len(changed)}, 지운 자료 {len(stale)}'
        rebuild = {source.pk for source in [*created, *changed.values()]}
        del loaded, created, changed
        targets = sorted(rebuild | set(Source.objects.filter(chunks__isnull=True).values_list('pk', flat=True)))
        vectors = saved_vectors(data) if targets else {}
        count = 0
        for start in range(0, len(targets), BATCH):
            for source in Source.objects.filter(pk__in=targets[start:start + BATCH]):
                if source.pk in rebuild or wants_chunks(source):
                    count += replace_chunks(source, vectors)
        self.stdout.write(f'{summary}, 새 조항 {count})')
