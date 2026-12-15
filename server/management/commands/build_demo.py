import json
from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand
from django.utils import timezone
from server import background
from server.agents.progress import is_complete
from server.agents.runner import advance, analyze, baseline, create_run
from server.agents.tools.documents import read_pages
from server.models import ReviewRun
from server.views import DEMO_DOCS

TRIES = 3  # A step whose answer fails validation after its repair round is asked again from the start this many times.


def retried(action, run):
    for attempt in range(TRIES):
        try:
            return action(run)
        except (ValueError, KeyError, TypeError, OSError):
            if attempt == TRIES - 1:
                raise
            run.refresh_from_db()


def build(title, pages, owner='demo-build', name='', log=print):
    # One full run per role of the document with the real model, in the format the demo plays back; the server saves the home page's policies the same way.
    first = create_run(owner, title, pages)
    retried(analyze, first)
    roles = []
    for index, role in enumerate(first.analysis['roles']):
        run = ReviewRun.objects.get(pk=first.pk)
        run.pk, run.selected_role, run.calls = None, index, []
        run._state.adding = True
        run.save()  # A copy per role, so each role's run starts from the same analysis.
        try:
            while not is_complete(run):
                retried(advance, run)
            retried(baseline, run)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            log(f'{name} {role["name"]}: stopped at step {len(run.steps) + 1}: {exc}')
            roles.append(None)  # The demo calls the model live for this role.
            continue
        notes = [{'step': note.step, 'during': note.during, 'issue': note.issue, 'reason': note.reason,
                  'citation': {'page': note.page, 'quote': note.quote}, 'search_terms': note.search_terms} for note in run.notes.order_by('pk')]
        roles.append({'steps': run.steps, 'notes': notes, 'baseline': run.baseline, 'baseline_items': run.baseline_items})
        log(f'{name} {role["name"]}: {len(run.steps)} steps, {len(notes)} notes, {len(run.calls)} calls')
    return {'title': title, 'pages': first.pages, 'analysis': first.analysis, 'personas': first.personas, 'roles': roles,
            'model': first.model, 'built_at': timezone.now().isoformat()}


class Command(BaseCommand):
    help = 'Runs each demo document once per role with the real model and saves the runs the demo page plays back (data/demo/<key>.json).'

    def add_arguments(self, parser):
        parser.add_argument('keys', nargs='*', help='Demo document keys; all when omitted.')

    def handle(self, *args, keys, **options):
        background.warm()  # Load the embedding model first, so debates find evidence by vectors as the server does.
        for doc in [doc for doc in DEMO_DOCS if not keys or doc['key'] in keys]:
            folder = settings.BASE_DIR / 'data' / 'demo'
            with open(folder / doc['file'], 'rb') as file:
                pages = read_pages(File(file, doc['file']), '')
            saved = build(doc['title'], pages, name=doc['key'], log=self.stdout.write)
            (folder / f'{doc["key"]}.json').write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
