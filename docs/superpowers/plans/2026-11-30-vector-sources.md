# 서버 자료 벡터 검색과 자동 수집 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 쟁점 근거 검색을 ko-sroberta 임베딩과 pgvector로 바꾸고, 배포된 서버가 정책브리핑 새 뉴스를 매일 스스로 받아 임베딩한다.

**Architecture:** 문서를 조항(Chunk)으로 나눠 노트북에서 임베딩한 벡터를 저장소 파일로 넣고, `load_sources`가 PostgreSQL의 `vector(768)` 열에 적재한다. 실행 중에는 앱 안의 int8 ONNX 모델이 쟁점 질의만 임베딩하고 pgvector가 코사인 상위 후보를 고른다. SQLite(로컬 개발·기존 테스트)나 모델이 없을 때는 지금의 낱말 일치 검색으로 돌아간다. wsgi에서 시작하는 백그라운드 스레드가 모델을 미리 올리고, 24시간마다 최근 3일 치 뉴스를 받아 넣고, 벡터가 빈 조항을 채운다.

**Tech Stack:** Django 5.2, PostgreSQL 16 + pgvector 0.8.6(VibeHub), onnxruntime, tokenizers, numpy. 모델 내보내기에만 torch·transformers·onnx(노트북 전용 가상환경).

**Spec:** `docs/superpowers/specs/2026-11-29-vector-sources-design.md`

**선행 조건 (사용자 결정):** 작업 트리에 커밋하지 않은 변경(runner.py, models.py, tests.py, `0018_issuenote_search_terms.py` 등)이 있다. 이 계획은 그 변경 위에서 시작하며 새 migration은 0018에 의존한다. 실행 전에 사용자가 그 변경을 커밋하거나 정리한다.

## Global Constraints

- 앱 컨테이너 메모리 512MB, CPU 0.5코어. 서버 런타임에 torch를 넣지 않는다.
- 모델: `jhgan/ko-sroberta-multitask`, **per-channel** int8 동적 양자화 ONNX(`quantize_dynamic(..., weight_type=QInt8, per_channel=True)`), 768차원, 평균 풀링 후 L2 정규화, 접두어 없음, 최대 128토큰. 기본 양자화는 fp32 대비 코사인 0.96으로 품질이 떨어져 쓰지 않는다.
- 조항 길이 `CHUNK_CHARS = 180`(128토큰 이내, 2026-11-30 측정으로 확정). 벡터 열은 `halfvec(768)`, 인덱스 없이 전체 비교(조항 수만 개 수준이라 정확하고 충분히 빠름).
- 추론은 프로세스 전체에서 `threading.Lock` 하나로 한 번에 하나만 돈다(측정: 동시 16개 무잠금 320MB, 잠금 300MB).
- ONNX 세션: `enable_cpu_mem_arena=False`, `enable_mem_pattern=False`, `intra_op_num_threads=1`, 서버에서는 한 번에 한 문장씩 임베딩.
- 저장소의 어떤 파일도 100MB를 넘지 않는다(GitHub origin 제한). 모델은 텐서별 외부 데이터 파일로, 벡터는 2만 행 단위 파일로 나눈다.
- 문서와 질의는 저장소의 같은 모델 파일로 임베딩한다.
- `related()`의 반환 형식(키 집합 `id, source_id, page, kind, title, issuer, version, published_on, source_url, excerpt`)과 발췌 400자 상한을 유지한다. 화면과 프롬프트는 바꾸지 않는다.
- 모델 호출 수를 늘리지 않는다. 검색은 쟁점당 1초 안에 끝낸다.
- 자동 수집도 `collect_briefing.row()`의 기술·권리 관문을 그대로 쓴다.
- 커밋은 태스크마다 하되 push는 마지막 태스크에서 사용자 승인 뒤에만 한다.
- 백그라운드 스레드는 주기마다 `django.db.close_old_connections()`를 부른다.
- 정책브리핑 뉴스 임베딩 범위: **사용자 결정 대기**(청년 관련 뉴스만이면 조항 약 9,800개, 전부면 약 61,000개). 결정 전까지 계획은 `youth_related(row) -> bool` 필터(제목과 본문 앞 300자에 `청년|대학생|청소년|사회초년|신혼`)를 두는 쪽으로 쓴다.

## Review Focus

