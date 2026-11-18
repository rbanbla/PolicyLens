# 쟁점별 정책 자료 검색 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 쟁점마다 서버가 관련 정책 자료를 찾아 그 쟁점의 모든 발언과 최종 정리에 넣고, 에이전트는 번호로 근거를 단다. 자료에 정책브리핑 2년치를 더한다.

**Architecture:** 쟁점 정리 단계가 쟁점마다 `search_terms`를 출력한다. 쟁점의 첫 발언 때 `related()`가 DB(`Source.search_text`)에서 희귀어 기준으로 근거 5개를 찾아 그 발언 단계에 저장하고, 같은 쟁점의 발언은 이를 다시 쓴다. 검색 도구와 검색 강제는 없앤다. 화면은 표시 단계에서 근거 번호를 기존 `sources` 모양으로 풀어 템플릿을 그대로 쓴다.

**Tech Stack:** Django 5.2, SQLite(로컬·테스트)/PostgreSQL 16(배포), 표준 라이브러리(gzip, math, hashlib).

**Spec:** `docs/superpowers/specs/2026-11-18-issue-evidence-retrieval-design.md`

## Global Constraints

- 쟁점당 근거 최대 5개, 발췌 약 400자, finding 40자 안팎, `search_terms` 3~6개(한국어, 영어 실행도 한국어).
- 희귀어: 전체 자료의 5% 미만에 나오는 낱말(자료가 적은 테스트에서는 한 자료에만 나오는 낱말도 희귀어). 근거가 되려면 희귀어가 하나 이상 맞아야 한다.
- 근거 번호는 실행 안에서 이어지는 `E1`, `E2`, ….
- 정책브리핑: 지난 2년, `doc_id`는 `briefing-<NewsItemId>`, 파일은 `data/reviewed/briefing.jsonl.gz`, 본문 200자 이상이면 기술 통과, `KoglType` 1~4면 권리 통과, 나머지는 적재하지 않는다.
- 실행 스냅샷의 프롬프트 키는 `evidence`(`prompts/evidence.md`). 이 키가 없는 실행은 문서만 읽는다.
- 5쪽 패널은 근거로 쓴 문서 목록만 보인다. 상태 문구, 요약 수, 서버 자료 규모, 쓰지 않은 문서, 조회 기록은 없다. 근거가 없으면 패널이 없다.
- 다른 작업이 바꾸는 `data/reviewed/documents.jsonl`, `server/management/commands/collect_gov24.py`, `.env.example`은 건드리지 않는다.
- 사용자가 요청할 때만 커밋한다. 각 Task의 커밋 단계는 사용자가 커밋을 요청하면 그 묶음으로 쓴다.
- 테스트 명령: `DJANGO_DEBUG=1 .venv/bin/python manage.py test server` (특정 테스트는 `-k 이름`).

## Review Focus

1. 검색어가 모두 흔한 낱말인 쟁점: 근거가 빈 목록이고, 스키마에 `evidence` 칸이 없으며, 발언은 정상 생성된다. → Task 4 `test_issue_without_evidence_omits_the_field`
2. 사용자가 고른 최신 정책 글(같은 본문)과 같은 보도자료를 PDF로 올린 경우: 자기 자신이 근거로 돌아오지 않는다. → Task 3 `test_related_skips_the_uploaded_document_and_its_pdf`
3. 이전 실행: 완료된 실행은 저장된 `sources`로 5쪽 목록과 카드가 그대로 보이고, 진행 중인 실행(`evidence` 키 없음)은 자료 없이 계속된다. → Task 5 `test_old_runs_still_list_their_cited_sources`, Task 4 `test_runs_without_the_evidence_prompt_read_the_document_only`
4. 쟁점 첫 발언이 검증 오류로 재시도되거나 실패: 근거는 저장된 단계에만 남고 번호가 겹치지 않는다. → Task 4 `test_evidence_ids_stay_unique_across_issues_and_retries`
5. 자료가 바뀌지 않은 재시작: `load_sources`가 다시 쓰지 않고, 파일에서 빠진 자료는 지운다. → Task 1 `test_load_sources_skips_unchanged_rows_and_drops_removed_ones`

