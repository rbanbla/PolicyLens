import datetime
import gzip
import json
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.management.base import BaseCommand
from server.integrations.policy_suggest import briefing_text, news_window, plain

FULL = 100  # news_window asks for 100 rows, so a window that returns them all may hold more.
MIN_TEXT = 200
KOGL = ('1', '2', '3', '4')


def fetch(start, end):
    try:
        return news_window(start, end)
    except Exception:
        return news_window(start, end)  # One more try; a second failure stops the command before anything is written.


def row(item):
    text, kogl = briefing_text(item), (item.findtext('KoglType') or '').strip()
    day = datetime.datetime.strptime(item.findtext('ApproveDate'), '%m/%d/%Y %H:%M:%S').date()
    return {'doc_id': f'briefing-{item.findtext("NewsItemId")}', 'kind': 'policy', 'title': plain(item.findtext('Title')),
            'issuer': item.findtext('MinisterCode') or '정책브리핑', 'version': f'정책브리핑 {day}', 'published_on': day.isoformat(),
            'source_url': item.findtext('OriginalUrl') or '', 'kogl_type': kogl,
            'license': f'정책브리핑 공공누리 제{kogl}유형' if kogl else '정책브리핑 공공누리 표시 없음', 'text': text,
            # Official government news: the gates are judged here, by text length and the 공공누리 type the item carries.
            'gate': {'technical': 'pass' if len(text) >= MIN_TEXT else 'hold', 'rights': 'pass' if kogl in KOGL else 'hold', 'content': 'auto'}}


class Command(BaseCommand):
    help = '정책브리핑 정책뉴스를 지난 기간만큼 받아 data/reviewed/briefing.jsonl.gz에 쓴다. 기술·권리 관문은 본문 길이와 공공누리 유형으로 자동 판정한다.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=730)

    def handle(self, days, **options):
        today = datetime.datetime.now(ZoneInfo('Asia/Seoul')).date()
        first, end, found = today - datetime.timedelta(days=days - 1), today, {}
        while end >= first:
            start = max(end - datetime.timedelta(days=2), first)
            items = fetch(start, end)
            if len(items) >= FULL and start < end:
                items = [item for offset in range((end - start).days + 1)
                         for item in fetch(start + datetime.timedelta(days=offset), start + datetime.timedelta(days=offset))]
            found.update((item.findtext('NewsItemId'), item) for item in items)
            self.stdout.write(f'{start} ~ {end}: {len(items)}건')
            end = start - datetime.timedelta(days=1)
        path = settings.BASE_DIR / 'data' / 'reviewed' / 'briefing.jsonl.gz'
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [row(item) for item in found.values()]
        with gzip.open(path, 'wt', encoding='utf-8') as out:
            out.write('\n'.join(json.dumps(line, ensure_ascii=False) for line in rows))
        passed = sum(1 for line in rows if line['gate']['technical'] == line['gate']['rights'] == 'pass')
        self.stdout.write(f'정책브리핑 {len(rows)}건 저장, 관문 통과 {passed}건')