1. 백그라운드 스레드가 모델을 아직 올리지 못했을 때 토론이 시작되면, 기다리지 않고 낱말 일치로 근거를 찾는다. → Task 4의 `test_related_falls_back_while_model_loads`.
2. 새 뉴스 수집이 실패해도(키 없음, 네트워크 오류, XML 오류) 웹 서버와 스레드가 죽지 않고 다음 주기에 다시 시도한다. → Task 7의 `test_refresh_survives_fetch_error`.
3. 컨테이너가 재시작되어도 서버가 직접 받은 뉴스와 그 벡터는 남고, 파일에서 관문을 잃은 자료만 지워진다. → Task 5의 `test_load_keeps_server_fetched_briefing`.
4. 관련 자료가 하나도 기준을 넘지 못하면 빈 목록을 낸다. 무관한 자료로 5칸을 채우지 않는다. → Task 4의 `test_related_returns_nothing_below_threshold`.
5. 업로드한 문서가 서버 자료에도 있으면, 그 문서의 조항은 근거로 돌아오지 않는다. → Task 4의 `test_related_vector_skips_uploaded_document`.

---

### Task 0: 로컬 PostgreSQL과 의존성 준비

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: pgvector 설치와 서버 시작**

Run: `brew install pgvector && brew services start postgresql@17 && createdb policylens`
Expected: `pg_isready`가 `accepting connections`.

- [ ] **Step 2: 확장 확인**

Run: `psql policylens -c "CREATE EXTENSION IF NOT EXISTS vector; SELECT extversion FROM pg_extension WHERE extname='vector'"`
Expected: 버전 한 줄(0.8.x). 이후 PostgreSQL 테스트는 `POLICYLENS_DB_DATABASE_URL=postgresql://$USER@localhost:5432/policylens .venv/bin/python manage.py test server`로 돈다.

- [ ] **Step 3: `requirements.txt`에 `onnxruntime>=1.20,<2`, `tokenizers>=0.20,<1`, `numpy>=1.26,<3` 추가 후 설치**

Run: `.venv/bin/pip install -r requirements.txt && .venv/bin/python manage.py test server`
Expected: 기존 테스트 전부 PASS(SQLite).

- [ ] **Step 4: Commit** `git add requirements.txt && git commit -m "Add the runtime dependencies for vector search"`

### Task 1: (완료, 2026-11-30) 조항 길이와 기준값

180자·128토큰에서 Qwen 상위 5건과의 겹침: 글자 BM25 0.24, e5-small 0.26, ko-sroberta 기본 int8 0.33, **per-channel int8 0.34**(Qwen 1위가 상위 5건에 듦 0.57). per-channel 모델의 질의별 유사도 중앙값은 1위 0.641, 5위 0.576, 30위 0.519이므로 `MIN_SIMILARITY` 초기값은 0.55. 아래 단계는 기록으로만 남긴다.


설계 3항. 노트북 측정 환경(`<scratchpad>/qwen`, 없으면 torch·transformers·onnx·onnxruntime·llama-cpp-python 가상환경을 새로 만든다)에서 2026-11-30 비교 방식(`bench.json`, `qwen_ref.py`, `measure_small.py`, `compare_small.py`)을 200자 조항으로 한 번 더 돌린다.

- [ ] **Step 1:** `bench.json`의 조항을 200자로 다시 자르고(같은 문서·뉴스 표본, seed 7) Qwen과 ko-sroberta 벡터를 다시 계산한다.
- [ ] **Step 2:** `compare_small.py`로 200자 결과를 얻는다. 500자 결과(겹침 0.32, 1위 포함 0.47)보다 겹침이 높으면 `CHUNK_CHARS = 200`, 아니면 500으로 정한다.
- [ ] **Step 3:** 두 결과와 결정을 설계 문서의 측정 결과 절에 한 줄로 기록하고, ko-sroberta 유사도 분포(질의별 1위·5위 값의 중앙값)도 적는다. 이 값이 Task 4의 `MIN_SIMILARITY` 초기값이 된다(5위 중앙값보다 조금 낮게).
- [ ] **Step 4: Commit** `git add docs/superpowers/specs/2026-11-29-vector-sources-design.md && git commit -m "Record the chunk length comparison"`

### Task 2: 모델 파일과 임베딩 모듈

