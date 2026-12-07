import math
import re
from datetime import date
from django.db import connection
from ...models import Chunk, Source
from . import embedding
from .chunks import literal, wants_chunks
from .documents import clean

MAX_EVIDENCE = 5
WORD_FIRST = 4  # 2026-11-30 eval_retrieval, 144 judged sources, recall/precision at 3, 4, 5: person's words .47/.69 .46/.67 .44/.63, model's terms .40/.57 .44/.61 .47/.65.
CANDIDATES = 30
MIN_SIMILARITY = 0.55  # 2026-11-30: the 5th-best chunk's median similarity was 0.576 and the 30th's 0.519; tune with eval_retrieval.
EXCERPT, LEAD = 400, 100
TITLE_BONUS = 0.1  # 2026-11-30 eval_retrieval: picked from 0.02-0.3; with all 110 judged sources recall is 0.38 without, 0.58 at 0.1.
EDITION, HEAD = re.compile(r"[’'‘]?\d+\s*(년도|년|차|회)?"), 100  # HEAD: the title sits in the first hundred characters of the first page.
RARE_SHARE, RARE_FLOOR = 0.05, 3  # A word in at most 5% of the sources (or three, for a small corpus) names something specific.


def compact(text):
    # Spaces removed, so a word still matches PDF text that split it ('수 혜 자'), and in one case so the database can match it.
    return re.sub(r'\s+', '', text).lower()


def pattern(token):
    # PDF text often splits Korean words with spaces, so a token matches across whitespace.
    # A Latin letter on either side means it sits inside another word: AI is not the ai in gmail or in a URL.
    return re.compile(r'(?<![A-Za-z])' + r'\s*'.join(map(re.escape, token)) + r'(?![A-Za-z])', re.IGNORECASE)


def related(upload, terms, as_of, start, issue=''):
    # Evidence for one issue. Word matching finds the exact words (휴학생, a programme's name), vector search the same rule in other words (원가구 for 부모 소득);
    # the first WORD_FIRST come from words and vectors fill the rest. Five from words scored best on the model's terms, but the judged sources
    # favour word matches (a source on the same programme counts), so one place stays with vectors.
    # Vectors only once the model is in memory on PostgreSQL; words alone otherwise (SQLite, tests, just after a restart).
    words = lexical(upload, terms, as_of, start)
    if not (embedding.enabled() and embedding.loaded()):
        return words
    vector = literal(embedding.encode([f"{issue} {' '.join(terms)}".strip()])[0])
    vectors = nearest(upload, vector, as_of, start, terms)
    # A source words found shows its chunk nearest the issue, not the first place a search word appears
    # (run 14: an issue on 노무제공자 got a news lead on heatwaves, while the same news covered 노무제공자 insurance further down).
    clauses = nearest_chunks(vector, [e['source_id'] for e in words])
    words = [{**e, 'page': clauses[e['source_id']].page, 'excerpt': clause_text(clauses[e['source_id']])[:EXCERPT]} if e['source_id'] in clauses else e
             for e in words]
    merged = []
    for e in words[:WORD_FIRST] + vectors + words[WORD_FIRST:]:
        if e['source_id'] not in {m['source_id'] for m in merged}:
            merged.append(e)
    return [{**e, 'id': f'E{start + number}'} for number, e in enumerate(merged[:MAX_EVIDENCE])]


def own_document(source, own, first):
    # The reviewed document never comes back as its own evidence, nor the same news uploaded as a PDF, whose headline opens it.
    # Only the opening counts: a notice's first page also names the programmes it may not be combined with (희망두배 lists 청년일자리도약장려금).
    # Titles are compared without brackets and marks: the PDF writes 「희망두배 청년통장」 where the stored title has none.
    bare = lambda text: re.sub(r'[^0-9a-z가-힣]', '', text.lower())
    return clean(''.join(source.pages)) == own or (len(source.title) >= 10 and bare(source.title) in bare(first[:HEAD]))


def programme(text):
    # A title without its year and round ('2025년', '26년 2차', '’25'), so two rounds of one programme compare equal.
    return re.sub(r'[^가-힣a-z]', '', EDITION.sub('', text.lower()))


