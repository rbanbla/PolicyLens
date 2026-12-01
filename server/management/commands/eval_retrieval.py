import json
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from server.agents.tools import embedding, sources
from server.agents.tools.chunks import literal
from server.models import Source


def hit_at_5(found, relevant):
    # 1 when any of the top five is a source a person marked relevant.
    return int(bool(set(found[:5]) & set(relevant)))


def recall_at_5(found, relevant):
    return len(set(found[:5]) & set(relevant)) / len(relevant)


class Command(BaseCommand):
    help = ('data/reviewed/retrieval_gold.jsonl의 쟁점마다 낱말 검색, 벡터 검색, 둘을 섞은 검색의 상위 5건 적중률을 비교한다. '
            '각 행: {"doc_id": 검토한 문서, "issue": 쟁점 문장과 인용 구절, "terms": [검색어], "model_terms": [서비스 모델이 쓴 검색어, 선택], "relevant": [doc_id]}. '
            '모든 행에 model_terms가 있으면 그 검색어로도 잰다. 벡터 검색은 PostgreSQL과 모델이 있을 때만 잰다.')

    def add_arguments(self, parser):
        parser.add_argument('--min-similarity', type=float, action='append', help='벡터 검색 기준값(여러 번 줄 수 있음)')

    def handle(self, min_similarity, **options):
        path = settings.BASE_DIR / 'data' / 'reviewed' / 'retrieval_gold.jsonl'
        if not path.exists():
            raise CommandError(f'{path}가 없습니다. 사람이 표시한 정답을 먼저 만드세요.')
        gold = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        ids = lambda found: [item['source_id'] for item in found]
        # The reviewed document is left out of its own results, as in a real review.
        pages = {source.doc_id: source.pages for source in Source.objects.filter(doc_id__in=[row.get('doc_id') for row in gold])}
        uploads = [pages.get(row.get('doc_id'), ['']) for row in gold]
        # The service model writes phrases ('청년월세 필수서류 보완'), not the short words a person picks: before word search split them (2026-11-30),
        # mixed recall was 0.47 on a person's words and 0.39 on the model's.
        kinds = [('terms', '')] + ([('model_terms', ', 모델 검색어')] if all('model_terms' in row for row in gold) else [])
        results = {f'낱말 검색{label}': [ids(sources.lexical(upload, row[key], None, 1)) for upload, row in zip(uploads, gold)] for key, label in kinds}
        if embedding.enabled():
            embedding.encode(['예열'])
            for threshold in min_similarity or [sources.MIN_SIMILARITY]:
                sources.MIN_SIMILARITY = threshold
                for key, label in kinds:
                    results[f'벡터 검색 {threshold}{label}'] = [ids(sources.nearest(upload, literal(embedding.encode([f"{row['issue']} {' '.join(row[key])}"])[0]), None, 1, row[key]))
                                                            for upload, row in zip(uploads, gold)]
                    results[f'섞은 검색 {threshold}{label}'] = [ids(sources.related(upload, row[key], None, 1, issue=row['issue'])) for upload, row in zip(uploads, gold)]
        for name, found in results.items():
            hits = sum(hit_at_5(f, row['relevant']) for f, row in zip(found, gold))
            recall = sum(recall_at_5(f, row['relevant']) for f, row in zip(found, gold)) / len(gold)
            precision = sum(len(set(f[:5]) & set(row['relevant'])) / len(f[:5]) for f, row in zip(found, gold) if f) / len(gold)
            empty = sum(1 for f in found if not f)
            self.stdout.write(f'{name}: 상위 5건 적중 {hits}/{len(gold)}, 평균 재현율 {recall:.2f}, 평균 정밀도 {precision:.2f}, 결과 없음 {empty}건')