**Files:**
- Create: `scripts/export_embedding_model.py`
- Create: `server/embedding_model/` (`model.onnx`, 텐서별 외부 데이터 파일, `tokenizer.json`)
- Create: `server/agents/tools/embedding.py`
- Test: `server/tests.py` (새 `EmbeddingTests(SimpleTestCase)`)

**Interfaces:**
- Produces: `embedding.MODEL_DIR: Path`(= `BASE_DIR / 'server' / 'embedding_model'`), `embedding.DIM = 768`, `embedding.encode(texts: list[str]) -> numpy.ndarray`(shape `(n, 768)`, float32, 행마다 L2 노름 1), `embedding.loaded() -> bool`(모델이 이미 메모리에 있는가, 불러오지 않음), `embedding.enabled() -> bool`(`connection.vendor == 'postgresql'`이고 `MODEL_DIR / 'model.onnx'`가 있음)

- [ ] **Step 1: 내보내기 스크립트 작성** `scripts/export_embedding_model.py <out_dir>`: AutoModel을 `forward(input_ids, attention_mask) -> last_hidden_state` 래퍼로 감싸 `torch.onnx.export(..., opset_version=17, dynamo=False)`, `onnxruntime.quantization.quantize_dynamic(QInt8)`, 그 뒤 `onnx.save_model(model, out/'model.onnx', save_as_external_data=True, all_tensors_to_one_file=False, size_threshold=1024)`로 텐서를 파일별로 나눈다. 양자화는 Global Constraints의 per-channel 설정. `server/embedding_model/README.md`에 출처(jhgan/ko-sroberta-multitask, 바탕 KLUE-RoBERTa), 라이선스 CC BY-SA 4.0, 양자화했다는 변경 사실을 적는다. `tokenizer.backend_tokenizer.save(out/'tokenizer.json')`. 노트북 전용이므로 Django를 import하지 않는다.
- [ ] **Step 2: 실행하고 파일 크기 확인**

Run: `<torch venv>/bin/python scripts/export_embedding_model.py server/embedding_model && find server/embedding_model -size +90M`
Expected: 출력 없음(90MB 넘는 파일 없음), 전체 약 110MB.

- [ ] **Step 3: 실패하는 테스트 작성**

```python
class EmbeddingTests(SimpleTestCase):
    def test_encode_is_normalized_and_semantic(self):
        vectors = embedding.encode(['청년 월세 지원 자격', '월세를 지원받는 청년의 조건', '농업기계 임대 사업 안내', '청년 월세 지원 자격'])
        self.assertEqual(vectors.shape, (4, 768))
        self.assertTrue(numpy.allclose(numpy.linalg.norm(vectors, axis=1), 1, atol=1e-4))
        self.assertTrue(numpy.allclose(vectors[0], vectors[3], atol=1e-5))
        self.assertGreater(vectors[0] @ vectors[1], vectors[0] @ vectors[2] + 0.1)
```

- [ ] **Step 4:** Run `.venv/bin/python manage.py test server.tests.EmbeddingTests` → FAIL(`embedding` 없음)
- [ ] **Step 5: `server/agents/tools/embedding.py` 구현.** 세션과 토크나이저는 처음 `encode`할 때 `threading.Lock` 안에서 한 번 만든다. 토크나이저는 `enable_truncation(128)`, 문장 하나씩 `session.run` 후 attention mask 평균 풀링과 정규화. 세션 옵션은 Global Constraints 값.
- [ ] **Step 6:** Run 같은 명령 → PASS
- [ ] **Step 7: 원본과의 일치 확인(노트북 가상환경).** sentence-transformers fp32(`max_seq_length=128`)로 조항 60개와 쟁점 20개를 임베딩해 ONNX 결과와 비교한다. 코사인 평균 0.99 이상, 최소 0.98 이상이어야 한다(2026-11-30 측정 0.994/0.988). 미달이면 내보내기를 고친다.
- [ ] **Step 8: Commit** `git add scripts/export_embedding_model.py server/embedding_model server/agents/tools/embedding.py server/tests.py && git commit -m "Add the int8 ko-sroberta embedding model"`

### Task 3: Chunk 테이블과 조항 나누기