---

### Task 1: Source 검색 열과 빠른 적재

**Files:**
- Modify: `server/models.py` (`Source`)
- Create: `server/migrations/00xx_source_search_text_digest.py` (`makemigrations`로 생성)
- Modify: `server/management/commands/load_sources.py`
- Test: `server/tests.py`

**Interfaces:**
- Produces: `Source.search_text: TextField(default='')`, `Source.digest: CharField(max_length=64, default='')`; `compact(text: str) -> str`(공백을 모두 지우고 소문자로, `server/agents/tools/sources.py`에 둔다. Task 3도 쓴다). `load_sources`가 `data/reviewed/briefing.jsonl.gz`를 읽는다(행 필드: `doc_id, kind, title, issuer, version, published_on, source_url, kogl_type, text, gate`).

- [ ] **Step 1: 실패하는 테스트 작성**

`test_load_sources_reads_the_briefing_file_with_its_automatic_gate`: 임시 BASE_DIR에 `briefing.jsonl.gz` 3행(통과 1, `gate.rights='hold'` 1, `gate.technical='hold'` 1)을 쓰고 `call_command('load_sources')` 후 통과 행만 있고 `search_text == compact(title + issuer + text)`, `digest`가 64자인지 확인한다. 기존 `test_load_sources...`가 쓰는 임시 디렉터리 방식을 따른다.

`test_load_sources_skips_unchanged_rows_and_drops_removed_ones`: 한 번 적재한 뒤 `Source.objects.update(title='x')`처럼 DB만 바꾸지 않고, 같은 파일로 다시 적재할 때 `CaptureQueriesContext`로 UPDATE/INSERT가 0건인지, 파일에서 한 행을 지우고 다시 적재하면 그 행이 사라지는지 확인한다.

- [ ] **Step 2: 실패 확인** — `-k load_sources` 실행, `briefing` 행이 없어 FAIL.

- [ ] **Step 3: 구현**

모델에 두 열을 더하고 `makemigrations server`. `load_sources`는 지금처럼 `loaded: dict[doc_id, fields]`를 만들되 `briefing.jsonl.gz`(gzip, 한 줄 한 JSON)의 `gate.technical == 'pass' and gate.rights == 'pass'` 행을 `pages=[text]`로 더한다. 각 행에 `search_text = compact(' '.join([title, issuer, *pages]))`, `digest = sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False))`를 넣는다. 기존 행의 `doc_id → digest`를 한 번에 읽어 새 행은 `bulk_create`, digest가 다른 행은 `bulk_update`(batch_size=500), 파일에 없는 행은 doc_id 목록을 500개씩 나눠 삭제한다.

- [ ] **Step 4: 통과 확인** — `-k load_sources` PASS, 전체 테스트 PASS.

- [ ] **Step 5: 커밋(요청 시)** — `server/models.py server/migrations/ server/management/commands/load_sources.py server/agents/tools/sources.py server/tests.py`

### Task 2: 정책브리핑 수집 명령

**Files:**
- Modify: `server/integrations/policy_suggest.py`
- Create: `server/management/commands/collect_briefing.py`
- Test: `server/tests.py`

**Interfaces:**
- Produces: `briefing_text(item: Element) -> str`(제목, 부제1, 본문을 `plain()` 후 빈 줄로 이은 글; `newest_youth_policies`도 이 함수를 쓴다). `collect_briefing [--days 730]`이 `data/reviewed/briefing.jsonl.gz`를 새로 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성**

`test_collect_briefing_writes_gated_rows`: `news_window`를 패치해 창마다 NewsItem XML 요소 3개(본문 길고 KoglType 1, 본문 짧음, KoglType 비어 있음)를 돌려주고 `call_command('collect_briefing', days=3)` 후 gz 파일을 읽어 `doc_id == 'briefing-<id>'`, `text == briefing_text(item)`, 첫 행 `gate == {'technical': 'pass', 'rights': 'pass', 'content': 'auto'}`, 나머지 둘은 각각 technical/rights가 `'hold'`인지, 같은 NewsItemId가 두 창에 나와도 한 행인지 확인한다.

