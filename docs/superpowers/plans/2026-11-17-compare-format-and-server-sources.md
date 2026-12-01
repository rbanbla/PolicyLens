# 비교 형식 맞추기와 참고 자료 패널 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 비교 화면의 두 결과를 같은 칸으로 만들고, 5쪽의 의견서를 에이전트가 참고한 서버 자료 패널로 바꾼다.

**Architecture:** 기준선은 strict JSON 스키마(`BASELINE_ITEMS`)로 한 번에 칸을 받아 `baseline_items`에 저장하고, 비교 글은 두 쪽 모두 `caution_text`로 만든다. 도구 기록에 결과 스냅샷을 더하고, `progress.evidence(run)`이 실행의 단계 기록에서 문서별 패널 데이터를 조립한다.

**Tech Stack:** Django 5.2, 템플릿 i18n(gettext, msgfmt), unittest(`manage.py test server`).

**Spec:** `docs/superpowers/specs/2026-11-17-compare-format-and-server-sources-design.md`

## Global Constraints
- 사용자에게 보이는 한국어 문구는 해요체이고 `{% trans %}`/`gettext`로 감싸며, 영어 번역을 `locale/en/LC_MESSAGES/django.po`에 넣고 `msgfmt`로 `.mo`를 다시 만든다.
- 기준선은 검증하지 않는다: 인용 대조, 수정 재호출, 도구가 없다. 형식 검사(`validate_shape`)만 한다.
- `Dockerfile`, `.gitlab-ci.yml`, `server/settings.py`는 바꾸지 않는다.
- 커밋은 사용자가 요청할 때만 한다.
- 테스트 실행: `DJANGO_DEBUG=1 .venv/bin/python manage.py test server`

## Review Focus
- 기준선 응답의 칸이 빠지거나 비어 있음 → 오류를 보여 주고 "비교 결과 만들기"로 다시 만들 수 있어야 한다. (Task 1 테스트)
- 모델이 잘못된 인자로 도구를 부름 → 기록의 결과는 빈 목록이고 패널은 그대로 그려진다. (Task 2 테스트)
- 같은 문서를 여러 쪽에서 보고 여러 단계에서 인용함 → 카드 하나, 쪽은 중복 없이 오름차순. (Task 3 테스트)
- 이 변경 전 실행(검색 결과 미저장, 의견서 주소) → 안내 문장이 보이고 옛 내려받기 주소는 404. (Task 3 테스트)
- 영어 실행 → 패널 제목과 비교 칸 이름이 영어로 보인다. (Task 4 테스트)

---

### Task 1: 같은 칸을 요구하는 단일 프롬프트와 같은 비교 글

**Files:**
- Modify: `prompts/baseline.md`, `prompts/baseline_en.md`; Delete: `prompts/baseline_format.md`
- Modify: `server/agents/runner.py` (`baseline`, 삭제 `baseline_items`), `server/agents/schemas.py` (`BASELINE_ITEMS` 주석), `server/agents/progress.py` (`caution_text`), `server/integrations/dummy.py`
- Test: `server/tests.py`

**Interfaces:**
- Produces: `baseline(run) -> None`가 `run.baseline`(모델 JSON 글), `run.baseline_items`(`BASELINE_ITEMS`의 items)를 저장. json_schema 이름은 `'baseline'`.