**Files:**
- Modify: `server/models.py` (Source 아래)
- Create: `server/migrations/0019_chunk.py`
- Create: `server/agents/tools/chunks.py`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `embedding.encode`, `embedding.enabled`
- Produces:
  - `Chunk(source=ForeignKey(Source, CASCADE, related_name='chunks'), page=IntegerField(), order=IntegerField(), text=TextField(), text_hash=CharField(max_length=16))`, `unique_together=('source', 'order')`. PostgreSQL에서만 `embedding halfvec(768)` 열이 있다. 인덱스는 두지 않는다. ORM 필드가 아니다.
  - `chunks.CHUNK_CHARS: int`(Task 1 값), `chunks.split(pages: list[str]) -> list[tuple[int, str]]`(쪽 번호는 1부터, 공백만 있거나 40자 미만 조각은 버림, 각 조각은 `CHUNK_CHARS` 이하, 문단 경계 `\n\n`에서 먼저 자르고 넘치면 글자 수로 자름)
  - `chunks.text_hash(text: str) -> str`(sha256 hex 앞 16자)
  - `chunks.replace_chunks(source: Source, vectors: dict[str, numpy.ndarray] | None = None) -> int`: 그 자료의 조항을 지우고 다시 만든다. PostgreSQL이면 `vectors`에 해시가 있는 조항의 `embedding`을 채운다. 만든 조항 수를 돌려준다.
  - `chunks.fill_missing(limit: int = 200) -> int`: PostgreSQL에서 `embedding IS NULL`인 조항을 `limit`개까지 `embedding.encode`로 채운다. SQLite면 0.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_split_numbers_pages_and_caps_length(self):
    pages = ['짧다', '가' * 60 + '\n\n' + '나' * (CHUNK_CHARS + 30)]
    parts = split(pages)
    self.assertEqual({page for page, _ in parts}, {2})
    self.assertTrue(all(len(text) <= CHUNK_CHARS for _, text in parts))
    self.assertEqual(''.join(text for _, text in parts).replace('\n', ''), '가' * 60 + '나' * (CHUNK_CHARS + 30))

def test_replace_chunks_rebuilds_rows(self):
    source = self.add_source(pages=['가' * 300])
    first = replace_chunks(source)
    self.assertEqual(replace_chunks(source), first)
    self.assertEqual(source.chunks.count(), first)
