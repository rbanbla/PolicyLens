# 첫 미니앱 구현 프롬프트 (언어 무관)

아래 내용을 원하는 업무 시나리오에 맞게 바꿔 AI 코딩 도구에 그대로 전달하세요.
base 템플릿은 비어 있으므로 첫 메시지에서 언어·프레임워크를 명확히 지정하는 것이 중요합니다.

```text
이 저장소는 VibeHub의 base 템플릿입니다. 다음 조건으로 첫 미니앱을 구현해주세요.

## 공용 스킬 동기화
- 이 샘플코드에는 기본 스킬 스냅샷이 `.claude/skills/<slug>/SKILL.md`와
  `.codex/skills/<slug>/SKILL.md`에 포함되어 있습니다.
- 작업 시작 전에 OS에 맞는 스크립트로 Hub 공용 스킬을 최신화하세요.
- macOS/Linux: `sh scripts/sync-skills.sh`
- Windows: `scripts\sync-skills.cmd`
- 스크립트는 `MINIAPP_HUB_URL` 환경변수 또는 `.env.base`에서 Hub URL을 읽어
  `/api/shared-skills` 피드를 사용해
  `.claude/skills/<slug>/SKILL.md`와 `.codex/skills/<slug>/SKILL.md`를 추가/갱신합니다.
- Hub URL이 없거나 네트워크가 없으면 건너뛸 수 있으며, 로컬 스킬은 삭제하지 않습니다.

## 언어와 런타임
- 구현 언어: [언어]  (예: Python, Node, Go, Java, Rust, Frontend SPA)
- 프레임워크: [프레임워크]  (예: FastAPI, Hono, chi, Spring Boot, Axum, Vite)
- 베이스 도커 이미지: [이미지]  (예: python:3.12-slim, node:20-alpine, golang:1.22-alpine)

## 업무 정의
- 업무 이름: [업무 이름]
- 사용자: [사용자 역할]
- 해결할 문제: [한 문장]
- 입력값: [필드 목록]
- 결과 형식: [예: 저장된 값 요약 + 다음 행동 안내]
- 저장 / 내보내기 필요 여부: [필요 / 불필요 — 필요하면 어떤 형식과 보존 기간]
- 포털 알림 / 닫기 동작 필요 여부: [필요 / 불필요]

## 반드시 유지할 계약 (수정 금지)
- 포트는 `PORT` 환경변수, 기본값 3000.
- `/healthz`는 200을 반환해야 함 (`{"ok": true}` 또는 plain `ok`).
- `linux/amd64`에서 빌드 가능해야 함.
- `entrypoint.sh`가 컨테이너 CMD이자 로컬 실행 진입점. 런타임을 추가하면 entrypoint.sh가 감지하는
  파일 이름(app.py / main.py / package.json / go.mod / Cargo.toml / *.jar / dist/index.html / bin/server)
  중 하나와 일치하도록 둡니다. `MINIAPP_RUN_CMD`는 표준 마커로 표현하기 어려운 커스텀 서버에만
  사용하고, 일반 앱의 기본 해결책으로 쓰지 마세요.
- `.gitlab-ci.yml`은 이미지 빌드 후 포털 Webhook으로 배포 결과를 통지 — 흐름을 깨지 마세요.
- 실제 Secret은 코드 / `.env.example`에 절대 넣지 않음. 이름만 추가 — 사용자가 추가해야 하는
  환경변수는 `.env.example`에 한 줄씩 적습니다 (`KEY=설명용 placeholder`). 포털은 이 파일을 읽어
  필수 환경변수 UI에 반영합니다.
- 로컬 개발 환경설정은 `.env.base`를 `.env`로 복사해서 써도 되지만, 배포 앱에서 필요한 일반/비밀
  환경변수는 코드나 `.env`에 넣지 말고 Hub 앱 상세의 `앱 설정 > 환경변수`에 값을 등록하도록
  안내합니다.
- 사용자 세션이 필요한 앱이면 첫 진입에서 업무 화면을 렌더링하기 전에 미니앱 자체 세션을 확인합니다.
  자체 세션이 없으면 민감한 데이터나 업무 기능을 노출하지 말고 `/auth/login` 진입을 바로 제공합니다.
  포털 iframe 안에서 OIDC 화면을 직접 진행하지 말고 top-level 탭/창에서 로그인하게 하며,
  `/auth/callback`에서 세션을 만든 뒤 돌아오게 합니다. `next` 같은 내부 복귀 경로는 허용하지만
  URL 인자에 token, secret, authorization code, 사용자 정보를 넣지 않습니다.
- 사용자에게 보이는 문구는 한국어 기본.
- 내부 배포·저장소·Webhook 용어는 사용자 화면에 노출 금지.
- HTTPS / 혼합 콘텐츠 방지: 운영 앱은 HTTPS로 제공되는 주소 안에서 열릴 수 있으므로 브라우저에서 실행되는 요청
  (`fetch`, `<img>`, `<script>`, `<link>`, iframe, CSS URL)은 운영 배포에서 `http://`를 사용하지 마세요.
  앱 내부 API와 정적 파일은 배포 호스트를 포함한 HTTPS 절대 URL 대신 `/api/...`, `/static/...` 같은 same-origin
  상대 경로를 기본으로 쓰세요. Hub나 외부 서비스는 HTTPS URL만 브라우저에 노출하고, HTTP만 지원하는
  내부 서비스나 `http://service:port` 컨테이너 주소는 HTML/JS/CSS에 렌더링하지 마세요. 그런 서비스는
  미니앱 백엔드가 서버 간 통신으로 호출한 뒤 상대 경로 API로 프록시하세요. `http://localhost`와
  `http://127.0.0.1`은 로컬 개발 확인에서만 허용합니다.
