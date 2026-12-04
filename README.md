# PolicyLens v2

공공정책 문서에서 이해관계자를 추출하고, 역할별 입장과 토론으로 논쟁 지점을 찾아, 내 입장에서 주의할 조항과 에이전트가 근거로 찾아본 서버 자료를 보여주는 독립 Django 프로젝트다. 부동산, 세금, 청년 정책처럼 주제가 다른 문서를 같은 절차로 다룬다. 실제 모델 API를 사용하며 모의 응답은 테스트에서만 사용한다.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# .env에 API 키, 제공자, 모델 이름과 로컬 개발용 DJANGO_DEBUG=1 입력
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver 127.0.0.1:8001
```

영어 화면 문구는 `locale/en/LC_MESSAGES/django.po`에 있다. 문구를 고친 뒤 `.venv/bin/python manage.py makemessages -l en --ignore='.venv/*'`로 목록을 갱신하고 `msgfmt -o locale/en/LC_MESSAGES/django.mo locale/en/LC_MESSAGES/django.po`로 컴파일한다.

## 배포 (VibeHub)

VibeHub GitLab 저장소의 main에 push하면 CI가 루트의 `Dockerfile`로 이미지를 만들고 `https://<app-id>.ai.hy.miwork.ai`에 배포한다. 컨테이너는 시작할 때마다 `migrate`와 `load_sources`를 실행한 뒤 waitress로 3000 포트에서 요청을 받는다. DEBUG는 기본으로 꺼져 있다.

1. VibeHub에서 웹 앱과 PostgreSQL DB를 만들고, 앱의 연결된 내부 리소스에서 DB를 연결한다. 환경변수 prefix는 `POLICYLENS_DB`로 둔다. 앱은 주입된 `POLICYLENS_DB_DATABASE_URL`을 읽는다. DB를 연결하지 않으면 컨테이너 안의 SQLite를 써서 재배포할 때 기록이 사라진다.
2. 런타임 설정에서 컨테이너 포트를 `3000`, 준비 상태 확인을 HTTP 경로 `/healthz`로 둔다.
3. AI Agent 모델 키를 신청한다. 승인되면 `MINIAPP_LLM_BASE_URL`과 `MINIAPP_LLM_API_KEY`가 자동으로 주입되며, `OPENAI_*`를 따로 넣으면 그 값이 우선한다.
4. 환경변수를 넣는다. 바꾼 값은 배포 이력에서 재배포해야 반영된다.
   - Secret: `DJANGO_SECRET_KEY`(`python -c "import secrets; print(secrets.token_urlsafe(50))"`로 만든 값), `NEWEST_POLICY_KEY`(없으면 최신 정책 목록만 비어 보인다)
   - 일반: `DJANGO_ALLOWED_HOSTS=<app-id>.ai.hy.miwork.ai`, `POLICYLENS_API_MODE=chat_completions`, `POLICYLENS_SUMMARY_MODEL=<VibeHub에 등록된 모델명>`
5. 저장소 루트의 `.gitlab-ci.yml`은 VibeHub가 `policylens` 앱에 맞춰 만든 파일이다. 앱 전용 Webhook 주소가 들어 있으므로 앱 ID가 다르면 앱 설정의 "자동 배포가 되지 않아요"에 있는 파일로 바꾼다. 앱에 연결하는 저장소는 VibeHub GitLab(`https://git.vh.miwork.ai`)에 있어야 한다.

서버 자료는 검수를 통과한 파일만 저장소에 들어 있다(`data/reviewed/documents.jsonl`, `data/reviewed/opinions.jsonl`, 통과한 문서의 `data/processed/<doc_id>/pages.json`, 정책브리핑 정책뉴스 `data/reviewed/briefing.jsonl.gz`). `data/`는 .gitignore 대상이므로 새로 통과한 문서는 `git add -f`로 추가하고, 검수에서 빠진 문서는 `git rm --cached`로 뺀다.