- [ ] **Step 1: 테스트 수정·추가**
  - `formatted(answer)`를 `baseline_item(text)`로 바꾼다: 모든 칸을 채운 항목 `{'issue': text, 'reason': '답변의 이유', 'page': 1, 'quote': '임차인은 월세를 지원받는다.', 'impact': '답변의 영향', 'phrase': '월세', 'my_reading': '내 해석 문장', 'other_role': '지자체', 'other_reading': '상대 해석 문장', 'check': '확인할 것 문장', 'question': '물어볼 질문 문장', 'uncertainty': '불확실한 부분 문장'}`. `stage_of`는 `'quote'` 칸이면 `'baseline'`, `result_for`는 그 단계에 `{'items': [baseline_item('단일 답변')]}`. `baseline_replies(text)`는 `[response({'items': [baseline_item(text)]})]`.
  - `test_baseline_asks_once_for_the_caution_fields`(옛 `test_baseline_is_the_literal_single_prompt_and_runs_once` 대체): 두 번 눌러도 호출 1회, `'나는 임대인인데, 나한테 불리한 조항 찾아줘.'`와 `'other_reading'`이 지시문에 있음, `payload['text']['format']['schema'] == BASELINE_ITEMS`, `'tools' not in payload`, `data_of(payload) == {'pages': [{'page': 1, 'text': TEXT}]}`, `run.baseline_items == [baseline_item('단일 답변')]`, `json.loads(run.baseline)['items'] == run.baseline_items`, 마지막 호출 기록 `('baseline', 'model')`.
  - `test_both_sides_share_one_layout`: 완료 실행의 최종 항목에 `sources` 스냅샷 하나를 넣고 비교를 만든 뒤, 두 글 모두에 `'원문(1쪽): '`, `'영향: '`, `'갈리는 표현: '`, `'내 해석: '`, `'지자체의 해석: '`, `'확인할 것: '`, `'물어볼 질문: '`, `'불확실한 부분: '`가 있고 `'참고 자료'`는 없다.
  - `test_baseline_failure_is_retryable`: 시간 초과 다음에 `response({'items': [{'issue': '빠진 칸'}]})`로도 오류 문구와 "비교 결과 만들기"가 보이고 `run.baseline == ''`, 그 뒤 정상 응답으로 성공.
  - `test_evaluate_saves_a_time_limited_run_and_leaves_no_row`: 평문 기준선 분기를 지우고 `json.loads(saved['baseline'])['items'][0]['issue'] == '단일 답변'`, 단계 목록에 `'issue_close'`를 넣는다(11/13 변경 뒤 낡은 기대값).
- [ ] **Step 2: 실패 확인** — 위 테스트가 호출 2회, `text` 없음, 참고 자료 줄 때문에 FAIL.
- [ ] **Step 3: 구현**
  - `baseline.md`: 기존 두 줄 뒤에 칸 설명. 조항 하나에 항목 하나, 쟁점 하나를 나누지 않음, 영향이 없으면 뺌, 중요한 순서, 해요체, 모든 칸을 채우고 없으면 이유를 씀, page는 pages의 page 값이고 quote는 그 쪽 text를 그대로 복사, 칸 뜻과 글자 수는 `final.md`와 같은 값(issue 38, reason 145, impact 100, phrase 20, my_reading 80, other_reading 80, check 105, question 85, uncertainty 60). `baseline_en.md`는 같은 내용을 영어로, 글자 수는 두 배.
  - `runner.baseline`: 위 payload에 `text.format`(json_schema, `'baseline'`, strict, `BASELINE_ITEMS`), 빈 응답과 빈 items는 기존 문구로 ValueError, `validate_shape` 후 저장. `baseline_items` 함수 삭제.
  - `caution_text`: 출처 줄 대신 빈 줄만 붙인다.
  - `dummy.respond`: json_schema 이름 `'baseline'`이면 문서 인용으로 모든 칸을 채운 2개 항목. 평문 분기, `BASELINE`, `formatted` 삭제.
- [ ] **Step 4: 통과 확인** — 테스트 전체 실행, `DummyModeTests` 포함 PASS.

### Task 2: 도구 기록에 결과 스냅샷 저장

**Files:** Modify: `server/agents/tools/sources.py` (`run_tool`); Test: `server/tests.py`

**Interfaces:**
- Produces: `step['research'][i]['results']`: `[{'source_id', 'page', 'kind'(표시 이름), 'title', 'issuer', 'version', 'source_url'}]`, `research['opened']`에서 복사.

- [ ] **Step 1: 테스트** — `test_agent_searches_then_answers_with_a_verified_snapshot`의 기록 기대값에 `'results': [{'source_id': 'seoul-rent', 'page': 1, 'kind': '정책', 'title': '국토부 청년월세 공고', 'issuer': '국토교통부', 'version': '2026년 1회차', 'source_url': 'https://example.go.kr/1'}]` 추가. 새 `test_tool_log_keeps_what_each_call_showed`: `read_source` 호출은 그 쪽 하나, 잘못된 인자(`'{bad'`)는 `[]`.
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** (`run_tool`에서 검색은 `result['results']`, 읽기는 `text`가 있을 때 그 결과 하나) → **Step 4: 통과 확인**.

### Task 3: 의견서를 참고 자료 패널로 바꾸기