```

(두 테스트 모두 `ReviewFlowTests`에 둔다. 두 번째는 `add_source`를 쓴다. 마지막 조각이 40자 미만이면 버려지므로 첫 테스트는 그 경우가 생기지 않는 길이를 쓴다.)

- [ ] **Step 2:** Run `.venv/bin/python manage.py test server -k split -k replace_chunks` → FAIL
- [ ] **Step 3: 모델, migration, `chunks.py` 구현.** migration은 `CreateModel` 다음에 `RunPython(add_vector, remove_vector)`를 둔다. `add_vector`는 `schema_editor.connection.vendor != 'postgresql'`이면 아무것도 하지 않고, 아니면 `CREATE EXTENSION IF NOT EXISTS vector`, `ALTER TABLE server_chunk ADD COLUMN embedding halfvec(768)`을 실행한다. 벡터 쓰기는 `UPDATE server_chunk SET embedding = %s::halfvec WHERE id = %s`에 `'[' + ','.join(f'{x:.6f}') + ']'` 문자열을 넘긴다(pgvector 파이썬 패키지 없이).
- [ ] **Step 4:** Run SQLite와 PostgreSQL 양쪽 전체 테스트 → PASS. PostgreSQL에서 `psql test_policylens`가 남지 않으므로, 열 존재는 `test_chunk_has_vector_column`(`@skipUnless(connection.vendor == 'postgresql')`, `information_schema.columns`에서 `server_chunk.embedding` 조회)로 확인한다.
- [ ] **Step 5: `fill_missing` 테스트(PostgreSQL 전용)**: 조항 3개를 만든 뒤 `fill_missing()`이 3을 돌려주고 다시 부르면 0. `embedding.encode`는 `patch`로 고정 벡터를 돌려주게 한다.
- [ ] **Step 6: Commit** `git add server/models.py server/migrations/0019_chunk.py server/agents/tools/chunks.py server/tests.py && git commit -m "Store sources as embedded chunks"`

### Task 4: 벡터 검색으로 근거 찾기

**Files:**
- Modify: `server/agents/tools/sources.py:21` (`related`)
- Modify: `server/agents/runner.py:142` (`issue_evidence`)
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `embedding.enabled`, `embedding.loaded`, `embedding.encode`, `Chunk`
- Produces: `related(upload, terms, as_of, start, issue='') -> list[dict]`(반환 형식 불변). 지금 본문은 `lexical(upload, terms, as_of, start)`로 이름만 바꾼다. 상수 `CANDIDATES = 30`, `MIN_SIMILARITY = 0.55`(Task 8에서 확정).

- [ ] **Step 1: 실패하는 테스트 작성(PostgreSQL 전용 클래스 `VectorSearchTests(TestCase)`, `@skipUnless(connection.vendor == 'postgresql')`).** `embedding.encode`와 `embedding.loaded`를 `patch`한다. 가짜 인코더는 텍스트에 `월세`가 있으면 축 0, `농업`이면 축 1 방향 단위벡터를 돌려준다.
  - `test_related_vector_ranks_by_meaning`: `월세` 조항 자료가 `농업` 자료보다 먼저, 반환 키 집합이 Global Constraints와 같고, `excerpt`가 그 조항 텍스트, `page`가 조항의 쪽.
  - `test_related_returns_nothing_below_threshold`: `농업` 자료만 있을 때 `issue='월세 지원'`이면 `[]`.
  - `test_related_vector_skips_uploaded_document`: 업로드 본문과 같은 자료는 빠진다.
  - `test_related_vector_respects_as_of`: `as_of`보다 늦은 자료와 의견(kind='opinion')은 빠진다.
  - `test_related_vector_one_excerpt_per_source`: 한 자료의 조항 여러 개가 맞아도 그 자료는 한 번만, 가장 가까운 조항으로.
- [ ] **Step 2: 대체 경로 테스트(SQLite에서도 돎)**
  - `test_related_falls_back_while_model_loads`: `embedding.enabled`가 참이고 `embedding.loaded`가 거짓이면 `encode`를 부르지 않고 `lexical` 결과를 돌려준다.
  - 기존 `test_related_*` 다섯 개는 SQLite에서 그대로 통과해야 한다.
- [ ] **Step 3:** Run → 새 테스트 FAIL
- [ ] **Step 4: 구현.** `related`는 `enabled() and loaded()`가 아니면 `lexical`을 부른다. 벡터 경로: 질의 = `issue + ' ' + ' '.join(terms)`를 한 번 임베딩하고, 원시 SQL로 `SELECT chunk.id, 1 - (embedding <=> %s::halfvec) AS similarity ... ORDER BY embedding <=> %s::halfvec LIMIT CANDIDATES`를 `as_of` 조건(지금 `lexical`과 같은 의미: `published_on <= as_of AND kind = 'policy'`)과 함께 실행한다. `MIN_SIMILARITY` 미만을 버리고, 자기 문서 제외 규칙은 `lexical`의 두 조건을 그대로 쓰고, 자료당 가장 높은 조항 하나만 남긴다. 순위 = 유사도 + 지금의 희귀 낱말 가중치 합의 0.05배(낱말 일치는 동점을 가르는 정도로만). 발췌는 맞은 조항에 같은 자료·같은 쪽의 다음 조항(없으면 앞 조항)을 이어 붙여 400자로 자른 것. 조항이 180자라서 하나만 넘기면 지금(400자)보다 맥락이 줄기 때문이다.
- [ ] **Step 5:** `runner.issue_evidence`에서 `related(..., issue=issue['issue'])`로 넘긴다. 검색 기록 딕셔너리(`{'terms', 'found', 'elapsed_ms'}`)에 `'mode': 'vector' | 'lexical'`을 더한다. `related`가 어느 경로를 탔는지 알 수 있게 반환하지 말고, `issue_evidence`에서 `embedding.enabled() and embedding.loaded()`로 같은 판정을 한다.
- [ ] **Step 6:** Run SQLite·PostgreSQL 전체 테스트 → PASS
- [ ] **Step 7: Commit** `git add server/agents/tools/sources.py server/agents/runner.py server/tests.py && git commit -m "Find issue evidence with pgvector, falling back to word matching"`

### Task 5: 적재와 대량 임베딩

**Files:**
- Modify: `server/management/commands/load_sources.py`
- Create: `server/management/commands/embed_sources.py`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `chunks.split`, `chunks.text_hash`, `chunks.replace_chunks`, `embedding.encode`
- Produces:
  - `load_sources.collect(data: Path) -> dict[str, dict]`: 지금 `handle` 앞부분(세 파일 읽기와 관문 판정)을 옮긴 것. 각 값에 `search_text`, `digest`까지 들어 있다.
  - `load_sources.with_digest(fields: dict) -> dict`: `search_text`와 `digest`를 더해 돌려준다(Task 7이 재사용).
  - `load_sources.saved_vectors(data: Path) -> dict[str, numpy.ndarray]`: `data/reviewed/chunks/hashes.json`(해시 목록)과 `data/reviewed/chunks/vectors-000.npy`, `vectors-001.npy` …(float16, 파일당 최대 2만 행, 해시 목록 순서)을 읽어 해시 → 벡터. 파일이 없으면 `{}`.
  - `load_sources.PROBE = '청년 월세 지원 대상의 소득 기준'`: `embed_sources`가 이 문장의 벡터를 `data/reviewed/chunks/probe.npy`에 함께 쓴다(Task 7이 서버에서 비교).
  - `embed_sources` 명령: `collect()`의 모든 자료를 `split`하고, `saved_vectors`에 있는 해시는 재사용하고 나머지만 `encode`해서 위 파일들을 다시 쓴다. 진행 상황을 1천 조항마다 출력한다.

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_load_keeps_server_fetched_briefing`: DB에 `briefing-999`(파일에 없음)와 `briefing-1`(파일에서 관문 `hold`)이 있을 때 `call_command('load_sources')` 뒤 `briefing-999`는 남고 `briefing-1`은 지워진다. 임시 `BASE_DIR`은 기존 load_sources 테스트 방식을 따른다(`grep -n "load_sources" server/tests.py`).
  - `test_load_builds_chunks_for_new_and_changed_sources`: 새 자료와 내용이 바뀐 자료만 조항을 다시 만들고, 바뀌지 않은 자료의 조항 id는 그대로다.
  - `test_embed_sources_reuses_saved_vectors`(SQLite): `encode`를 `patch`해 호출 횟수를 센다. 한 번 돌린 뒤 같은 데이터로 다시 돌리면 `encode`가 불리지 않고, 쪽 하나를 바꾸면 바뀐 조항만큼만 불린다.
