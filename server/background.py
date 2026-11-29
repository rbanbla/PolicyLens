import datetime
import logging
import threading
import time
import numpy
from django.conf import settings
from django.db import close_old_connections
from server.agents.tools import embedding
from server.agents.tools.chunks import fill_missing, replace_chunks
from server.integrations.policy_suggest import news_window
from server.management.commands.collect_briefing import row, today
from server.management.commands.load_sources import PROBE, briefing_fields, passed, with_digest
from server.models import Source

logger = logging.getLogger(__name__)
DAY = 24 * 60 * 60
_started = False


def refresh_briefing(day=None):
    # The last three days of policy briefing news, with the gates collect_briefing judges; news already stored is skipped.
    end = day or today()
    lines = [row(item) for item in news_window(end - datetime.timedelta(days=2), end)]
    known = set(Source.objects.filter(doc_id__in=[line['doc_id'] for line in lines]).values_list('doc_id', flat=True))
    added = 0
    for line in lines:
        if line['doc_id'] in known or not passed(line):
            continue
        replace_chunks(Source.objects.create(doc_id=line['doc_id'], **with_digest(briefing_fields(line))))
        added += 1
    return added


def cycle():
    # One round: new news, then vectors for every chunk still without one. A failure is logged and the next round tries again.
    close_old_connections()
    try:
        logger.info('policy briefing refresh: %s new', refresh_briefing())
    except Exception:
        logger.exception('policy briefing refresh failed')
    try:
        filled = 0
        while count := fill_missing():
            filled += count
        logger.info('chunk vectors filled: %s', filled)
    except Exception:
        logger.exception('chunk vector fill failed')
    close_old_connections()


def warm():
    # Loads the model before the first debate needs it, and checks the server's vectors against the laptop's.
    if not embedding.enabled():
        return
    vector = embedding.encode([PROBE])[0]
    probe = settings.BASE_DIR / 'data' / 'reviewed' / 'chunks' / 'probe.npy'
    if probe.exists():
        logger.info('embedding parity %.4f', float(vector @ numpy.load(probe).astype(numpy.float32)))


def run():
    try:
        warm()
    except Exception:
        logger.exception('embedding model failed to load; sources are found by word matching')
    while True:
        cycle()
        time.sleep(DAY)


def start():
    # Called once from wsgi, so management commands and tests never start it.
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=run, name='policylens-background', daemon=True).start()