한 단계의 모델 호출이 1분을 넘을 수 있다. VibeHub 프록시가 먼저 응답을 끊으면 화면에 오류가 보이지만 서버는 그 단계를 끝까지 진행해 저장하므로 재시작 버튼으로 이어간다.

## 사용 흐름

화면은 문서 넣기 → 핵심 요약·입장 선택 → 쟁점 찾기 → 쟁점 토론 → 주의 조항의 다섯 페이지다. 역할 수 N은 문서마다 2~3명이다. 모델 호출은 분석 1회, 쟁점 정리 1회, 토론(쟁점마다 사회자 호출과 발언이 사회자가 쟁점을 닫을 때까지 번갈아 반복), 최종 정리 1회다. 2026-11 VibeHub 실측 8회는 호출 29~49회(평균 약 40회), 모델 시간 150~205초였다. 토론 발언만 추론 강도 low로 호출한다(발언 1회 5.7초 → 3.7초). 서버 자료는 서버가 쟁점마다 직접 찾아 넣으므로 호출 수를 늘리지 않는다. 실제 API 호출은 비용이 발생한다.

입장을 선택하면 3페이지의 쟁점 정리(쟁점과 역할별 한 줄 입장)가 자동 진행된다. 페이지를 넘기는 버튼을 누르면 4페이지의 쟁점 토론, 5페이지의 주의 조항 정리가 이어진다. 오류가 나면 멈추고 재시작 버튼으로 저장된 단계부터 이어간다. 세션 소유자만 검토에 접근한다.

5페이지는 수정 문구가 아니라 내 입장의 주의 조항, 확인할 것, 담당 기관에 물어볼 질문, 불확실한 부분을 보여준다. 아래의 **에이전트가 참고한 서버 자료**는 토론과 최종 정리에서 근거로 쓴 문서만 문서별로 보여준다(누가 무엇을 확인했는지와 발췌). 근거로 쓴 문서가 없으면 표시하지 않는다. 추가 호출은 없다.

## 쟁점, 중요도, 페르소나

### 쟁점은 누가 무엇으로 정하나

| 단계 | 하는 일 | 받는 것 |
|---|---|---|
| 역할 추출 | 문서에서 역할 2~3명을 뽑고, 역할마다 인물(페르소나) 한 명을 지어낸다 | 문서 |
| 쟁점 정리 | 조항 후보를 적고 그 안에서 쟁점을 최대 3개 고른다. 역할별 한 줄 입장도 쓴다 | 문서, 역할 카드, 사용자가 고른 역할, 돈·자격·기한 낱말이 든 줄(`flagged_lines`) |
| 사회자 | 다음 발언자와 질문, 쟁점을 닫을 때를 정한다. 새로 부딪힌 조항은 메모만 하고, 사용자가 고른 메모만 토론한다 | 문서, 역할 카드, 토론 기록, 사용자가 고른 역할 번호 |
| 토론 발언 | 자기 역할의 카드로 말한다. 사용자가 고른 역할은 모른다 | 문서, 자기 역할 카드, 토론 기록, 그 쟁점의 서버 자료 |
| 최종 정리 | 내 입장에서 주의할 조항을 고르고 중요도를 다시 매긴다 | 문서, 역할 카드, 사용자가 고른 역할, 토론 기록, 인용된 서버 자료 |

쟁점의 근거는 언제나 입력 문서다. 인용은 서버가 원문과 맞춰 보고, 맞지 않으면 한 번 다시 쓰게 한다.

### 중요도(높음·중간·낮음) - 12/03 

모델이 조항마다 등급을 매기고 서버가 높음 → 중간 → 낮음 순서로 정렬한다. 점수 계산은 없다. 기준은 `prompts/issues.md`(쟁점)와 `prompts/final.md`(주의 조항)에 있다.

| 등급 | 기준 | 예 |
|---|---|---|
| 높음 | 챙겨도 막을 수 없고, 그 역할의 goal이나 red_line에 걸린 것(돈, 자격, 선정 기회, 예산, 책임)을 잃으며 되돌리기 어렵다 | 배점을 알 수 없는 점수순 선발 |
| 중간 | 잃는 것이 커도 미리 확인하거나 챙겨서 막을 수 있다 | 서류 누락, 기한, 연락처 변경 등록 |
| 낮음 | 불편이나 불확실함만 남는다 | |

