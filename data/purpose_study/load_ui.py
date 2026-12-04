"""Puts the saved demo debates and the finished study runs into a copy of the database, so page 4 can be looked at with serve.py.

Usage: .venv/Scripts/python.exe -X utf8 data/purpose_study/load_ui.py DB_PATH  -> prints run id per run name
"""
import json
import os
import shutil
import sys
from pathlib import Path

ROOT, OUT = Path(__file__).resolve().parents[2], Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = 'server.settings'
from server import settings as base  # noqa: E402
target = Path(sys.argv[1])
if not target.exists():
    shutil.copy(ROOT / 'db.sqlite3', target)
base.DATABASES['default']['NAME'] = target
import django  # noqa: E402
django.setup()
from django.core.management import call_command  # noqa: E402
call_command('migrate', verbosity=0)
from server.agents.runner import create_run  # noqa: E402
from server.models import IssueNote, ReviewRun  # noqa: E402

ReviewRun.objects.filter(owner='purpose-study').delete()
ids = {}
for doc in ('rent', 'stipend'):
    saved = json.loads((ROOT / 'data' / 'demo' / f'{doc}.json').read_text(encoding='utf-8'))
    runs = [(f'{doc}-{role}-D', role, entry['steps'], []) for role, entry in enumerate(saved['roles']) if entry]
    for path in sorted((OUT / 'runs').glob(f'{doc}-*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        # Runs that debated their notes refer to note ids of the study database, which a fresh copy does not keep.
        if data['complete'] and not any(n.get('added') for n in data['notes']):
            runs.append((path.stem, data['selected_role'], data['steps'], data['notes']))
    for name, role, steps, notes in runs:
        run = create_run('purpose-study', saved['title'], saved['pages'])
        run.analysis, run.personas, run.selected_role, run.steps, run.title = saved['analysis'], saved['personas'], role, steps, f'{saved["title"]} [{name}]'[:200]
        run.save()
        IssueNote.objects.bulk_create([IssueNote(run=run, step=n['step'], during=n['during'], issue=n['issue'], reason=n['reason'], page=n.get('page', 1), quote=n.get('quote', '')) for n in notes])
        ids[name] = run.pk
print(json.dumps(ids, indent=1))
(OUT / 'ui_ids.json').write_text(json.dumps(ids, indent=1), encoding='utf-8')