`test_newest_policy_text_matches_the_briefing_row`: 같은 XML 요소로 `newest_youth_policies`(패치된 `news_window`)의 `text`와 `briefing_text(item)`가 같은지 확인한다.

- [ ] **Step 2: 실패 확인** — 명령 없음으로 FAIL.

- [ ] **Step 3: 구현**

`briefing_text`를 빼내고 `newest_youth_policies`가 쓰게 한다. 명령은 오늘(Asia/Seoul)부터 `--days`일 전까지 3일 창으로 `news_window`를 부르고, 한 창이 100건이면 창을 하루 단위로 나눠 다시 부른다. 행: `kind='policy'`, `title`, `issuer=MinisterCode`, `version='정책브리핑 ' + ApproveDate 날짜`, `published_on`(ApproveDate의 날짜), `source_url=OriginalUrl`, `kogl_type`, `text`, `gate`(content는 `'auto'`), `license='정책브리핑 공공누리 제N유형'`. 진행은 창마다 한 줄 출력, 실패한 창은 한 번 다시 시도하고 그래도 실패하면 명령을 멈춘다(부분 파일을 남기지 않는다).

- [ ] **Step 4: 통과 확인** — `-k briefing` PASS, 전체 PASS.

- [ ] **Step 5: 커밋(요청 시)** — `server/integrations/policy_suggest.py server/management/commands/collect_briefing.py server/tests.py`

### Task 3: 쟁점 근거 검색 `related()`

**Files:**
- Modify: `server/agents/tools/sources.py` (검색 도구 전체를 이 함수로 바꾼다)
- Modify: `server/agents/tools/notes.py` (`tool()`을 이리 옮긴다)
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `Source.search_text`, `compact()` (Task 1)
- Produces: `related(upload: list[str], terms: list[str], as_of, start: int) -> list[dict]`. 각 dict: `id`(`f'E{start + i}'`), `source_id, page, kind, title, issuer, version, published_on`(문자열 또는 ''), `source_url, excerpt`. 상수 `MAX_EVIDENCE = 5`, `EXCERPT = 400`, `RARE_SHARE = 0.05`.
- 지운다: `TOOLS`, `search_sources`, `read_source`, `run_tool`, `check_sources`, `new_research`, `record`, `entry`, `available`, `SEEN`. `pattern`(영문 경계 포함)과 `weigh`는 남겨 발췌 위치에 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성** (`add_source`가 `search_text`를 채우도록 고친다)

- `test_related_needs_a_rare_term`: 자료 3개 모두에 '청년 지원 기준', 한 자료에만 '기초연구사업'. `related([TEXT], ['청년', '지원', '기준'], None, 1) == []`, `['기초연구사업', '청년']`이면 그 자료 하나, `id == 'E1'`.
- `test_related_ranks_rarer_terms_first_and_caps_five`: 희귀어가 여러 개 맞은 자료가 먼저, 결과는 최대 5개, `start=4`면 `E4`부터.
- `test_related_skips_the_uploaded_document_and_its_pdf`: 업로드와 본문이 같은 자료, 그리고 제목(10자 이상)이 업로드 첫 쪽에 그대로 나오는 자료는 빠진다.
- `test_related_respects_as_of_and_latin_boundaries`: `as_of` 뒤 자료와 opinion은 빠지고, 'AI'는 'gmail'에 맞지 않는다.
- `test_related_excerpt_opens_at_the_terms`: 발췌가 400자 이하이고 맞은 낱말을 포함한다.
- 기존 `search_sources`, `read_source`, `run_tool`, 도구 기록 테스트는 지운다.

- [ ] **Step 2: 실패 확인** — `related` 없음으로 FAIL.

- [ ] **Step 3: 구현** — 알고리즘:

```
words = 공백 제거·소문자로 바꾼 terms 중 2자 이상, 중복 제거
base = Source 전체 (as_of가 있으면 published_on <= as_of 이고 kind='policy')
N = base.count(); df[w] = base.filter(search_text__contains=w).count()
rare = df[w] > 0 이고 (df[w] < N * RARE_SHARE 또는 df[w] == 1)
후보 = base에서 rare 낱말 중 하나라도 search_text에 든 자료
       - clean(전체 본문) == clean(업로드 전체) 인 자료 제외
       - len(title) >= 10 이고 compact(title)이 compact(업로드 첫 쪽)에 든 자료 제외
점수 = Σ log(N / df[w]) (w가 원문에서 pattern(w)로 맞을 때만; 제목에 맞으면 한 번 더 더함)
       + 0.5 (published_on이 기준일(as_of 또는 오늘)로부터 365일 안)
상위 MAX_EVIDENCE개, 각 자료에서 맞은 낱말이 가장 많은 쪽의 첫 맞은 위치 앞 100자부터 EXCERPT자
```

- [ ] **Step 4: 통과 확인** — `-k related` PASS, 전체 PASS(지운 함수를 쓰는 runner 테스트는 Task 4에서 고치므로 이 단계에서는 Task 3 테스트만 확인하고 Task 4로 넘어간다).

- [ ] **Step 5: 커밋(요청 시)** — Task 4와 함께.

### Task 4: 파이프라인(쟁점 검색어, 근거 주입, 번호 인용)

**Files:**
- Modify: `server/agents/schemas.py`, `server/agents/runner.py`, `server/integrations/dummy.py`, `server/management/commands/evaluate.py`
- Create: `prompts/evidence.md`; Delete: `prompts/sources.md`
- Modify: `prompts/issues.md`, `prompts/debate.md`, `prompts/final.md`, `prompts/common.md`, `prompts/lang_en.md`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `related()` (Task 3)
- Produces:
  - `ITEM_FIELDS['issues']['search_terms'] = array(TEXT)`.
  - `report(stage, targets, others=(), evidence_ids=())`: `evidence_ids`가 있으면 `fields['evidence'] = array(obj({'id': enum(*evidence_ids), 'finding': TEXT}))`. `SOURCE`, `SOURCE_STAGES`의 `sources` 칸은 없앤다(`SOURCE_STAGES`는 `uses_sources`가 계속 쓴다).
  - 발언 단계 dict에 첫 발언일 때만 `evidence: list[dict]`(빈 목록 포함)와 `search: {'terms': list[str], 'found': int, 'elapsed_ms': float}`.
  - 최종 단계 dict에 `evidence: list[dict]`(토론에서 인용된 근거 스냅샷).
  - 모델에게 보내는 근거 모양: `{'id', 'title', 'issuer', 'date', 'excerpt'}` (`date`는 `published_on` 또는 `version`).
  - 호출 기록에 `cached_tokens`.

- [ ] **Step 1: 실패하는 테스트 작성**

- `test_issues_step_asks_for_search_terms`: 쟁점 단계 payload의 스키마 항목에 `search_terms`가 있다.
- `test_first_statement_gets_issue_evidence_and_later_ones_reuse_it`: 자료 하나를 넣고 쟁점에 `search_terms=['기초연구사업']`. 첫 발언: payload에 `tools`와 `tool_choice`가 없고, 입력 JSON의 키 순서가 `pages`, `issue_evidence`, `history`로 시작하며, 스키마 `evidence.items.properties.id.enum == ['E1']`. 저장된 단계에 `evidence[0]['id'] == 'E1'`과 `search['found'] == 1`. 같은 쟁점의 두 번째 발언은 `related`를 부르지 않고(패치해 호출 수 0) 같은 근거를 받는다.
- `test_issue_without_evidence_omits_the_field`: 맞는 자료가 없으면 단계에 `evidence == []`, 스키마에 `evidence`가 없고 발언은 저장된다.
- `test_evidence_ids_stay_unique_across_issues_and_retries`: 첫 쟁점 근거가 E1~E2이면 둘째 쟁점은 E3부터. 첫 발언이 검증 오류로 재시도돼도 저장된 근거는 한 벌이다.
- `test_added_note_issues_search_with_their_own_words`: 사용자가 추가한 메모 쟁점의 첫 발언도 `issue + reason` 낱말로 찾은 근거를 받는다.
- `test_final_gets_only_the_cited_evidence`: 토론에서 E2만 인용했으면 최종 입력의 `evidence`는 E2 하나이고 스키마 enum도 `['E2']`. 인용이 없으면 `evidence` 칸이 없다.
- `test_runs_without_the_evidence_prompt_read_the_document_only`: `run.prompts`에서 `evidence`를 뺀 실행은 근거 없이 진행된다(`evaluate --no-sources`도 이 키를 뺀다).
- `test_call_log_keeps_cached_tokens`: 응답 usage에 `prompt_tokens_details.cached_tokens=1024`(chat) 또는 `input_tokens_details.cached_tokens`(responses)가 있으면 호출 기록에 `cached_tokens == 1024`.
- 기존 검색 강제·도구 라운드 테스트(`test_agent_searches_then_answers...`, `test_step_limit_forces...` 중 sources 부분)는 지우거나 사회자 메모 도구 기준으로 남긴다.