- **막을 수 있는지를 먼저 본다.** 손실의 크기부터 보게 했을 때는 거의 모든 조항이 높음이 됐다.
- **사용자가 고른 역할에 가중치를 둔다.** 쟁점에서 그 역할이 잃는 조항은 기준 그대로, 다른 역할만 잃는 조항은 한 등급 낮게 매긴다. 주의 조항은 처음부터 그 역할이 잃는 것으로 매긴다.
- **같은 등급 안의 순서**는 그 역할이 잃는 것이 큰 순서로 모델이 쓴 순서다. 서버는 등급으로만 정렬한다.
- **쟁점의 순서가 토론 순서다.** 주의 조항의 등급은 토론 결과를 보고 다시 매기므로 쟁점의 등급과 다를 수 있다.
- **가중치는 등급과 순서에만 쓴다.** 입장 차이와 역할별 입장은 어느 역할에도 치우치지 않게 쓴다.

등급은 모델의 판단이고 서버는 세 값 중 하나인지만 검사한다. 쟁점은 손실이 큰 조항 3개를 고르는 것이라 모두 높음이 될 수 있다. 실제 모델 확인은 문서 하나에 조건마다 1회뿐이다(`docs/IMPLEMENTATION_STATUS.md`의 2026-12-03 기록).

### 페르소나 -12/03

페르소나는 그 역할이 부딪힐 상황을 구체적으로 떠올리게 하는 배경이다. 역할 추출 호출이 함께 쓰므로 호출이 늘지 않는다. 나이대, 성별, 직업, 학력, 혼인, 소개글, 남달리 무겁게 보는 가치 한 줄로 이루어지고, 쟁점이나 중요도의 근거로 쓰지 않는다. 이름은 짓지 않게 하고 '○○ 씨'가 있으면 다시 쓰게 하며, 나이나 직업 같은 구체 정보는 화면 문장에 쓰지 않게 지시한다. 2026-12-02 이전 실행은 NVIDIA Nemotron-Personas-Korea(CC BY 4.0) 표본에서 고른 인물을 쓴다. 그 표본의 `Persona` 테이블과 `load_personas` 명령은 남아 있지만 새 실행은 쓰지 않는다.

12/4 - 페르소나를 뽑는 갯수의 이유를 설명하라는 피드백을 반영하여 1 청년, 2 정책 집행 기관, 3 이로 인해 영향을 받는 제 3자(유동적)으로 변경하였다. 

## 비교 평가

5페이지의 **두 결과 비교하기**에서 **비교 결과 만들기**를 누르면 같은 문서와 입장으로 단일 프롬프트 답변을 만든다(호출 1회 추가). 단일 프롬프트에도 주의 조항과 같은 칸을 요구하므로 두 결과는 같은 형식으로 보인다. 두 결과를 A·B로 나란히 보고 평가를 저장하면 어느 쪽이 어떤 방식인지 공개된다. 평가 결과는 `.venv/bin/python manage.py dumpdata server.reviewrun --indent 2`로 내보낸다. 이 출력에는 문서 원문이 포함된다.

현재 입력은 PDF·TXT·붙여넣기를 지원한다. 실행 중 외부 호출은 동기식이며 DB 트랜잭션 안에서 진행한다(로컬은 SQLite, 배포는 PostgreSQL).

## 서버 자료