- [ ] **Step 2:** Run → FAIL
- [ ] **Step 3: 구현.** `load_sources.handle`은 `collect()` → 기존 생성·수정·삭제 → 새 자료와 바뀐 자료마다 `replace_chunks(source, saved_vectors(data))`. `embed_sources`와 `load_sources`는 briefing 행 가운데 `youth_related(row)`가 거짓인 뉴스의 조항은 만들지 않는다(Source 행은 지금처럼 적재해 낱말 일치 대체 경로에 남긴다). `saved_vectors`는 float16 그대로 둔다(컨테이너 512MB). 삭제 대상 계산에서 `doc_id`가 `briefing-`으로 시작하고 briefing 파일의 어떤 행에도 없는 것은 뺀다. `saved_vectors`는 한 번만 읽는다. 출력 문장에 조항 수를 더한다.
- [ ] **Step 4:** Run SQLite·PostgreSQL 전체 테스트 → PASS
- [ ] **Step 5: Commit** `git add server/management/commands/load_sources.py server/management/commands/embed_sources.py server/tests.py && git commit -m "Load chunk vectors with sources and add embed_sources"`

### Task 6: 정책브리핑 증분 수집

**Files:**
- Modify: `server/management/commands/collect_briefing.py`
- Test: `server/tests.py`

**Interfaces:**
- Produces: `collect_briefing` 기본 동작이 증분이 된다. 파일이 있으면 그 안의 가장 늦은 `published_on`의 2일 전부터 오늘까지만 받아 `doc_id` 기준으로 합친다(새 행이 덮어씀). `--full`이면 지금처럼 `--days`(기본 730) 전체를 받아 덮어쓴다.

- [ ] **Step 1: 실패하는 테스트 작성** `test_collect_briefing_merges_recent_days`: 기존 파일에 2026-11-20 행 하나, `news_window`를 `patch`해 11-18~11-29 사이 새 항목 하나(테스트의 `news_item` 도우미)를 돌려주면, 첫 호출의 시작일이 `date(2026, 11, 18)`이고 파일에 두 행이 남는다. 오늘 날짜는 `collect_briefing`의 `datetime`을 `patch`해 2026-11-29로 고정한다.
- [ ] **Step 2:** Run → FAIL
- [ ] **Step 3: 구현.** 받은 범위 계산만 바꾸고 3일 창·100건 분할 로직은 그대로 쓴다.
- [ ] **Step 4:** Run → PASS
- [ ] **Step 5: 빠진 133건 복구(데이터, 코드 아님).** `briefing.jsonl.gz.bak-2026-11-29`의 행 가운데 현재 파일에 없는 `doc_id`만 합쳐 다시 쓴다. 결과 행 수가 5,604인지 확인한다. `data/`는 .gitignore 대상이므로 `git add -f data/reviewed/briefing.jsonl.gz`.
- [ ] **Step 6: Commit** `git add server/management/commands/collect_briefing.py server/tests.py && git add -f data/reviewed/briefing.jsonl.gz && git commit -m "Collect policy briefing news incrementally"`

