import json
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from server.agents.tools import embedding, sources


def hit_at_5(found, relevant):
    # 1 when any of the top five is a source a person marked relevant.
    return int(bool(set(found[:5]) & set(relevant)))


def recall_at_5(found, relevant):
    return len(set(found[:5]) & set(relevant)) / len(relevant)


class Command(BaseCommand):
    help = ('data/reviewed/retrieval_gold.jsonl의 쟁점마다 낱말 검색과 벡터 검색의 상위 5건 적중률을 비교한다. '
            '각 행: {"issue": 쟁점 문장과 인용 구절, "terms": [검색어], "relevant": [doc_id]}. 벡터 검색은 PostgreSQL과 모델이 있을 때만 잰다.')

    def add_arguments(self, parser):
        parser.add_argument('--min-similarity', type=float, action='append', help='벡터 검색 기준값(여러 번 줄 수 있음)')

    def handle(self, min_similarity, **options):
        path = settings.BASE_DIR / 'data' / 'reviewed' / 'retrieval_gold.jsonl'
        if not path.exists():
            raise CommandError(f'{path}가 없습니다. 사람이 표시한 정답을 먼저 만드세요.')
        gold = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        ids = lambda found: [item['source_id'] for item in found]
        results = {'낱말 검색': [ids(sources.lexical([''], row['terms'], None, 1)) for row in gold]}
        if embedding.enabled():
            embedding.encode(['예열'])
            for threshold in min_similarity or [sources.MIN_SIMILARITY]:
                sources.MIN_SIMILARITY = threshold
                results[f'벡터 검색 {threshold}'] = [ids(sources.related([''], row['terms'], None, 1, issue=row['issue'])) for row in gold]
        for name, found in results.items():
            hits = sum(hit_at_5(f, row['relevant']) for f, row in zip(found, gold))
            recall = sum(recall_at_5(f, row['relevant']) for f, row in zip(found, gold)) / len(gold)
            empty = sum(1 for f in found if not f)
            self.stdout.write(f'{name}: 상위 5건 적중 {hits}/{len(gold)}, 평균 재현율 {recall:.2f}, 결과 없음 {empty}건')