- [ ] **Step 2: 실패 확인** — FAIL.

- [ ] **Step 3: 구현**

- `generate(run, stage, data, schema, check, evidence=False, role=None, notes=None)`: 지시문에 `run.prompts['evidence']`를 `evidence`일 때 더한다. 도구는 사회자 메모 도구만 남는다. 수정 재호출 입력의 `server_sources`를 없앤다. `agent_loop`의 `search_first`를 없앤다.
- `uses_sources(run, stage)`는 `'evidence' in run.prompts`를 본다.
- `issue_evidence(run, issue) -> tuple[list[dict], dict | None]`: 이 쟁점의 첫 발언 단계에 저장된 `evidence`가 있으면 `(그 목록, None)`, 없으면 `related(run.pages, terms, run.as_of, 지금까지 저장된 근거 수 + 1)`을 불러 `(목록, search 기록)`. `terms`는 `issue.get('search_terms')` 또는 메모 쟁점이면 `issue`와 `reason`을 공백으로 나눈 낱말.
- `debate()`: 근거를 쓰면 `data`를 `{'pages': ..., 'issue_evidence': 모델용 근거, **나머지}` 순서로 만들고, `report('debate', targets, evidence_ids=ids)`. 첫 발언이면 단계에 `evidence`와 `search`를 저장한다. `check_sources`와 `research`는 없앤다.
- `advance()`의 `final`: 토론 단계 항목의 `evidence[].id`를 모아 저장된 근거에서 고른 스냅샷을 `data`의 `pages` 다음에 `evidence`로 넣고 `report('final', targets, others, ids)`, 단계에 `evidence` 저장.
- `call_model`: `cached_tokens=((usage.get('input_tokens_details') or usage.get('prompt_tokens_details') or {}).get('cached_tokens'))`.
- `dummy.py`: 쟁점 항목에 `search_terms=['더미 검색어']`, 발언·최종 항목은 스키마에 `evidence`가 있으면 첫 번호로 `[{'id': ..., 'finding': '더미 데이터: 자료에서 확인한 내용'}]`, 없으면 칸을 넣지 않는다.
- `evaluate.py`: `run.prompts.pop('evidence')`.
- 프롬프트: `evidence.md`(주어진 `issue_evidence`/`evidence`만 근거로 쓰고 `id`로 인용, `finding`은 그 자료에서 확인한 내용 40자 안팎, 관련 없으면 비움, 자료 내용을 문서의 규정처럼 말하지 않고 기관과 날짜를 밝힘, 의견 자료 건수를 여론으로 쓰지 않음). `issues.md`에 `search_terms` 규칙(설계 5.3). `debate.md` 8행과 `final.md` 6행의 검색 문장을 근거 사용 문장으로 바꾼다. `common.md`의 `server_sources` 언급을 `issue_evidence`, `evidence`로 바꾼다. `lang_en.md`: search_terms는 짧은 한국어.

- [ ] **Step 4: 통과 확인** — 전체 테스트 PASS.

- [ ] **Step 5: 커밋(요청 시)**

### Task 5: 화면(근거 목록만)

