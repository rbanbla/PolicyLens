# MiniApp Base Template

언어에 구애받지 않는 VibeHub 기본 템플릿입니다. 어떤 런타임(Python / Node / Go / Java / Rust 등)
으로 미니앱을 만들어도 포털 통합 계약을 유지할 수 있도록
**즉시 실행되는 Python 샘플 서버 + 계약 문서 + GitLab CI 파이프라인**이 들어 있습니다.
생성 직후 바로 실행해 배포 헬스체크를 통과할 수 있고, 이후 AI 코딩 도구에게 원하는 언어로 교체하도록
요청할 수 있습니다.

## 구성

- `AGENTS.md`: 표준 OIDC Authorization Code Flow를 포함한 AI 코딩 도구 작업 계약.
- `app.py`: Python 표준 라이브러리만 쓰는 기본 샘플 서버. `/`와 `/healthz`를 제공합니다.
- `.gitlab-ci.yml`: GitLab 프로젝트 Registry에 컨테이너 이미지를 push하고, 포털 Webhook으로 배포를
  요청하는 파이프라인. Hub가 관리하는 `vibehub` Kubernetes 러너와 Podman을
  사용하며 언어와 무관하게
  그대로 사용할 수 있습니다.
- `prompts/first-app.md`: 첫 미니앱 기능을 AI에게 요청할 때 채워서 쓰는 프롬프트 템플릿.
- `entrypoint.sh` / `entrypoint.cmd`: 로컬 테스트와 컨테이너 CMD 양쪽에서 쓰는 진입점. 현재
  디렉터리의 파일을 보고 런타임을 감지해 실행합니다. 직접 명령을 지정하려면 `MINIAPP_RUN_CMD`
  환경변수를 쓰세요.
- `.env.example`: 미니앱이 사용하는 환경변수 이름 목록. 포털은 이 파일을 읽어 "사용자가 채워야 하는
  변수"(PORT와 `MINIAPP_*` 자동 주입 변수 제외)를 자동으로 인식하므로, 새 변수는 이 파일에 한 줄씩
  추가하면 됩니다. 실제 값은 절대 커밋하지 마세요.
- `.env.base`: VibeHub가 생성한 로컬 개발용 기본값입니다. 로컬에서는 `.env`로 복사해 써도 되지만,
  배포 앱에서 필요한 일반/비밀 환경변수 값은 Hub 앱 상세의 `앱 설정 > 환경변수`에 등록하세요.

## 빠르게 시작하기

1. 이 템플릿을 GitLab 새 저장소로 복사합니다 (포털에서 앱을 만들면 자동으로 처리됩니다).
2. `prompts/first-app.md`를 열어 업무 이름·입력값·결과 형식을 채운 뒤, AI 코딩 도구에 전달합니다.
3. 생성 직후에는 기본 `app.py`가 실행됩니다. AI가 런타임을 교체하면(예: Python `app.py`, Node
   `package.json`, Go `go.mod` ...) `entrypoint.sh`가 감지해 실행합니다. 필요하면 `Dockerfile`의
   `FROM`과 의존성 단계를 해당 언어에 맞게 갱신합니다.
4. 로컬에서 바로 확인합니다.
   - macOS/Linux: `./entrypoint.sh` (또는 `PORT=4000 ./entrypoint.sh`)
   - Windows: `entrypoint.cmd`
   - 커스텀 명령: `MINIAPP_RUN_CMD='./my-server --port $PORT' ./entrypoint.sh`
5. `curl http://localhost:3000/healthz`가 200을 반환하는지 확인합니다.
6. 배포 앱에서 필요한 새 일반/비밀 환경변수가 있으면 Hub 앱 상세의 `앱 설정 > 환경변수`에 값을
   등록합니다. 로컬 개발용 `.env` 파일을 배포 설정으로 쓰지 마세요.
7. 변경 사항을 push하면 `.gitlab-ci.yml`이 이미지를 빌드해 포털 배포 Webhook을 호출합니다.

## 공용 스킬 동기화

초기 샘플코드에는 기본 스킬 스냅샷이 `.claude/skills/<slug>/SKILL.md`와
`.codex/skills/<slug>/SKILL.md`에 포함되어 있습니다. 작업을 시작하기 전에 OS에 맞는
동기화 스크립트를 실행해 Hub의 최신 공용 스킬로 최신화하세요. 스크립트는
`MINIAPP_HUB_URL` 환경변수 또는 `.env.base`에서 Hub URL을 읽어 `/api/shared-skills`
피드를 호출하고 추가/갱신만 수행합니다. 로컬 스킬은 삭제하지 않으며, Hub URL이 없거나
네트워크가 없으면 건너뜁니다.

