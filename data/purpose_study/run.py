"""Does the debate show what it is for? Prompt variants of the moderator and debate steps, run live on the demo documents.

The debate exists to show the user what they may lose on a clause, why another role reads it differently, and what to check
(docs/PRODUCT_PLAN.md, page 4). The saved demo debates drift into negotiating new rules ("기준을 제시할 수 있나요?") and close
issues as if the agency had agreed ("기준이 확인되어 닫아요"). Each condition keeps the stages, schemas, server rules and the
saved issues step of the demo run, and only changes the prompt text the run stores, so the product code is not touched.

  C0  current prompts
  C1  C0 + the moderator's summary and closing sentence name what has come out for the user (loss, other reading, what to check)
  C2  C1 + the moderator asks how a role reads and applies the clause, not for new rules or promises
  C3  C2 + the speakers' request asks the agency to confirm how the clause is read, and the agency promises no new exception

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
DEBATE_OLD = "request는 정책 담당자에게 요청할 내용이며, 조항을 어떻게 바꾸거나 운영해 달라는 구체적인 요구로 쓴다(예: '전액 환수' 대신 '받은 개월 수만큼 환수'). '기준을 마련해 달라', '절차를 마련해 달라'처럼 무엇을 정할지 빠진 요구로 끝내지 않는다."
DEBATE_NEW = ("이 토론은 정책 문구를 바꾸는 협상이 아니라 같은 문구를 역할마다 어떻게 읽고 그 결과 누가 무엇을 잃는지 드러내는 자리다. "
              "request는 담당 기관에 이 문구를 어떻게 해석하고 적용하는지 밝혀 달라는 구체적인 확인 요구로 쓴다(예: '주소만 옮긴 달도 전출로 보아 잔여분을 소멸시키는지 밝혀 주세요'). "
              "'기준을 마련해 달라'처럼 무엇을 확인할지 빠진 요구로 끝내지 않는다. acting_role이 집행기관이면 문서에 없는 새 예외나 보전을 약속하지 않고, "
              "문서가 정한 대로 어떻게 적용하는지와 문서가 정하지 않아 신청자가 확인해야 하는 부분을 밝힌다.")


def prompts_for(prompts):
    prompts = dict(prompts)
    if condition in ('C1', 'C2', 'C3'):
        prompts['moderator'] += MOD_CLOSE
    if condition in ('C2', 'C3'):
        prompts['moderator'] += MOD_ASK
    if condition == 'C3':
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
    while not is_complete(run):
        for attempt in range(3):
            try:
                runner.advance(run)
                break
            except (ValueError, KeyError, TypeError, OSError) as exc:
                errors.append(f'step {len(run.steps) + 1}: {type(exc).__name__}: {str(exc)[:200]}')
                run.refresh_from_db()
        else:
            break
    notes = [{'step': n.step, 'during': n.during, 'issue': n.issue, 'reason': n.reason} for n in run.notes.order_by('pk')]
    path = OUT / 'runs' / f'{setting}-{condition}-{rep}.json'
    path.write_text(json.dumps({'setting': setting, 'condition': condition, 'rep': rep, 'model': run.model, 'complete': is_complete(run),
                                'seconds': round(time.monotonic() - started), 'errors': errors, 'roles': [r['name'] for r in run.analysis['roles']],
                                'selected_role': role, 'steps': run.steps, 'notes': notes, 'calls': run.calls,
                                'prompts': {k: run.prompts[k] for k in ('moderator', 'debate')}}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'{path.name}: {len(run.steps)} steps, {len(run.calls)} calls, {round(time.monotonic() - started)}s, errors {len(errors)}', flush=True)


(OUT / 'runs').mkdir(exist_ok=True)
for rep in reps:
    one(rep)