**Files:**
- Modify: `server/agents/progress.py`, `server/views.py`, `server/templates/evidence.html`, `server/templates/review.html`(포함 조건), `locale/en/LC_MESSAGES/django.po/.mo`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: 단계의 `evidence` 목록과 항목의 `evidence` 인용(Task 4)
- Produces: `cited_sources(steps) -> dict[id, snapshot]`; `display_steps`가 각 항목에 `sources`(기존 모양: `finding, quote=excerpt, title, version, page, kind, source_url, source_id`)를 채운다. `evidence(run) -> list[dict]`: 근거로 쓴 문서만, 처음 인용된 순서, 각 `{source_id, title, issuer, version, kind, source_url, cites: [{label, page, finding, quote}]}`.

- [ ] **Step 1: 실패하는 테스트 작성**

- `test_page_five_lists_only_the_documents_the_agents_cited`: 근거 E1(인용), E2(미인용)가 있는 완료 실행. 5쪽에 E1 문서 제목, finding, 발췌, 원문 링크가 있고 E2 제목은 없다. '찾지 못했어요', '자료 조회', '찾아봤지만', '검수를 통과한', '검색 결과 목록을 저장하기 전'이 없다. 최종 카드에 finding이 보인다.
- `test_page_five_has_no_panel_without_cited_sources`: 인용이 없으면 `id="evidence"`가 없다.
- `test_old_runs_still_list_their_cited_sources`: 옛 구조(`research`, 항목 `sources`에 quote와 스냅샷)인 실행도 같은 목록과 카드가 보인다.
- 영어 화면 테스트의 5쪽 단언을 새 목록 기준으로 고친다. 기존 패널 테스트 두 개는 지운다.

- [ ] **Step 2: 실패 확인** — FAIL.

- [ ] **Step 3: 구현** — `evidence.html`은 머리글과 문서 목록만(문서마다 `details.glass.version-details` open, 제목, 기관·판본, 인용 줄 `label · N쪽 · finding`, `blockquote` 발췌, 원문 보기). `review.html`은 `{% if phase == 'proposal' and complete and evidence %}`. `views.py`는 `corpus`와 `Count`, `Source` import를 지운다. `makemessages` 후 새 문구를 번역하고 `msgfmt`.

- [ ] **Step 4: 통과 확인** — 전체 PASS.

- [ ] **Step 5: 커밋(요청 시)**

### Task 6: 규칙·문서와 실제 자료 검증

**Files:**
- Modify: `AGENTS.md`, `docs/PRODUCT_PLAN.md`, `docs/DATA_PLAN.md`, `docs/DESIGN.md`, `README.md`, `docs/IMPLEMENTATION_STATUS.md`
- Data: `data/reviewed/briefing.jsonl.gz`(생성, 커밋은 요청 시 `git add -f`)

- [ ] **Step 1: 문서** — AGENTS.md 서버 자료 규칙과 데이터 관문 규칙을 설계 5.8대로 바꾼다. 나머지 문서는 검색 도구, 검색 강제, `sources.md`, 5쪽 패널 설명을 새 구조로 맞춘다. IMPLEMENTATION_STATUS에 2026-11-18 항목(오늘 앞서 적은 주제어 항목을 이 변경으로 대체)을 쓴다.

- [ ] **Step 2: 수집** — `DJANGO_DEBUG=1 .venv/bin/python manage.py collect_briefing`. 기대: 약 245개 창, 수천 행, 파일 크기 기록.

- [ ] **Step 3: 적재 시간** — `load_sources`를 처음(새 SQLite 복사본)과 두 번째에 각각 `time`으로 잰다. 기대: 두 번째는 몇 초.

- [ ] **Step 4: 검색 품질** — 6~10번 문서의 쟁점마다 사람이 고른 검색어(예: 기초연구사업·신진연구자·한국연구재단, 첫 취업지원·국민취업지원제도·일경험, 대학 AI·생성형 AI·교육부)로 `related()`를 돌려 결과 제목을 읽는다. 관련 없는 문서가 섞이면 상수를 조정하고 Task 3 테스트가 그대로 통과하는지 확인한다.

- [ ] **Step 5: 전체 검증** — 전체 테스트, `makemigrations --check`, 더미 모드 HTTP E2E(한국어·영어; 5쪽에 '의견서'와 상태 문구가 없음).

- [ ] **Step 6: 커밋(요청 시)**