**Files:**
- Modify: `server/agents/progress.py` (추가 `evidence`, 삭제 `feedback_letters`, `source_lines`, `research_log`), `server/views.py` (삭제 `feedback`, 컨텍스트 `evidence`, `corpus`), `server/urls.py` (feedback 경로 삭제), `server/templates/review.html`; Create: `server/templates/evidence.html`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: Task 2의 `results`, 단계 항목의 `sources` 스냅샷.
- Produces: `evidence(run) -> {'searches': [{'label', 'tool', 'input', 'found', ...}], 'documents': [{'source_id', 'kind', 'title', 'issuer', 'version', 'source_url', 'pages': [int], 'cited': [{'label', 'page', 'finding', 'quote', ...}]}], 'cited': int, 'complete': bool}`. 문서는 근거로 쓴 것 먼저, 각 무리 안에서는 처음 나온 순서. `complete`는 모든 기록에 `results`가 있을 때 True. `corpus`는 `{'policy': n, 'opinion': m}`.

- [ ] **Step 1: 테스트**
  - `test_page_five_lists_the_server_sources_the_agents_used`: 첫 토론 단계 기록에 결과 `a`(3쪽)·`b`(1쪽)와 `a` 3쪽 인용, 최종 단계에 `read_source`로 `a` 5쪽. `evidence(run)` 문서 `[('a', [3, 5], 1), ('b', [1], 0)]`, `(2, 1, True)`. 5쪽에 `'에이전트가 참고한 서버 자료'`, 인용 finding, `'쟁점 토론 · 임차인'`, `'찾아봤지만 쓰지 않음'`, `'자료 조회 2회 · 살펴본 문서 2건 · 근거로 쓴 문서 1건'`, 서버 자료 정책·의견 건수 문장이 있고 `'의견서'`는 없다. `/reviews/<pk>/feedback/0/`은 404.
  - `test_page_five_explains_runs_without_saved_results_or_sources`: 기록이 없으면 `'이 검토에서는 에이전트가 서버 자료를 찾아보지 않았어요.'`; `results` 없는 기록과 인용 하나면 `complete` False, 문서 `[('a', [], 1)]`, `'검색 결과 목록을 저장하기 전'` 문장.
  - 의견서 테스트 두 개 삭제, `test_two_roles_complete_the_same_way`·`test_final_page_and_letters_explain_page_numbers`·`test_other_session_cannot_read_advance_or_download`에서 의견서 줄 삭제.
- [ ] **Step 2: 실패 확인** → **Step 3: 구현**
  - 패널 문구: 머리 `SERVER SOURCES` / `에이전트가 참고한 서버 자료`; 설명 `검토 대상 문서 밖의 공개 자료예요. 지금 서버에는 검수를 통과한 정책 {{ policy }}건과 의견 {{ opinion }}건이 있어요.`; 요약 `자료 조회 {{ searches }}회 · 살펴본 문서 {{ seen }}건 · 근거로 쓴 문서 {{ cited }}건`; 태그 `근거로 씀` / `찾아봤지만 쓰지 않음`; 인용 줄 `{{ label }} · {{ page }}쪽`과 finding, 인용문; `검색에서 본 쪽: {{ pages }}쪽`; 기존 `원문 보기`; 접힌 `자료 조회 기록 {{ total }}건`과 기존 `{{ label }}: {{ input }} ({{ found }}건)`; 안내 `이 검토는 검색 결과 목록을 저장하기 전에 진행되어 근거로 쓴 자료만 보여요.`; 빈 상태 위 문장.
  - 근거로 쓴 문서 카드는 펼치고 나머지는 접는다. 기존 `glass version-details`, `source`, `tag`, `text-link` 클래스를 쓴다.
- [ ] **Step 4: 통과 확인**.

### Task 4: 번역, 문서, 전체 확인

**Files:** Modify: `locale/en/LC_MESSAGES/django.po`(+`.mo`), `docs/PRODUCT_PLAN.md`, `README.md`, `docs/DESIGN.md`, `docs/IMPLEMENTATION_STATUS.md`; Test: `server/tests.py`

- [ ] **Step 1: 테스트** — 영어 실행의 5쪽에 `'Server sources the agents used'`, 비교 글에 `'Impact: '`가 보인다.
- [ ] **Step 2: 번역** — `.venv/bin/python manage.py makemessages -l en --ignore='.venv/*'` 뒤 새 msgid를 채우고 `msgfmt -o locale/en/LC_MESSAGES/django.mo locale/en/LC_MESSAGES/django.po`.
- [ ] **Step 3: 문서** — 설계 문서의 "문서와 검증" 항목대로 고친다.
- [ ] **Step 4: 전체 확인** — 테스트 전체 PASS, `makemigrations --check` 변경 없음, 더미 모드로 업로드부터 비교까지 HTTP 흐름 실행.
