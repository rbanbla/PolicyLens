"""Serves the app on a copy of the database that holds the purpose-study runs, to look at page 4 without touching db.sqlite3.

Usage: .venv/Scripts/python.exe -X utf8 data/purpose_study/serve.py DB_PATH [PORT]
Then open http://127.0.0.1:PORT/purpose-study/<run id>/ once: it hands the run to this browser's session and opens page 4.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ['DJANGO_SETTINGS_MODULE'] = 'server.settings'
os.environ['POLICYLENS_DUMMY'] = '1'  # The runs are finished; nothing here should call the model.
from server import settings as base  # noqa: E402
base.DATABASES['default']['NAME'] = Path(sys.argv[1])
import django  # noqa: E402
django.setup()
from django.core.management import call_command  # noqa: E402
from django.shortcuts import redirect  # noqa: E402
from django.urls import path  # noqa: E402
from server import urls  # noqa: E402
from server.models import ReviewRun  # noqa: E402


def adopt(request, pk):
    # Study runs belong to 'purpose-study'; give the one asked for to this browser so the normal review page opens it.
    if not request.session.session_key:
        request.session.save()
    ReviewRun.objects.filter(pk=pk).update(owner=request.session.session_key)
    return redirect(f'/reviews/{pk}/?page=review')


urls.urlpatterns.insert(0, path('purpose-study/<int:pk>/', adopt))
call_command('migrate', verbosity=0)
call_command('runserver', sys.argv[2] if len(sys.argv) > 2 else '8765', use_reloader=False)