```bash
# macOS / Linux
sh scripts/sync-skills.sh

# Windows (cmd.exe)
scripts\sync-skills.cmd
```

## 기본 샘플 서버와 런타임 교체

base 템플릿은 생성 직후 바로 실행되는 `app.py`를 포함합니다. `./entrypoint.sh`를 실행하면 Python
표준 라이브러리 서버가 떠서 `/`와 `/healthz`에 응답합니다. 첫 기능 구현은 이 `app.py`를 수정해도 되고,
다른 런타임으로 교체해도 됩니다. 교체할 때는 `entrypoint.sh`가 감지할 수 있는 마커 파일을 하나 이상
유지하세요.

- Python / FastAPI: `app.py` 또는 `main.py`와 `/healthz`
- Node: `package.json`의 `start` 스크립트
- Go: `go.mod`
- Rust: `Cargo.toml`
- Java: 루트의 `*.jar`
- 정적 SPA: 빌드 결과 `dist/index.html` 또는 실행 가능한 Node 서버 계약
- 사전 빌드 서버: 실행 권한이 있는 `bin/server`

선택한 런타임에 맞춰 `Dockerfile`의 `FROM`과 의존성 설치 단계도 같이 갱신하세요. 기본 `app.py`를
삭제하거나 다른 파일로 옮긴다면 위 마커 중 하나가 남아 있어야 합니다.
`MINIAPP_RUN_CMD`는 표준 마커로 표현하기 어려운 커스텀 서버에만 쓰고, 일반 앱의 기본 해결책으로
안내하지 않습니다.

## 저장공간이 필요한 경우

앱 재생성이나 재배포 후에도 유지해야 하는 업로드, 생성 결과, SQLite/파일 DB, 사용자 설정, 보존 로그가
있다면 앱 상세의 `앱 설정 > 저장공간`에서 저장공간을 추가해야 합니다. 기본 경로는 `AGENTS.md`의
`저장공간 / 오래 보관할 데이터` 섹션을 따르세요.

영구 저장 경로 기준은 `AGENTS.md`를 따르세요. 임시 저장인 `/tmp`에는 앱을 다시 만들거나 다시
배포한 뒤에도 남아야 하는 데이터를 넣지 않습니다.
저장공간은 자동 백업이 아니며 앱 삭제 시 함께 삭제됩니다. 보존 기간과 복원은 Hub 운영자가 관리합니다.

## HTTPS / 혼합 콘텐츠 방지

운영 미니앱은 HTTPS로 제공되는 주소 안에서 열릴 수 있으므로 혼합 콘텐츠를 만들지 않습니다.
브라우저에서 실행되는 요청(`fetch`, `<img>`, `<script>`, `<link>`, iframe, CSS URL)은 운영 배포에서
`http://`를 사용하지 않습니다.

- 앱 내부 API와 정적 파일은 배포 호스트를 포함한 HTTPS 절대 URL 대신 `/api/...`, `/static/...` 같은 same-origin
  상대 경로를 기본으로 사용합니다.
- Hub나 외부 서비스 호출이 필요하면 브라우저에는 HTTPS URL만 노출합니다. HTTP만 지원하는 내부 서비스나
  `http://service:port` 컨테이너 주소는 HTML/JS/CSS에 렌더링하지 말고, 미니앱 백엔드가 서버 간 통신으로
  호출한 뒤 상대 경로 API로 프록시합니다.
- `http://localhost`와 `http://127.0.0.1`은 로컬 개발 확인에서만 허용합니다.

## 반드시 지킬 계약

| 항목 | 값 |
|---|---|
| 포트 | `PORT` 환경변수 (기본 `3000`) |
| Health check | `GET /healthz` → `200 OK` with `{"ok": true}` (JSON이 어렵다면 plain `ok` 문자열도 허용) |
| 빌드 플랫폼 | `linux/amd64` |
| 진입점 | `entrypoint.sh`(컨테이너 CMD 및 로컬 실행). 감지 마커 파일과 일치하지 않으면 `MINIAPP_RUN_CMD`로 직접 지정 |
| Secret | `.env.example`에 변수 **이름만** 적고 실제 값은 절대 커밋하지 않음 |
| UI 언어 | 사용자 화면 문구는 한국어 기본 |
| 운영 용어 | 저장소·이미지 태그·Webhook 같은 내부 용어는 사용자 화면에 노출하지 않음 |

