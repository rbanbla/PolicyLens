import datetime
import hashlib
import json
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from server.integrations.transport import setting

API = 'https://api.odcloud.kr/api/gov24/v3/'
PREFIX = 'gov24-'
PAGE_FIELDS = ['서비스명', '소관기관명', '서비스목적', '지원대상', '선정기준', '지원내용', '지원유형', '신청방법', '신청기한',
               '접수기관명', '구비서류', '문의처', '법령', '자치법규', '행정규칙', '온라인신청사이트URL']
LICENSE = '공공데이터포털 행정안전부_대한민국 공공서비스(혜택) 정보 OpenAPI(개발계정). 이용허락범위는 확인하지 않음'
NOTES = '2026-11-18 사용자가 보조금24 청년 서비스의 수집과 모델 전송을 승인. 내부 참고와 발췌 표시 용도, 재배포 없음. 법률 검토 아님.'


def fetch(path, key):
    rows, page = [], 1
    while True:
        with urlopen(f'{API}{path}?' + urlencode({'serviceKey': key, 'page': page, 'perPage': 1000}), timeout=120) as response:
            data = json.load(response)
        rows += data['data']
        if not data['data'] or len(rows) >= data['totalCount']:
            return rows
        page += 1


class Command(BaseCommand):
    help = '보조금24 공공서비스 중 청년 대상 서비스를 받아 data/에 저장하고 documents.jsonl의 보조금24 행을 바꾼다.'

    def handle(self, *args, **options):
        key = setting('GOV24_KEY')
        if not key:
            raise CommandError('GOV24_KEY가 없습니다.')
        listed, details = fetch('serviceList', key), {row['서비스ID']: row for row in fetch('serviceDetail', key)}
        # Django falls back to America/Chicago without TIME_ZONE; record the Korean date the data was taken.
        data, today = settings.BASE_DIR / 'data', datetime.datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        raw = data / 'raw' / f'gov24-{today}'
        raw.mkdir(parents=True, exist_ok=True)
        (raw / 'serviceList.json').write_text(json.dumps(listed, ensure_ascii=False), encoding='utf-8')
        (raw / 'serviceDetail.json').write_text(json.dumps(list(details.values()), ensure_ascii=False), encoding='utf-8')

        rows = []
        for item in listed:
            detail = details.get(item['서비스ID'])
            if not detail or '청년' not in ''.join(item.get(name) or '' for name in ('서비스명', '지원대상', '서비스목적요약')):
                continue
            text = '\n'.join(f'{name}: {detail[name]}' for name in PAGE_FIELDS if detail.get(name)).replace('\r\n', '\n')
            doc_id = PREFIX + item['서비스ID']
            folder = data / 'processed' / doc_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'pages.json').write_text(json.dumps([{'page': 1, 'text': text}], ensure_ascii=False), encoding='utf-8')
            rows.append({
                'doc_id': doc_id, 'kind': 'policy', 'topic': item.get('서비스분야') or '', 'country': 'KR', 'title': detail['서비스명'],
                'issuer': detail.get('소관기관명') or '', 'doc_type': '공공서비스 안내', 'version': f'보조금24 수정 {detail.get("수정일시")}',
                'published_on': detail.get('수정일시'), 'language': 'ko', 'source_url': item['상세조회URL'], 'retrieved_at': today,
                'sha256': hashlib.sha256(text.encode()).hexdigest(), 'license': LICENSE, 'external_send_ok': True,
                'gate': {'technical': 'pass' if detail.get('지원대상') and detail.get('지원내용') else 'hold', 'rights': 'pass', 'content': 'pending'},
                'notes': NOTES})

        reviewed = data / 'reviewed' / 'documents.jsonl'
        kept = [line for line in reviewed.read_text(encoding='utf-8').splitlines()
                if line.strip() and not json.loads(line)['doc_id'].startswith(PREFIX)]
        reviewed.write_text('\n'.join(kept + [json.dumps(row, ensure_ascii=False) for row in rows]) + '\n', encoding='utf-8')
        self.stdout.write(f'보조금24 {len(listed)}건 중 청년 서비스 {len(rows)}건 기록. load_sources로 적재한다.')
