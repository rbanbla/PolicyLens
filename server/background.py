import datetime
import logging
import threading
import time
import numpy
from django.conf import settings
from django.db import close_old_connections
from zoneinfo import ZoneInfo
from server.agents.tools import embedding
from server.agents.tools.chunks import fill_missing, replace_chunks
from server.agents.tools.documents import read_pages
from server.integrations import transport
from server.integrations.policy_suggest import news_window, newest_youth_policies
from server.management.commands import build_demo, translate_demo  # Modules, not names: build_demo imports this module back.
from server.management.commands.collect_briefing import row, today
from server.management.commands.load_sources import PROBE, briefing_fields, passed, with_digest
from server.models import ReviewRun, SavedPolicy, Source

logger = logging.getLogger(__name__)
SEOUL = ZoneInfo('Asia/Seoul')
SAVED = 5  # Policies the home page offers.
BUILDER = 'policy-build'  # Owner of the runs a build makes; they are deleted once the build is saved.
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


def prepare_policies():
    # The home page's newest youth policies, each run in full for every role and translated once, so a visitor replays them without the model.
    # A policy that left the newest five is deleted first (the home page fills its place live meanwhile); a failed build is logged
    # and tried again on the next round.
    policies = newest_youth_policies(k=SAVED)
    if not policies:
        return  # An empty answer keeps what is saved rather than emptying the home page.
    SavedPolicy.objects.exclude(pk__in=[policy['id'] for policy in policies]).delete()
    known = set(SavedPolicy.objects.values_list('id', flat=True))
    for rank, policy in enumerate(policies):
        if policy['id'] in known:
            SavedPolicy.objects.filter(pk=policy['id']).update(rank=rank)
            for untranslated in SavedPolicy.objects.filter(pk=policy['id'], data_en__isnull=True):
                english = in_english(untranslated.data, policy['id'])  # Its translation failed last time: try again.
                if english:
                    SavedPolicy.objects.filter(pk=policy['id']).update(data_en=english, title_en=english['title'])
            continue
        try:
            data = build_demo.build(policy['title'], read_pages(None, policy['text']), BUILDER, policy['id'], logger.info)
        except Exception:
            logger.exception('saving policy %s failed', policy['id'])
            continue
        finally:
            ReviewRun.objects.filter(owner=BUILDER).delete()
        english = in_english(data, policy['id'])
        SavedPolicy.objects.create(id=policy['id'], rank=rank, title=policy['title'], title_en=english['title'] if english else '', category=policy['category'],
                                   hue=policy['hue'], approved=policy['approved'].date(), text=policy['text'], data=data, data_en=english)
        logger.info('saved policy %s', policy['id'])


def in_english(data, policy_id):
    # The saved runs translated as manage.py translate_demo does; None in dummy mode or when it fails, and English visitors get the Korean run.
    if transport.dummy_mode():
        return None
    try:
        return translate_demo.translated(data, *transport.configuration())[0]
    except Exception:
        logger.exception('translating policy %s failed', policy_id)
        return None


def daily(startup=False):
    # One round: the news and vectors, then the saved policies. At startup the policies are made only when fewer than five are saved
    # (a first deploy, or a build a restart cut short); otherwise they wait for 06:00.
    cycle()
    close_old_connections()
    try:
        if not startup or SavedPolicy.objects.count() < SAVED:
            prepare_policies()
    except Exception:
        logger.exception('saving the newest policies failed')
    close_old_connections()


def seconds_until_six(now=None):
    now = now or datetime.datetime.now(SEOUL)
    six = now.replace(hour=6, minute=0, second=0, microsecond=0)
    return ((six if six > now else six + datetime.timedelta(days=1)) - now).total_seconds()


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
    daily(startup=True)
    while True:
        time.sleep(seconds_until_six())
        daily()


def start():
    # Called once from wsgi, so management commands and tests never start it.
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=run, name='policylens-background', daemon=True).start()
