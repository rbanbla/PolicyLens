import json
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from server.agents.runner import analyze, create_run
from server.agents.tools.documents import read_pages
from server.integrations import transport
from server.management.commands.build_demo import retried
from server.management.commands.translate_demo import translated
from server.survey import SURVEY_DOCS, SURVEY_FOLDER


class Command(BaseCommand):
    help = ('Runs the analysis step (summary, roles, personas, role questions) of each survey document once and saves it (data/survey/<key>.ko.json), '
            'then translates that into English (<key>.en.json), so a survey review starts without a model call and both languages get the same roles.')

    def add_arguments(self, parser):
        parser.add_argument('keys', nargs='*', help='Survey document keys; all when omitted.')
        parser.add_argument('--language', action='append', choices=('ko', 'en'), help='Only this language; both when omitted.')

    def handle(self, *args, keys, **options):
        if transport.dummy_mode():
            raise CommandError('Set POLICYLENS_DUMMY=0: the analysis needs the real model.')
        folder = SURVEY_FOLDER
        for doc in [doc for doc in SURVEY_DOCS if not keys or doc['key'] in keys]:
            for language in options['language'] or ('ko', 'en'):
                if language == 'ko':
                    with open(folder / doc['file'], 'rb') as file:
                        pages = read_pages(File(file, doc['file']), '')
                    run = create_run('survey-build', doc['title'], pages)
                    retried(analyze, run)
                    saved = {'title': run.title, 'pages': run.pages, 'analysis': run.analysis, 'personas': run.personas,
                             'model': run.model, 'built_at': timezone.now().isoformat()}
                else:  # A translation of the Korean analysis, not a second one, so both languages review the same roles and questions.
                    key, model = transport.configuration()
                    saved, _ = translated(json.loads((folder / f'{doc["key"]}.ko.json').read_text(encoding='utf-8')), key, model)
                    saved = {**saved, 'translated_from': f'{doc["key"]}.ko.json'}
                (folder / f'{doc["key"]}.{language}.json').write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
                questions = [len(role.get('questions', [])) for role in saved['analysis']['roles']]
                self.stdout.write(f'{doc["key"]} {language}: {len(questions)} roles, questions per role {questions}')
