import math
import re
from datetime import date
from functools import reduce
from operator import or_
from django.db.models import Count, Q
from ...models import Source
from .documents import clean

MAX_EVIDENCE = 5
EXCERPT, LEAD = 400, 100
RARE_SHARE, RARE_FLOOR = 0.05, 3  # A word in at most 5% of the sources (or three, for a small corpus) names something specific.


def compact(text):
    # Spaces removed, so a word still matches PDF text that split it ('수 혜 자'), and in one case so the database can match it.
    return re.sub(r'\s+', '', text).lower()


def pattern(token):
    # PDF text often splits Korean words with spaces, so a token matches across whitespace.
    # A Latin letter on either side means it sits inside another word: AI is not the ai in gmail or in a URL.
    return re.compile(r'(?<![A-Za-z])' + r'\s*'.join(map(re.escape, token)) + r'(?![A-Za-z])', re.IGNORECASE)


def related(upload, terms, as_of, start):
    # Evidence for one issue: sources that share a specific word with its search terms, rarest matches first.
    # shortcut: word matching cannot tell a rare off-topic word from an on-topic one (정성평가 in a bank rating vs 청년일경험),
    # so unrelated sources can fill the list when the corpus has nothing on the issue; move to embeddings once VibeHub allows an embedding model.
    words = list(dict.fromkeys(word for word in map(compact, terms) if len(word) > 1))
    base = Source.objects.all()
    if as_of:  # Evaluation must not read what happened later, or the opinions it is scored against.
        base = base.filter(published_on__lte=as_of, kind='policy')
    # One pass over the table counts every word; the turn waits on this.
    tally = base.aggregate(total=Count('pk'), **{f'w{index}': Count('pk', filter=Q(search_text__contains=word)) for index, word in enumerate(words)})
    total, counts = tally['total'], {word: tally[f'w{index}'] for index, word in enumerate(words)}
    rare = [word for word in words if 0 < counts[word] <= max(total * RARE_SHARE, RARE_FLOOR)]
    if not rare:
        return []
    own, first = clean(''.join(upload)), compact(upload[0]) if upload else ''
    weight = {word: math.log(total / counts[word]) if counts[word] else 0 for word in words}
    today = date.fromisoformat(str(as_of or date.today()))
    scored = []
    for source in base.filter(reduce(or_, (Q(search_text__contains=word) for word in rare))):
        # The reviewed document never comes back as its own evidence, nor the same news uploaded as a PDF.
        if clean(''.join(source.pages)) == own or (len(source.title) >= 10 and compact(source.title) in first):
            continue
        found = [word for word in words if any(pattern(word).search(text) for text in [source.title, *source.pages])]
        if not set(found) & set(rare):  # The database match may sit inside a longer Latin word (ai in gmail).
            continue
        recent = 0.5 if source.published_on and 0 <= (today - source.published_on).days <= 365 else 0
        score = sum(weight[word] for word in found) + sum(weight[word] for word in found if pattern(word).search(source.title)) + recent
        scored.append((score, source, found))
    scored.sort(key=lambda hit: -hit[0])
    evidence = []
    for number, (_, source, found) in enumerate(scored[:MAX_EVIDENCE]):
        page, text = max(enumerate(source.pages, 1), key=lambda pair: sum(1 for word in found if pattern(word).search(pair[1])))
        at = min((match.start() for word in found if (match := pattern(word).search(text))), default=0)
        opening = max(0, at - LEAD)
        evidence.append({'id': f'E{start + number}', 'source_id': source.doc_id, 'page': page, 'kind': source.get_kind_display(), 'title': source.title,
                         'issuer': source.issuer, 'version': source.version, 'published_on': str(source.published_on or ''),
                         'source_url': source.source_url, 'excerpt': text[opening:opening + EXCERPT]})
    return evidence
