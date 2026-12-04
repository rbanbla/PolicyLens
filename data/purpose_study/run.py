"""Does the debate show what it is for? Prompt variants of the moderator and debate steps, run live on the demo documents.

The debate exists to show the user what they may lose on a clause, why another role reads it differently, and what to check
(docs/PRODUCT_PLAN.md, page 4). The saved demo debates drift into negotiating new rules ("기준을 제시할 수 있나요?") and close
issues as if the agency had agreed ("기준이 확인되어 닫아요"). Each condition keeps the stages, schemas, server rules and the
saved issues step of the demo run, and only changes the prompt text the run stores, so the product code is not touched.

  C0  current prompts
  C1  C0 + the moderator's summary and closing sentence name what has come out for the user (loss, other reading, what to check)
  C2  C1 + the moderator asks how a role reads and applies the clause, not for new rules or promises
  C3  C2 + the speakers' request asks the agency to confirm how the clause is read, and the agency promises no new exception
  C4  C3 + the moderator's closing summary explains the clause in plain words with one concrete case of the user's role

New issues the moderator notes during the debate (note_issue tool). The saved demo and C0-C4 note none: the prompt only asks for a
clause "not in issues that newly collides", so the moderator never looks. Each N condition keeps C3 and changes how notes are asked for:
  N1  C3 + the moderator checks each statement for a clause it leans on or runs into, with the kinds of collision named
  N2  N1 + the moderator reads the issues step's clauses list (found but not picked) and the note's reason names the statement that hit it
  N3  N2 + a speaker whose loss grows because of another clause names that clause in one phrase (the debate prompt forbade other clauses)
  N4  N3 + every note is added to the debate after the picked issues (as if the user picked each), to see if the noted issue holds a debate
  N5  N3 + when it closes an issue the moderator rereads every statement on it and notes each other clause they touched, several at once
  N6  N5 + a clause the issues step left out (excluded) is noted when the debate overturns the reason it was left out
  N7  N6 + the notes are debated as in N4
  N8  N7 with up to 8 notes debated, so notes found while debating a note can be debated in turn (a cascade)

Usage: .venv/Scripts/python.exe -X utf8 data/purpose_study/run.py SETTING CONDITION [REPS, e.g. 1,2]
  SETTING is doc-role, e.g. rent-0; output goes to data/purpose_study/runs/<setting>-<condition>-<rep>.json
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT, OUT = Path(__file__).resolve().parents[2], Path(__file__).resolve().parent
setting, condition = sys.argv[1], sys.argv[2]
reps = [int(rep) for rep in sys.argv[3].split(',')] if len(sys.argv) > 3 else [1, 2]
doc, role = setting.rsplit('-', 1)
role = int(role)
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = 'server.settings'
os.environ['POLICYLENS_DUMMY'] = '0'
from server import settings as base  # noqa: E402
assert base.DATABASES['default']['ENGINE'].endswith('sqlite3')
copy = Path(os.environ['PILOT_TMP']) / f'purpose-{setting}-{condition}-{sys.argv[3] if len(sys.argv) > 3 else "all"}.sqlite3'
shutil.copy(ROOT / 'db.sqlite3', copy)
base.DATABASES['default']['NAME'] = copy
import django  # noqa: E402
django.setup()
from django.core.management import call_command  # noqa: E402
call_command('migrate', verbosity=0)
from server.agents import runner  # noqa: E402
from server.agents.progress import is_complete  # noqa: E402
from server.agents.planning import next_stage  # noqa: E402
from server.agents.memory.context import history, pending_issue  # noqa: E402
MAX_ADDED = 8 if condition == 'N8' else 4  # N4/N7 debate at most 4 notes, so one run stays near twice a normal run; N8 allows a cascade.
from server.integrations import transport  # noqa: E402
from urllib.error import HTTPError  # noqa: E402

plain_call = transport.call


def patient_call(payload, key):
    # The endpoint answers 429 when several runs share it; wait and send again instead of failing the step.
    for attempt in range(12):
        try:
            return plain_call(payload, key)
        except HTTPError as exc:
            if exc.code != 429 or attempt == 11:
                raise
            time.sleep(15 * (attempt + 1))


transport.call = patient_call

MOD_CLOSE = """
닫을 때 question에는 토론에서 정책이 정해진 것처럼 쓰지 않는다('기준이 확인되어', '동의했어요', '합의했어요'). 역할 에이전트끼리의 동의는 실제 정책 결정이 아니다. 대신 이 쟁점에서 사용자 역할이 잃을 수 있는 것, 다른 역할이 같은 문구를 다르게 보는 까닭, 사용자 역할이 확인하거나 물어야 할 것 가운데 드러난 것을 한 문장으로 쓴다. summary도 이 세 가지 가운데 지금까지 드러난 것과 아직 드러나지 않은 것을 쓴다."""
MOD_ASK = """
question은 상대 역할에게 조항을 바꾸거나 새 기준, 예외, 보전을 내놓으라고 묻지 않는다('기준을 제시할 수 있나요', '보전할 수 있나요', '허용할 수 있나요'). 이 서비스는 수정안을 만들지 않고 정책 문구는 사용자가 바꾸기 어렵다. 대신 그 역할이 이 문구를 어떻게 읽고 적용하는지, 그렇게 적용되면 사용자 역할이 무엇을 잃는지, 사용자 역할이 무엇을 확인해야 그 손실을 피하는지를 묻는다. 세 가지가 드러났으면 더 묻지 않고 닫는다."""
MOD_PLAIN = """
닫을 때 summary는 먼저 이 조항이 무슨 뜻인지 어려운 행정 용어 없이 한 문장으로 풀고, 사용자 역할에게 실제로 일어날 수 있는 한 가지 경우를 구체적으로 든다(예: '3월에 주소를 옮기면 4월분부터 받지 못할 수 있어요'). 문서에 없는 숫자나 사실은 지어내지 않는다."""
NOTE_OLD_START, NOTE_OLD_END = '토론 중에 issues에 없던 조항이 새로 부딪히면', '메모할 것이 없으면 도구를 쓰지 않는다.'
NOTE_N1 = ("발언을 읽을 때마다 그 발언의 reason, request, condition이 지금 쟁점의 조항 말고 문서의 다른 조항에 기대거나 그 조항과 부딪히는지 본다. "
           "예를 들어 요구대로 하면 다른 조항(중복 수혜 제한, 환수·취소, 제출 서류, 기한, 재신청 제한, 지급 시기, 선정 비율)이 걸리거나, "
           "사용자 역할의 손실이 다른 조항과 겹쳐 커지거나, 두 역할이 다른 조항을 서로 다르게 전제하는 경우다. 그런 조항이 issues에 없으면 note_issue 도구로 쟁점 메모에 남긴다. "
           "issue는 쟁점 한 문장, reason은 토론의 어느 발언에서 왜 부딪히는지와 사용자 역할이 무엇을 잃을 수 있는지, page와 quote는 pages 문서에서 그대로 복사한 인용이다. ")
NOTE_N2 = ("history의 issues 단계 result.clauses는 문서에서 돈, 자격, 기한을 정하는 조항을 모두 찾아 둔 목록이고, 그중 일부만 쟁점(items)이 되었다. "
           "쟁점이 되지 않은 조항이 이번 발언에서 실제로 건드려졌으면 그 조항을 메모한다. reason 첫머리에 그 조항을 건드린 발언자 이름과 대목을 밝힌다. "
           "토론에서 건드리지 않은 조항을 목록에 있다는 이유만으로 메모하지 않는다. ")
NOTE_TAIL = ("search_terms에는 서버가 이 쟁점을 다룬 다른 정책 문서를 찾을 짧은 한국어 낱말 3~6개를 쓴다. 사업명, 제도와 법령 이름, 담당 기관처럼 이 쟁점에만 해당하는 말을 고르고 "
             "'청년', '지원', '기준'처럼 어디에나 나오는 말만으로 채우지 않는다. 메모한 쟁점은 사용자가 고를 때만 원래 쟁점 뒤에 토론하므로 지금 쟁점의 진행과 섞지 않는다. "
             "issues나 noted_issues와 같은 조항이면 메모하지 않는다. 메모할 것이 없으면 도구를 쓰지 않는다.")
NOTE_N5 = ("쟁점을 닫을 때는 이 쟁점의 발언 전체를 다시 읽고, 발언들이 건드렸지만 아직 메모하지 않은 다른 조항을 모두 메모한다. 한 번에 여러 개를 메모할 수 있다. "
           "다만 발언이 실제로 기대거나 부딪힌 조항만 메모하고, 같은 조항을 말만 바꿔 두 번 메모하지 않는다. ")
NOTE_N6 = ("history의 issues 단계 result.excluded는 검토했지만 쟁점에서 뺀 조항과 그 이유다(예: '사전에 막을 수 있어 제외'). 토론에서 그 이유가 맞지 않는 사정이 드러나면 "
           "(예: 사용자 역할이 챙겨도 막을 수 없는 경우가 나오면) 그 조항을 메모하고 reason에 어느 발언이 그 이유를 뒤집었는지 쓴다. ")
DEB_OLD3 = '네가 앞서 한 말을 되풀이하거나 다른 조항으로 화제를 옮기지 않는다.'
DEB_NEW3 = ('네가 앞서 한 말을 되풀이하지 않고 화제를 다른 조항으로 옮기지 않는다. 다만 상대 요구대로 하거나 이 조항이 적용되면 문서의 다른 조항(환수, 중복 수혜, 기한, 서류, 재신청 같은) 때문에 '
            '이 역할의 손실이 커지면 reason에 그 조항을 쪽수와 함께 한 마디로 짚는다. 없는 충돌을 지어내지 않는다.')
DEBATE_OLD = "request는 정책 담당자에게 요청할 내용이며, 조항을 어떻게 바꾸거나 운영해 달라는 구체적인 요구로 쓴다(예: '전액 환수' 대신 '받은 개월 수만큼 환수'). '기준을 마련해 달라', '절차를 마련해 달라'처럼 무엇을 정할지 빠진 요구로 끝내지 않는다."
DEBATE_NEW = ("이 토론은 정책 문구를 바꾸는 협상이 아니라 같은 문구를 역할마다 어떻게 읽고 그 결과 누가 무엇을 잃는지 드러내는 자리다. "
              "request는 담당 기관에 이 문구를 어떻게 해석하고 적용하는지 밝혀 달라는 구체적인 확인 요구로 쓴다(예: '주소만 옮긴 달도 전출로 보아 잔여분을 소멸시키는지 밝혀 주세요'). "
              "'기준을 마련해 달라'처럼 무엇을 확인할지 빠진 요구로 끝내지 않는다. acting_role이 집행기관이면 문서에 없는 새 예외나 보전을 약속하지 않고, "
              "문서가 정한 대로 어떻게 적용하는지와 문서가 정하지 않아 신청자가 확인해야 하는 부분을 밝힌다.")


def prompts_for(prompts):
    prompts = dict(prompts)
    if condition.startswith('N'):
        start, end = prompts['moderator'].index(NOTE_OLD_START), prompts['moderator'].index(NOTE_OLD_END) + len(NOTE_OLD_END)
        prompts['moderator'] = prompts['moderator'][:start] + NOTE_N1 + (NOTE_N2 if condition >= 'N2' else '') + (NOTE_N5 if condition >= 'N5' else '') + (NOTE_N6 if condition >= 'N6' else '') + NOTE_TAIL + prompts['moderator'][end:]
        if condition >= 'N3':
            assert DEB_OLD3 in prompts['debate']
            prompts['debate'] = prompts['debate'].replace(DEB_OLD3, DEB_NEW3)
    if condition in ('C1', 'C2', 'C3', 'C4') or condition.startswith('N'):
        prompts['moderator'] += MOD_CLOSE
    if condition in ('C2', 'C3', 'C4') or condition.startswith('N'):
        prompts['moderator'] += MOD_ASK
    if condition == 'C4':
        prompts['moderator'] += MOD_PLAIN
    if condition in ('C3', 'C4') or condition.startswith('N'):
        assert DEBATE_OLD in prompts['debate']
        prompts['debate'] = prompts['debate'].replace(DEBATE_OLD, DEBATE_NEW)
    return prompts


def one(rep):
    saved = json.loads((ROOT / 'data' / 'demo' / f'{doc}.json').read_text(encoding='utf-8'))
    run = runner.create_run('purpose-study', saved['title'], saved['pages'])
    run.analysis, run.personas, run.selected_role = saved['analysis'], saved['personas'], role
    run.steps = [saved['roles'][role]['steps'][0]]  # The demo's issues step, so every condition debates the same issues.
    run.prompts = prompts_for(run.prompts)
    run.save()
    started, errors = time.monotonic(), []
    added = 0
    while not is_complete(run):
        if condition in ('N4', 'N7', 'N8') and next_stage(run.steps) == 'debate' and pending_issue(history(run, 'debate'))[0] is None:
            # Every picked issue is closed: add the notes as a user would pick them, before the closing step.
            for note in run.notes.filter(added_at__isnull=True).order_by('pk')[:max(0, MAX_ADDED - added)]:
                runner.add_note(run, note.pk)
                added += 1
            run.refresh_from_db()
        for attempt in range(3):
            try:
                runner.advance(run)
                break
            except (ValueError, KeyError, TypeError, OSError) as exc:
                errors.append(f'step {len(run.steps) + 1}: {type(exc).__name__}: {str(exc)[:200]}')
                run.refresh_from_db()
        else:
            break
    notes = [{'step': n.step, 'during': n.during, 'issue': n.issue, 'reason': n.reason, 'page': n.page, 'quote': n.quote, 'added': n.added_at is not None} for n in run.notes.order_by('pk')]
    path = OUT / 'runs' / f'{setting}-{condition}-{rep}.json'
    path.write_text(json.dumps({'setting': setting, 'condition': condition, 'rep': rep, 'model': run.model, 'complete': is_complete(run),
                                'seconds': round(time.monotonic() - started), 'errors': errors, 'roles': [r['name'] for r in run.analysis['roles']],
                                'selected_role': role, 'steps': run.steps, 'notes': notes, 'calls': run.calls,
                                'prompts': {k: run.prompts[k] for k in ('moderator', 'debate')}}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'{path.name}: {len(run.steps)} steps, {len(run.calls)} calls, {round(time.monotonic() - started)}s, errors {len(errors)}', flush=True)


(OUT / 'runs').mkdir(exist_ok=True)
for rep in reps:
    one(rep)