- 앱 재생성 후에도 유지되어야 하는 사용자 업로드, 생성 결과, SQLite/파일 DB, 사용자 설정, 로그는
  `앱 설정 > 저장공간` 설정이 필요함. 앱 데이터는 `/app/data`, 업로드는 `/app/uploads`, 로그는
  `/app/logs`, 설정 파일은 `/app/config`, 임시 캐시는 `/tmp`를 사용. 영구 저장은 `/app/*` 경로를
  쓰고, `/tmp`에는 다시 배포한 뒤에도 남아야 하는 데이터를 넣지 않음. 저장공간은
  자동 백업이 아니며 앱 삭제 시 함께 삭제됨. 보존 기간과 복원은 Hub 운영자가 관리함.

## 기본 샘플 서버와 런타임 교체
- base 템플릿에는 생성 직후 바로 실행되는 `app.py` 샘플 서버가 있습니다. 첫 기능 구현은 이 파일을
  수정해도 되고, 원하는 런타임으로 교체해도 됩니다.
- Python/FastAPI를 선택하면 `app.py` 또는 `main.py`를 유지하고 `/healthz`를 구현해주세요.
- Node를 선택하면 `package.json`을 만들고 `start` 스크립트가 `PORT`로 서버를 실행하게 해주세요.
- Go를 선택하면 `go.mod`, Rust를 선택하면 `Cargo.toml`, Java를 선택하면 루트의 `*.jar` 산출물을
  준비해주세요.
- 정적 SPA를 선택하면 빌드 결과 `dist/index.html`을 만들거나 실행 가능한 Node 서버 계약을 둬주세요.
- 사전 빌드 서버라면 실행 권한이 있는 `bin/server`를 둬주세요.
- 선택한 런타임에 맞춰 `Dockerfile`의 `FROM`과 의존성 설치 단계도 같이 갱신해주세요.
- 기본 `app.py`를 삭제하거나 다른 파일로 옮긴다면 위 마커 중 하나가 남아 있어야 합니다.
- `MINIAPP_RUN_CMD`는 위 마커로 표현하기 어려운 커스텀 서버에만 쓰고, 일반 앱의 기본 해결책으로
  안내하지 마세요.

## 화면 동작
- 첫 화면에서 바로 입력하고 결과를 볼 수 있게 해주세요.
- 필수값 누락, 처리 실패, 성공 결과를 같은 화면에 표시.
- 모바일 폭에서도 필드와 버튼이 겹치지 않게.

## 완료 후
- 해당 언어의 문법/타입 확인 명령을 통과시켜주세요.
- 로컬에서 `./entrypoint.sh`(Windows는 `entrypoint.cmd`)로 직접 실행해 `curl http://localhost:3000/healthz`가
  200을 반환하는지 확인.
- 컨테이너 빌드 후 `docker run --rm -p 3000:3000 <image>`도 동일하게 200을 반환하는지 확인.
- 저장공간이 필요한 기능이면 `앱 설정 > 저장공간`에서 추가할 프리셋과 앱 내부 경로를 알려주세요.
- 새 환경변수가 필요한 기능이면 로컬 개발용 `.env` 값과 별도로, 배포 앱에서는 `앱 설정 > 환경변수`에
  등록해야 할 키 이름을 알려주세요.
- 변경한 내용과 확인한 명령을 짧게 알려주세요.
```

## 예시 요청 — Python / FastAPI

```text
- 구현 언어: Python
- 프레임워크: FastAPI + Uvicorn
- 베이스 도커 이미지: python:3.12-slim

- 업무 이름: 현장 안전 점검 기록
- 사용자: 현장 관리자
- 해결할 문제: 점검 항목과 위험 등급을 한 화면에서 빠르게 기록
- 입력값: 현장명, 점검자, 위험 등급, 점검 메모
- 결과 형식: 저장된 점검 요약 + 다음 조치 문구
- 저장 / 내보내기: SQLite에 append-only로 저장, CSV 내보내기 버튼 추가
- 포털 알림: 저장 성공 시 포털 셸에 "점검 기록을 저장했습니다." 알림 띄우기
```

## 예시 요청 — Go / chi

```text
- 구현 언어: Go
- 프레임워크: chi + html/template
- 베이스 도커 이미지: golang:1.22-alpine → distroless 멀티스테이지

- 업무 이름: 빌드 배포 토큰 발급
- 사용자: DevOps 엔지니어
- 해결할 문제: 짧은 수명의 배포 토큰을 발급/조회
- 입력값: 토큰 이름, 만료 시간(분), 사용 범위
- 결과 형식: 발급된 토큰 1회 표시 + 클립보드 복사 버튼 + 만료 카운트다운
- 저장 / 내보내기: 메모리 + 컨테이너 볼륨에 JSON Lines로 보관
- 포털 알림: 불필요
```

## 예시 요청 — Frontend SPA / Vite

이미 `templates/react-vite-miniapp`이 있다면 그것을 먼저 검토하세요. base 위에서 SPA를 만들 때
권장 출발점:

```text
- 구현 언어: TypeScript
- 프레임워크: Vite + React 19
- 베이스 도커 이미지: node:20-alpine (빌드) → nginx:alpine (실행)
- 서빙: nginx로 빌드 결과 정적 서빙, `/healthz`는 nginx location으로 처리

- 업무 이름: ...
```