## 관리형 도메인 자동 로그인

서버형 미니앱에는 `MINIAPP_AUTH_JWT_COOKIE_NAME`, `MINIAPP_AUTH_JWT_ISSUER`,
`MINIAPP_AUTH_JWT_AUDIENCE`, `MINIAPP_AUTH_JWT_PUBLIC_JWK`가 주입됩니다. 관리형 도메인에서는
공유 HttpOnly JWT를 RS256으로 검증해 사용자를 식별합니다. 공개 JWK는 검증 전용이며 JWT를 만들거나
서명할 수 없습니다. JWT는 권한 증명이 아니므로 앱 접근 권한과 IP 제한은 Hub ForwardAuth에 맡깁니다.

## 표준 OIDC 로그인 연동

Hub2가 앱을 생성하면 다음 변수가 배포 환경에 주입됩니다 — 어떤 언어로 구현하든 동일한 이름을 씁니다.

- `MINIAPP_APP_ID`
- `MINIAPP_HUB_URL`
- `MINIAPP_OIDC_ISSUER`
- `MINIAPP_OIDC_CLIENT_ID`
- `MINIAPP_OIDC_CLIENT_SECRET`
- `MINIAPP_OIDC_REDIRECT_URI`

로그인은 표준 OIDC Authorization Code Flow로 구현합니다. 미니앱 백엔드는
`MINIAPP_OIDC_ISSUER`의 discovery 문서, `MINIAPP_OIDC_CLIENT_ID`,
`MINIAPP_OIDC_CLIENT_SECRET`, `MINIAPP_OIDC_REDIRECT_URI`를 사용해 code를 token으로 교환하고,
ID token 또는 userinfo 응답을 검증한 뒤 자체 세션을 만듭니다. 브라우저 전용 코드에는 client secret을
넣지 마세요. Hub 세션과 미니앱 세션은 공유하지 않으며, 미니앱 logout은 자기 session cookie만
지우도록 구현합니다.
사용자 세션이 필요한 앱은 첫 진입에서 업무 화면을 렌더링하기 전에 미니앱 자체 세션을 확인합니다.
자체 세션이 없으면 민감한 데이터나 업무 기능을 노출하지 말고 `/auth/login` 진입을 바로 제공합니다.
포털 iframe 안에서 OIDC 화면을 직접 진행하지 말고 `target="_blank"` 또는 동등한 top-level 탭/창으로
열어 `/auth/callback`에서 세션을 만든 뒤 돌아오게 합니다. `next` 같은 내부 복귀 경로는 허용하지만
URL 인자에 token, secret, authorization code, 사용자 정보를 넣지 않습니다.

로컬 OIDC callback 테스트는 앱 상세 화면의 `로컬 개발용 표준 OIDC 설정`에서 포트를 등록해 생성한
`.env` 블록을 사용합니다. 미니앱 개발자는 Hub 저장소 명령을 실행하지 않습니다. Hub 접근 권한이
없다면 Hub 운영자에게 로컬 테스트용 `.env` 블록 발급을 요청하세요.

운영 로그인에서 `/auth/login`은 302로 이동했지만 `/auth/callback?...`이 `callback 401`로 끝나면
업무 권한보다 OIDC 계약을 먼저 확인합니다. `/auth/login`과 `/auth/callback`은 로그인 보호 미들웨어
뒤에 두지 말고, callback 유효성은 OIDC `state`와 `nonce`로 검증하세요. authorize 요청과 token 교환은
같은 `redirect_uri`를 써야 하며, 그 값은 `MINIAPP_OIDC_REDIRECT_URI` 그대로여야 합니다.
`MINIAPP_OIDC_CLIENT_SECRET`은 서버 런타임에서 비어 있지 않게 읽고, 배포 코드에서 샘플 secret이나
새 client를 만들지 마세요. 실패 로그에는 issuer, redirect URI, 누락 env, state cookie 여부, upstream
HTTP 상태만 남기고 authorization code, token, secret, session cookie 같은 민감한 값은 기록하지 않습니다.

## 운영 접속 장애 대응

운영에서 앱이 열리지 않으면 미니앱 개발자에게 Hub 저장소 명령이나 서버 접속을 요구하지 말고, Hub
운영자가 앱 상세의 `앱 설정 > 운영`에서 컨테이너 상태, 헬스체크, 로그를 먼저 확인합니다.

