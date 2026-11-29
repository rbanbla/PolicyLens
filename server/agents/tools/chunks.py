import hashlib
import math
import re
from django.db import connection
from ...models import Chunk
from . import embedding

CHUNK_CHARS = 180  # About 128 tokens of Korean, the model's length (2026-11-30: 200 characters passed it 1.9% of the time).
MIN_CHUNK = 40  # A page with less than this (a page number, a header) carries no evidence.
YOUTH = re.compile('청년|대학생|청소년|사회초년|신혼')


def youth_related(title, pages):
    # Most policy briefing news is not about young people; only these are embedded.
    return bool(YOUTH.search(title + ''.join(pages)[:300]))


def wants_chunks(source):
    return not source.doc_id.startswith('briefing-') or youth_related(source.title, source.pages)


def split(pages):
    # Paragraphs are packed together up to CHUNK_CHARS; a longer one is cut into even pieces, so no tail is left too short to mean anything.
    parts = []
    for number, page in enumerate(pages, 1):
        current = ''
        for paragraph in page.split('\n\n'):
            if not paragraph.strip():
                continue
            count = math.ceil(len(paragraph) / CHUNK_CHARS)
            size = math.ceil(len(paragraph) / count)
            for piece in (paragraph[start:start + size] for start in range(0, len(paragraph), size)):
                joined = f'{current}\n\n{piece}' if current else piece
                if len(joined) <= CHUNK_CHARS:
                    current = joined
                    continue
                parts.append((number, current))
                current = piece
        if current:
            parts.append((number, current))
    return [(page, text) for page, text in parts if len(text.strip()) >= MIN_CHUNK]


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def literal(vector):
    return '[' + ','.join(f'{value:.5f}' for value in vector) + ']'


def replace_chunks(source, vectors=None):
    # Rebuilds a source's chunks; on PostgreSQL the vectors embed_sources made for the same texts are written with them.
    source.chunks.all().delete()
    if not wants_chunks(source):
        return 0
    rows = Chunk.objects.bulk_create([Chunk(source=source, page=page, order=order, text=text, text_hash=text_hash(text))
                                      for order, (page, text) in enumerate(split(source.pages))])
    if vectors and connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.executemany('UPDATE server_chunk SET embedding = %s::halfvec WHERE id = %s',
                               [(literal(vectors[row.text_hash]), row.pk) for row in rows if row.text_hash in vectors])
    return len(rows)


def fill_missing(limit=200):
    # Chunks without a vector (news the server fetched itself, or text embed_sources has not seen) get one here.
    if connection.vendor != 'postgresql':
        return 0
    with connection.cursor() as cursor:
        cursor.execute('SELECT id, text FROM server_chunk WHERE embedding IS NULL ORDER BY id LIMIT %s', [limit])
        rows = cursor.fetchall()
        if rows:
            vectors = embedding.encode([text for _, text in rows])
            cursor.executemany('UPDATE server_chunk SET embedding = %s::halfvec WHERE id = %s', [(literal(vector), pk) for vector, (pk, _) in zip(vectors, rows)])
    return len(rows)