토론과 최종 정리는 서버가 쟁점마다 찾아 준 입력 문서 밖의 공개 자료를 근거로 쓴다. `data/reviewed/documents.jsonl`과 `data/processed/`를 준비한 뒤 `.venv/bin/python manage.py load_sources`로 적재한다. 보조금24의 청년 서비스는 `.env`에 `GOV24_KEY`를 넣고 `.venv/bin/python manage.py collect_gov24`로 받은 뒤 같은 명령으로 적재한다. 검수를 통과한 문서만 올라가고, 적재된 자료가 없으면 문서만 읽는다. 정책브리핑 정책뉴스는 `.venv/bin/python manage.py collect_briefing`(기본 2년, `NEWEST_POLICY_KEY` 사용)으로 받고, 본문 길이와 공공누리 유형으로 기술·권리 관문을 자동 판정한다. 검색은 낱말 검색과 벡터 검색을 섞는다. 낱말 검색은 검색어 가운데 전체 자료의 5% 이하에만 나오는 낱말로 찾고(pg_trgm 인덱스로 낱말마다 자료 번호를 받아 점수를 매긴다), 벡터 검색은 자료를 약 180자 조항으로 나눠 ko-sroberta-multitask(int8 ONNX, `server/embedding_model/`)로 임베딩한 벡터를 PostgreSQL pgvector(`halfvec(768)`)에 두고 쟁점 문장·인용 구절·검색어를 같은 모델로 임베딩해 가까운 조항을 찾는다(검색어가 제목에 있으면 낱말마다 0.1을 더한다. 유사도 0.55 아래는 내지 않는다). 낱말 검색 상위 4건을 먼저 두고 벡터 검색으로 5건을 채운다. 모델이 쓴 검색어 구절은 띄어쓰기로 나눠 낱말마다 찾는다. 같은 사업의 다른 회차 자료는 표시를 붙여 모델이 지금 규정처럼 쓰지 않게 한다. 청년과 관련 없는 정책브리핑 뉴스는 두 검색 모두 쓰지 않는다. SQLite이거나 모델을 아직 올리지 못했으면 낱말 검색만 쓴다. 에이전트가 인용하지 않은 자료는 화면에 보이지 않는다.

문서 벡터는 노트북에서 만든다: `collect_*` → 검수 → `.venv/bin/python manage.py embed_sources`(바뀐 조항만 새로 계산해 `data/reviewed/chunks/`에 씀) → `git add -f data/reviewed/chunks` → push. 컨테이너가 시작하면 `load_sources`가 조항과 벡터를 적재하고, 백그라운드 스레드가 모델을 미리 올린 뒤 24시간마다 최근 3일 치 정책브리핑을 받아 넣고 벡터가 없는 조항을 채운다(로그 `server.background`). 서버가 직접 받은 뉴스는 파일에 없어도 재시작 때 지워지지 않는다. `collect_briefing`은 기본으로 파일의 가장 늦은 뉴스 이틀 전부터만 받아 합치고, `--full`이면 `--days` 전체를 받아 덮어쓴다. 검색 품질은 `manage.py eval_retrieval`(정답 파일 `data/reviewed/retrieval_gold.jsonl`)로 낱말 검색, 벡터 검색, 섞은 검색을 비교한다.

## 평가

`.venv/bin/python manage.py evaluate <doc_id>`는 문서 하나를 서비스와 같은 파이프라인으로 실행해 `data/reviewed/runs/`에 저장한다. 문서 발행일 이전의 정책 자료만 보며, `--no-sources`를 붙이면 서버 자료 없이 실행한다. `.venv/bin/python manage.py score`는 저장된 결과가 정답 초안의 쟁점을 언급하는지 키워드로 세며 사람 채점을 대신하지 않는다.

제품 계약은 docs/PRODUCT_PLAN.md, 작업 규칙은 AGENTS.md, 화면 규칙은 docs/DESIGN.md, 검증 기록은 docs/IMPLEMENTATION_STATUS.md, 데이터 수집과 평가는 docs/DATA_PLAN.md를 따른다. `.venv/bin/python manage.py test server`로 회귀 검증을 실행한다.

### DATA SOURCE
본 프로젝트는 다음 공공기관에서 제공하는 정책 정보를 활용한다.
 - 대한민국 정책브리핑 (https://www.korea.kr) - 정부 정책 발표, 보도자료 및 정책 관련 공식 문서 (최신 정책 문서 활용에 사용)