- 컨테이너가 실행 중인지, 현재 image tag/digest가 기대한 배포인지, `/healthz`가 200을 반환하는지
  확인합니다. 포트와 헬스체크 경로가 실제 앱의 `PORT`와 route 구현과 다르면 `이미지/런타임` 설정을
  맞춘 뒤 재배포합니다.
- 로그에서 시작 오류, 포트 바인딩 실패, 필수 환경변수 누락, 외부 API/DB 접속 실패, 저장공간 경로
  오류를 찾습니다. `/auth/callback`의 `callback 401` 또는 `invalid_client`는 업무 권한 문제가 아니라
  OIDC redirect URI, client id/secret, state/nonce 유지 문제로 봅니다.
- 환경변수, 리소스 연결, OIDC secret, redirect URI를 바꾼 직후라면 Hub 운영자/관리자가 런타임
  환경변수 동기화와 앱 재시작 또는 재배포를 처리합니다. 미니앱 코드는 배포 중 새 client를 만들거나
  샘플 secret으로 대체하지 않습니다.
- 일시적인 프로세스 hang은 한 번 재시작해 볼 수 있지만 같은 로그가 반복되면 최근 배포 이력에서 직전
  정상 image tag로 되돌리거나 수정 이미지를 다시 배포합니다.
- 앱 로그에는 app id, image tag/digest, issuer, redirect URI, 누락된 환경변수 이름, state cookie
  존재 여부, upstream HTTP 상태만 남깁니다. authorization code, token, raw client secret, session
  cookie, DB 비밀번호는 기록하지 않습니다.

## 완료 검증

기능을 구현한 뒤 최소한 다음을 확인합니다.

- 로컬 실행 (컨테이너 없이): `./entrypoint.sh` 후 `curl http://localhost:3000/healthz`가 200
- 컨테이너 빌드: `docker buildx build --platform linux/amd64 -t my-miniapp .`
- 컨테이너 실행: `docker run --rm -p 3000:3000 my-miniapp`
- Health: `curl http://localhost:3000/healthz` → `200 OK`
- 첫 화면이 한국어로 입력·결과·상태를 함께 보여주는지 시각 확인

## 언어별 권장 출발점

이 base 템플릿은 안전한 Python 샘플 서버로 시작하지만, 흔한 조합은 다음과 같습니다 — 필요하면 형제 템플릿
(`templates/python-fastapi-miniapp`, `templates/react-vite-miniapp`)을 참고로 가져다 쓰세요.

- **Python**: FastAPI + Uvicorn, `python:3.12-slim`
- **Node**: Express 또는 Hono, `node:20-alpine`
- **Go**: `net/http` 또는 chi, `golang:1.22-alpine` → distroless
- **Java**: Spring Boot, `eclipse-temurin:21-jre`
- **Rust**: Axum 또는 Actix, `rust:1.79-slim` → distroless
- **Frontend SPA**: Vite + nginx, `node:20-alpine` 빌드 + `nginx:alpine` 실행

어떤 조합이든 위의 계약(`PORT`, `/healthz`, `linux/amd64`, Hub 로그인 변수)을 지키면 포털과 그대로 통합됩니다.

## Hub edge access

배포된 앱 URL의 공개조건은 VibeHub의 Traefik ForwardAuth가 적용합니다.
`/_vibehub/access/callback`은 VibeHub가 앱별 접근 쿠키를 설정하기 위해 예약한 경로이므로 앱이
endpoint를 구현하거나 가로채면 안 됩니다. VibeHub는 로그인된 VibeHub 화면에서 앱 호스트로 의도적인 cross-origin POST를
보내므로 요청의 Origin은 앱 Origin이 아니라 VibeHub Origin일 수 있습니다.
전역 로그인·CSRF·Origin/Referer·unsafe-method 미들웨어는 다른 검사를 적용하기 전에 이 경로를
그대로 통과시켜야 합니다. FastAPI/Starlette에서는 경로 확인 직후 `return await call_next(request)`,
Express 계열에서는 `next()`와 동등한 처리를 사용하고 403·redirect·login response를 만들지 않습니다.
이 경로가 미니앱 로그에 나타나면 앱에서 VibeHub Origin을 허용하거나
토큰 처리 로직을 만들지 말고, VibeHub 운영자가 전용 Traefik edge routing이 VibeHub backend로
연결됐는지 점검하고 복구해야 합니다. 관리형 도메인의 서버형 앱은 공유 JWT로 사용자를 식별할 수
있지만 권한은 계속 ForwardAuth가 판단합니다. 공유 JWT가 없는 커스텀 도메인과 localhost에서는
표준 VibeHub OIDC 로그인을 사용하세요.