### Task 7: 서버 백그라운드 수집과 모델 예열

**Files:**
- Create: `server/background.py`
- Modify: `server/wsgi.py`
- Test: `server/tests.py`

**Interfaces:**
- Consumes: `collect_briefing.row`, `policy_suggest.news_window`, `load_sources.with_digest`, `chunks.replace_chunks`, `chunks.fill_missing`, `embedding.encode`
- Produces: `background.refresh_briefing(today: date | None = None) -> int`(최근 3일 치를 받아 관문을 통과하고 DB에 없는 뉴스만 Source와 조항으로 넣고, 넣은 수를 돌려줌), `background.start() -> None`(데몬 스레드 하나만 시작: `encode([PROBE])`로 예열하면서 `probe.npy`가 있으면 코사인을 `embedding parity <값>`으로 로그에 남김 → 반복 { `refresh_briefing()` → `fill_missing()`을 0이 될 때까지 → 24시간 대기 }, 각 단계의 예외는 `logging`으로 남기고 다음 주기로 넘어감)

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_refresh_adds_only_new_passing_news`: `news_window`를 `patch`해 새 항목, 이미 DB에 있는 항목, 본문이 짧아 관문 `hold`인 항목을 돌려주면 1을 돌려주고 새 항목의 조항이 생긴다.
  - `test_refresh_survives_fetch_error`: `news_window`가 `URLError`를 던지면 `start()`의 한 주기 함수가 예외 없이 끝나고 로그를 남긴다. 이를 위해 한 주기를 `background.cycle() -> None`으로 분리하고 `start()`는 `cycle()`과 대기만 반복한다.
- [ ] **Step 2:** Run → FAIL
- [ ] **Step 3: 구현.** `server/wsgi.py`에서 `application` 생성 뒤 `background.start()`를 부른다(`manage.py` 명령과 테스트는 wsgi를 import하지 않으므로 스레드가 뜨지 않는다). `start()`는 모듈 수준 플래그로 두 번 시작하지 않는다.
- [ ] **Step 4:** Run 전체 테스트 → PASS
- [ ] **Step 5: 로컬 확인.** `POLICYLENS_DB_DATABASE_URL=… .venv/bin/python manage.py runserver 127.0.0.1:8001` 뒤 로그에 수집 결과 한 줄이 나오는지 본다(`NEWEST_POLICY_KEY`가 있을 때).
- [ ] **Step 6: Commit** `git add server/background.py server/wsgi.py server/tests.py && git commit -m "Refresh policy briefing news and warm the model in the background"`

### Task 8: 검색 평가와 기준값 확정

**Files:**
- Create: `server/management/commands/eval_retrieval.py`
- Create: `data/reviewed/retrieval_gold.jsonl` (사람이 작성)
- Test: `server/tests.py`

**Interfaces:**
- Produces: `eval_retrieval` 명령. 각 행 `{"issue": str, "terms": [str], "relevant": [doc_id]}`에 대해 `lexical`과 벡터 경로(`related`를 PostgreSQL·모델 로드 상태에서)의 상위 5건 적중률(정답 doc_id가 하나라도 있으면 1)과 평균 정답 비율을 표로 출력한다. `--min-similarity`로 기준값을 바꿔 볼 수 있다. 함수 `hit_at_5(found: list[str], relevant: list[str]) -> int`.

- [ ] **Step 1: 테스트** `test_hit_at_5`: `hit_at_5(['a', 'b'], ['b']) == 1`, `hit_at_5(['a'], ['c']) == 0`, `hit_at_5([], ['c']) == 0`.
- [ ] **Step 2:** Run → FAIL → 구현 → PASS
- [ ] **Step 3: 정답 작성(사용자).** `data/reviewed/runs/`의 실제 쟁점 20~30개를 골라 관련 서버 자료 doc_id를 사람이 표시한다. 이 단계는 사용자에게 요청하고 끝날 때까지 다음 단계로 가지 않는다.
- [ ] **Step 3b (선택, 사용자 승인 필요): LLM 판정 평가.** 사람 정답이 늦어지면, 쟁점 40개마다 낱말 검색·벡터 검색의 상위 5건을 VibeHub 모델(deepseek-v4-flash)에 '이 자료가 쟁점의 근거로 관련 있는가'로 물어 정밀도@5를 잰다. 호출 약 80회. 사람 정답을 대신하지 않고 보조 지표로만 기록한다.
- [ ] **Step 3c (사용자 승인 필요): 근거 인용률.** `evaluate`로 새로 저장한 실행에서 토론 단계가 받은 근거 수와 인용한 근거 수를 세어 표에 더한다(2026-11-30 기준 저장된 실행은 근거 기능 이전 것이라 셀 수 없다). `evaluate`는 모델 호출 비용이 든다.
- [ ] **Step 4:** 노트북 PostgreSQL에 전체 자료를 적재(`load_sources`, Task 9 Step 1의 벡터 파일 필요)하고 `eval_retrieval`을 기준값 3~4개로 돌려 적중률이 가장 높은 값을 `MIN_SIMILARITY`로 정한다. 표를 `docs/IMPLEMENTATION_STATUS.md`에 기록한다.
- [ ] **Step 5: Commit** `git add -f data/reviewed/retrieval_gold.jsonl && git add server/management/commands/eval_retrieval.py server/agents/tools/sources.py server/tests.py docs/IMPLEMENTATION_STATUS.md && git commit -m "Evaluate retrieval and set the similarity threshold"`

### Task 9: 대량 임베딩, 문서, 배포

**Files:**
- Create: `data/reviewed/chunks/` (`hashes.json`, `vectors-*.npy`)
- Modify: `README.md`(서버 자료 절), `AGENTS.md`(Project rules의 서버 자료 문단), `docs/DATA_PLAN.md`(S 절), `docs/IMPLEMENTATION_STATUS.md`

- [ ] **Step 1: 노트북 대량 임베딩.** Run `.venv/bin/python manage.py embed_sources` (Task 8 Step 4보다 먼저 해도 된다). Expected: 조항 수 출력, `find data/reviewed/chunks -size +90M` 출력 없음.
- [ ] **Step 2: 문서 갱신.** README와 AGENTS.md의 "낱말 일치" 설명을 "ko-sroberta 임베딩 + pgvector, SQLite·모델 미로드 시 낱말 일치"로, 서버가 매일 정책브리핑을 받아 넣는다는 사실과 `embed_sources` 절차(`collect_* → 검수 → embed_sources → 커밋`)를 더한다. DATA_PLAN S 절에 같은 내용을 한 문단으로.
- [ ] **Step 3: 전체 테스트** SQLite와 PostgreSQL 양쪽 PASS.
- [ ] **Step 4: Commit** `git add -f data/reviewed/chunks && git add README.md AGENTS.md docs && git commit -m "Ship chunk vectors and document vector search"`
- [ ] **Step 5: push 준비와 승인 요청.** `git fetch vibehub origin && git merge --ff-only vibehub/main`으로 시험 배포·되돌리기 커밋 2개(내용 변화 없음)를 받는다. 빨리감기가 안 되면 `git merge vibehub/main`. origin(GitHub) main은 2026-11-30 기준 VibeHub main보다 20커밋 뒤이므로 origin에도 올릴지 함께 묻는다. 승인 전에는 push하지 않는다.
- [ ] **Step 6: 배포 확인(VibeHub MCP).** `list_deployments`에서 새 배포가 RUNNING, `get_app_logs`에서 `load_sources` 출력의 조항 수와 백그라운드 수집 로그, `get_runtime_status`의 메모리가 모델 예열 뒤에도 460MB 이하. 로그의 `embedding parity`가 0.99 이상(노트북 arm과 서버 x86의 int8 연산 차이 확인). 실제 검토를 한 번 돌려 `issue_evidence` 기록의 `mode`가 `vector`이고 `elapsed_ms`가 1000 미만인지 본다. 결과를 `docs/IMPLEMENTATION_STATUS.md`에 기록하고 커밋한다.
