import json
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone, translation
from server.agents.runner import analyze, create_run
from server.agents.tools.documents import read_pages
from server.integrations import transport
from server.management.commands.build_demo import retried
from server.survey import SURVEY_DOCS, SURVEY_FOLDER


class Command(BaseCommand):
    help = ('Runs the analysis step (summary, roles, personas, role questions) of each survey document once per language and saves it '
            '(data/survey/<key>.<language>.json), so a survey review starts without a model call.')

    def add_arguments(self, parser):
        parser.add_argument('keys', nargs='*', help='Survey document keys; all when omitted.')

    def handle(self, *args, keys, **options):
        if transport.dummy_mode():
            raise CommandError('Set POLICYLENS_DUMMY=0: the analysis needs the real model.')
        folder = SURVEY_FOLDER
        for doc in [doc for doc in SURVEY_DOCS if not keys or doc['key'] in keys]:
            with open(folder / doc['file'], 'rb') as file:
                pages = read_pages(File(file, doc['file']), '')
            for language in ('ko', 'en'):
                with translation.override(language):
                    run = create_run('survey-build', translation.gettext(doc['title']), pages, language)
                    retried(analyze, run)
                questions = [len(role.get('questions', [])) for role in run.analysis['roles']]
                (folder / f'{doc["key"]}.{language}.json').write_text(json.dumps(
                    {'title': run.title, 'pages': run.pages, 'analysis': run.analysis, 'personas': run.personas,
                     'model': run.model, 'built_at': timezone.now().isoformat()}, ensure_ascii=False), encoding='utf-8')
                self.stdout.write(f'{doc["key"]} {language}: {len(questions)} roles, questions per role {questions}')
