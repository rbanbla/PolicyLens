import json
import numpy
from django.conf import settings
from django.core.management.base import BaseCommand
from server.agents.tools import embedding
from server.agents.tools.chunks import split, text_hash, wants_chunks
from server.management.commands.load_sources import PROBE, collect, saved_vectors
from server.models import Source

SHARD = 20000  # 20,000 x 768 float16 is about 30MB per file.


class Command(BaseCommand):
    help = '서버 자료를 조항으로 나눠 임베딩하고 data/reviewed/chunks에 쓴다(노트북에서 실행, 바뀐 조항만 새로 계산).'

    def handle(self, *args, **options):
        data = settings.BASE_DIR / 'data'
        saved = saved_vectors(data)
        texts = {}
        for doc_id, fields in collect(data).items():
            if wants_chunks(Source(doc_id=doc_id, title=fields['title'], pages=fields['pages'])):
                texts.update((text_hash(text), text) for _, text in split(fields['pages']))
        missing = [key for key in texts if key not in saved]
        fresh = {}
        for start in range(0, len(missing), 1000):
            batch = missing[start:start + 1000]
            fresh.update(zip(batch, embedding.encode([texts[key] for key in batch])))
            self.stdout.write(f'{start + len(batch)}/{len(missing)} 조항 임베딩')
        folder = data / 'reviewed' / 'chunks'
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob('vectors-*.npy'):
            old.unlink()
        hashes = list(texts)  # Only chunks of the current sources are kept.
        vectors = numpy.array([saved[key] if key in saved else fresh[key] for key in hashes], dtype=numpy.float16).reshape(-1, embedding.DIM)
        for number, start in enumerate(range(0, len(hashes), SHARD)):
            numpy.save(folder / f'vectors-{number:03d}.npy', vectors[start:start + SHARD])
        (folder / 'hashes.json').write_text(json.dumps(hashes), encoding='utf-8')
        numpy.save(folder / 'probe.npy', embedding.encode([PROBE])[0].astype(numpy.float16))
        self.stdout.write(f'조항 {len(hashes)}개 (새로 임베딩 {len(missing)}개, 재사용 {len(hashes) - len(missing)}개)')