def other_edition(source, first):
    # Another round of the reviewed programme: its title, year stripped, and its issuer's region head the reviewed document. Its rules may have changed since.
    # The region keeps 당진시's 청년도전지원사업 from passing as a round of 인천's.
    head, name, region = first[:HEAD], programme(source.title), compact(re.split(r'[·\s]', source.issuer.strip())[0]) if source.issuer.strip() else ''
    return len(name) >= 6 and name in programme(head) and len(region) >= 2 and region in head


def evidence_of(number, source, page, excerpt, first=''):
    return {'id': f'E{number}', 'source_id': source.doc_id, 'page': page, 'kind': source.get_kind_display(), 'title': source.title,
            'issuer': source.issuer, 'version': source.version, 'published_on': str(source.published_on or ''),
            'source_url': source.source_url, 'excerpt': excerpt[:EXCERPT], 'edition': other_edition(source, first)}


def clause_text(chunk):
    # A chunk is about 180 characters; the next one on the page (or the one before) gives the model the context the old 400-character excerpt had.
    neighbour = Chunk.objects.filter(source_id=chunk.source_id, page=chunk.page, order__in=(chunk.order + 1, chunk.order - 1)).order_by('-order').first()
    return f'{chunk.text}\n\n{neighbour.text}' if neighbour and neighbour.order > chunk.order else f'{neighbour.text}\n\n{chunk.text}' if neighbour else chunk.text


def nearest_chunks(vector, doc_ids):
    # The chunk of each given source nearest the query; a source without embedded chunks is left out.
    if not doc_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute('SELECT DISTINCT ON (c.source_id) s.doc_id, c.id FROM server_chunk c JOIN server_source s ON s.id = c.source_id '
                       'WHERE s.doc_id = ANY(%s) AND c.embedding IS NOT NULL ORDER BY c.source_id, c.embedding <=> %s::halfvec', [list(doc_ids), vector])
        pairs = cursor.fetchall()
    chunks = Chunk.objects.in_bulk([pk for _, pk in pairs])
    return {doc_id: chunks[pk] for doc_id, pk in pairs}


def nearest(upload, vector, as_of, start, terms=()):
    # pgvector compares the query vector (a literal()) with every chunk; tens of thousands of halfvec rows need no index.
    # The best chunk of each source first, so one long document (or the uploaded one) cannot fill every candidate.
    # Words find the programme, meaning finds the clause: each search term in a source's title adds TITLE_BONUS to its similarity.
    # The titles are matched once per source, after its best chunk is picked (per chunk took 64 ms against 24 ms, 2026-11-30).
    words = [word.replace('%', '').replace('_', '') for word in dict.fromkeys(map(compact, terms)) if len(word) > 1]
    sql = ('SELECT best.id, best.source_id, 1 - distance FROM (SELECT DISTINCT ON (c.source_id) c.id, c.source_id, c.embedding <=> %s::halfvec AS distance '
           'FROM server_chunk c JOIN server_source s ON s.id = c.source_id WHERE c.embedding IS NOT NULL'
           + (" AND s.published_on <= %s AND s.kind = 'policy'" if as_of else '') + ' ORDER BY c.source_id, distance) best JOIN server_source s ON s.id = best.source_id '
           "ORDER BY distance - %s * (SELECT count(*) FROM unnest(%s::text[]) word WHERE replace(lower(s.title), ' ', '') LIKE '%%' || word || '%%') LIMIT %s")
    with connection.cursor() as cursor:
        cursor.execute(sql, [vector, *([as_of] if as_of else []), TITLE_BONUS, words, CANDIDATES])
        hits = [(pk, source_id) for pk, source_id, similarity in cursor.fetchall() if similarity >= MIN_SIMILARITY]
    chunks, sources = Chunk.objects.in_bulk([pk for pk, _ in hits]), Source.objects.in_bulk({source_id for _, source_id in hits})
    own, first = clean(''.join(upload)), compact(upload[0]) if upload else ''
    evidence, seen = [], set()
    for pk, source_id in hits:
        source, chunk = sources[source_id], chunks[pk]
        # One excerpt per source, and one news story per headline: ministries often publish the same news under the same headline.
        # Other sources keep theirs: 대전, 당진 and 청주 each list a service titled '청년도전지원사업'.
        headline = source.title if source.doc_id.startswith('briefing-') else source_id
        if source_id in seen or headline in seen or own_document(source, own, first):
            continue
        seen |= {source_id, headline}
        evidence.append(evidence_of(start + len(evidence), source, chunk.page, clause_text(chunk), first))
        if len(evidence) == MAX_EVIDENCE:
            break
    return evidence


def lexical(upload, terms, as_of, start):
    # Evidence for one issue: sources that share a specific word with its search terms, rarest matches first.
    # shortcut: word matching cannot tell a rare off-topic word from an on-topic one (정성평가 in a bank rating vs 청년일경험),
    # and its matches take the first WORD_FIRST places in related(); rerun eval_retrieval if the issues step's search terms change.
    # The model often writes phrases ('청년월세 필수서류 보완') that no source holds whole, so each spaced word is matched on its own.
    words = list(dict.fromkeys(word for word in map(compact, ' '.join(terms).split()) if len(word) > 1))
    base = Source.objects.all()
    if as_of:  # Evaluation must not read what happened later, or the opinions it is scored against.
        base = base.filter(published_on__lte=as_of, kind='policy')
    # One indexed lookup per word (pg_trgm on PostgreSQL) names the sources holding it, so page text is read only for the few that can rank.
    # Reading every candidate's pages took 1.8 seconds a turn on VibeHub.
    total = base.count()
    holders = {word: set(base.filter(search_text__contains=word).values_list('pk', flat=True)) for word in words}
    rare = [word for word in words if 0 < len(holders[word]) <= max(total * RARE_SHARE, RARE_FLOOR)]
    if not rare:
        return []
    own, first = clean(''.join(upload)), compact(upload[0]) if upload else ''
    weight = {word: math.log(total / len(holders[word])) if holders[word] else 0 for word in words}
    today = date.fromisoformat(str(as_of or date.today()))
    # One scoring rule for the bound and the exact score, so changing it cannot make the early stop below drop a source.
    points = lambda inside, titled, published_on: (sum(weight[word] for word in inside) + sum(weight[word] for word in titled)
                                                   + (0.5 if published_on and 0 <= (today - published_on).days <= 365 else 0))
    # An upper bound of each score: a match in search_text may sit only in the issuer or inside a Latin word, which the exact count below drops.
    bound = {pk: points([word for word in words if pk in holders[word]], [word for word in words if pk in holders[word] and word in compact(title)], published_on)
             for pk, title, published_on in base.filter(pk__in=set().union(*(holders[word] for word in rare))).values_list('pk', 'title', 'published_on')}
    scored = []
    for pk in sorted(bound, key=lambda pk: -bound[pk]):
        if len(scored) >= MAX_EVIDENCE and bound[pk] <= scored[MAX_EVIDENCE - 1][0]:
            break  # No later source can outrank the fifth.
        source = base.get(pk=pk)
        # Vector search only reaches the news that has chunks, so word search keeps to the same youth news.
        # shortcut: other news is read before it is skipped (at most 0.26 s a turn with 5,245 such news, 2026-11-30); filter it in the query if news keeps growing.
        if own_document(source, own, first) or not wants_chunks(source):
            continue
        found = [word for word in words if any(pattern(word).search(text) for text in [source.title, *source.pages])]
        if not set(found) & set(rare):  # The database match may sit inside a longer Latin word (ai in gmail).
            continue
        score = points(found, [word for word in found if pattern(word).search(source.title)], source.published_on)
        scored.append((score, source, found))
        scored.sort(key=lambda hit: -hit[0])
    evidence = []
    for number, (_, source, found) in enumerate(scored[:MAX_EVIDENCE]):
        # The rare words place the excerpt: a common one ('지원', in 4,304 of 6,223 sources) sits in almost every headline and would open it there.
        specific = [word for word in found if word in rare]
        count = lambda text, words: sum(1 for word in words if pattern(word).search(text))
        page, text = max(enumerate(source.pages, 1), key=lambda pair: (count(pair[1], specific), count(pair[1], found)))
        at = min((match.start() for word in specific if (match := pattern(word).search(text))), default=0)
        opening = max(0, at - LEAD)
        evidence.append(evidence_of(start + number, source, page, text[opening:opening + EXCERPT], first))
    return evidence
