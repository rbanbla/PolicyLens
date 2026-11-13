# MiniApp Base Template — Agent Guide

이 저장소는 VibeHub에서 실행되는 업무용 미니앱입니다. 사용자가 자연어로 기능을 요청하면
작고 검증 가능한 변경으로 구현하세요. 이 base 템플릿은 생성 직후 바로 실행되는 Python 샘플 서버를
포함하지만 **언어에 구애받지 않는** 스켈레톤이므로, 구현 언어와 프레임워크는 사용자의 요청을 보고
결정합니다.

## 반드시 유지할 계약

이 계약은 어떤 언어로 작성하든 동일하게 적용됩니다.

- **포트**: `PORT` 환경변수를 따르고 기본값은 `3000`입니다.
- **Health check**: `GET /healthz`는 항상 빠르게 `200 OK`를 반환해야 합니다.
  - JSON이 가능한 런타임: `{"ok": true}`
  - 가능하지 않은 런타임: plain text `ok`
- **빌드 플랫폼**: `Dockerfile`은 `linux/amd64`에서 동작해야 합니다.
- **진입점**: 컨테이너 CMD와 로컬 실행 모두 `entrypoint.sh`(POSIX) 또는 `entrypoint.cmd`(Windows)
  를 사용합니다. 스크립트는 디렉터리 안의 마커 파일(`app.py`, `main.py`, `package.json`, `go.mod`,
  `Cargo.toml`, `*.jar`, `dist/index.html`, `bin/server`)을 보고 런타임을 감지합니다. 다른 명령이
  필요하면 `MINIAPP_RUN_CMD` 환경변수에 그대로 지정하세요. `MINIAPP_RUN_CMD`는 표준 마커로
  표현하기 어려운 커스텀 서버용이며, 일반 앱의 기본 해결책으로 쓰지 마세요.
- **CI**: `.gitlab-ci.yml`은 GitLab 기본 Registry 변수(`CI_REGISTRY*`)로 이미지를 빌드/push하고
  포털이 생성한 앱별 Webhook URL로 배포 결과를 알리는 흐름을 유지해야 합니다.
  `MINIAPP_WEBHOOK_TOKEN`, `CI_DEPLOY_USER`, `CI_DEPLOY_PASSWORD`는 관리형 프로젝트 생성 또는
  기존 저장소 연결 때 VibeHub가 자동 생성·복구합니다. CI의 누락 검사는 사용자가 미리 값을 넣으라는
  뜻이 아니라 GitLab 프로비저닝 오류를 조기에 발견하기 위한 guard입니다.
  VibeHub가 관리하는 `vibehub` Kubernetes 러너의 Podman과 GitLab Registry 인증 계약을
  변경하지 마세요.
  CI가 누락되거나 오래된 경우 앱 상세의 CI/CD 수동 연동 안내에 표시되는 canonical
  `.gitlab-ci.yml`과 저장소 루트 파일을 비교해 VibeHub 작업을 복원합니다. 기존 CI가 있으면 전체
  파일을 덮어쓰기 전에 VibeHub 작업만 병합합니다. `MINIAPP_WEBHOOK_TOKEN`, `CI_DEPLOY_USER`,
  `CI_DEPLOY_PASSWORD`는 VibeHub 관리 변수이므로 사용자에게 값을 요구하거나 로그에 출력하지 마세요.
  `gitlabSetupStatus`가 `PENDING`이면 GitLab 프로비저닝 완료 후 다시 조회하고, `FAILED`이면
  미니앱 코드 문제가 아니라 VibeHub 운영자/관리자가 저장소 권한과 배포 인증을 복구할 조치로 보고합니다.
  실패한 Job은 GitLab Job 로그와 앱 상세의 배포·운영 정보를 사용해 원인을 확인합니다.
- **Secret 처리**: 실제 API 키나 비밀번호를 저장소에 커밋하지 마세요. 사용자가 채워야 하는 환경변수는
  `.env.example`에 한 줄씩 이름만 추가합니다. 포털은 이 파일을 읽어 "필수 환경변수" UI에 자동
  반영하며, `PORT`와 `MINIAPP_*` 접두사 변수는 자동 주입되므로 별도 표시되지 않습니다.
  DB/Redis 연결 변수도 VibeHub에서 연결을 구성하면 자동 주입됩니다. LLM·Naver·Opinet 등 앱 고유의
  일반/비밀 환경변수는 코드나 `.env`에 넣지 말고 VibeHub 앱 상세의 `앱 설정 > 환경변수`에서
  관리합니다. Secret은
  사용자가 명시적으로 제공한 값만 설정하고 응답, 완료 보고, 로그에 다시 출력하지 않습니다.
- **사용자 문구**: 사용자에게 보이는 기본 문구는 한국어로 작성합니다.
- **운영 용어 비노출**: 저장소 이름, 이미지 태그, GitLab, Webhook 등 내부 운영 용어는 사용자
  화면에 노출하지 않습니다.
- **표준 OIDC 로그인 변수 이름**: `MINIAPP_APP_ID`, `MINIAPP_HUB_URL`, `MINIAPP_OIDC_ISSUER`,
  `MINIAPP_OIDC_CLIENT_ID`, `MINIAPP_OIDC_CLIENT_SECRET`, `MINIAPP_OIDC_REDIRECT_URI` 이름은
  절대 변경하지 않습니다 — 포털이 이 이름으로 주입합니다.
- **공유 JWT 검증 변수 이름**: `MINIAPP_AUTH_JWT_COOKIE_NAME`, `MINIAPP_AUTH_JWT_ISSUER`,
  `MINIAPP_AUTH_JWT_AUDIENCE`, `MINIAPP_AUTH_JWT_PUBLIC_JWK` 이름도 변경하지 않습니다.

## 여러 앱과 저장소를 함께 배포할 때

API·worker·beat처럼 여러 VibeHub 앱 또는 저장소에 push하기 전에는 앱 ID, 저장소, `APP_ROLE`
매핑과 순차/동시 배포 선택을 사용자에게 한 번 확인합니다. 같은 소스를 한 저장소에서 공유할 수 있지만
각 앱의 Webhook과 역할을 CI가 명시적으로 처리해야 합니다. 이 구성이 없다면 앱별 저장소를 기본으로
사용하며, 확인받기 전에는 여러 저장소에 push하지 않습니다.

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

## 언어 선택 가이드

사용자 요청에 명시적인 언어가 없으면 다음 휴리스틱을 사용합니다.

| 요청 성격 | 추천 출발점 |
|---|---|
| 폼·테이블 위주의 단일 화면 업무 앱 | Python + FastAPI |
| 인터랙티브 SPA, 차트, 멀티 스텝 마법사 | React + Vite (`react-vite-miniapp` 참고) |
| 빠른 응답이 필요한 백오피스 API | Go + chi 또는 Node + Hono |
| 사내 Java 인프라와 통합 | Spring Boot |
| 시스템 호출이 많은 도구 | Rust + Axum |

언어를 정한 뒤에는 해당 언어의 표준 lint/format 도구(예: Python의 ruff, Node의 eslint+prettier,
Go의 gofmt, Rust의 rustfmt)를 의존성에 추가하되, 사용자가 명시적으로 요청하지 않은 추가 도구는
도입하지 않습니다.

## 기본 샘플 서버와 런타임 교체

base 템플릿에는 생성 직후 바로 실행되는 `app.py` 샘플 서버가 있습니다. 첫 기능 구현은 이 파일을
수정해도 되고, 사용자 요구에 맞는 런타임으로 교체해도 됩니다. 교체할 때는 `entrypoint.sh`가 감지할 수
있는 마커 파일을 반드시 하나 이상 유지하세요.

- Python / FastAPI: `app.py` 또는 `main.py`를 만들고 `/healthz`를 구현합니다.
- Node: `package.json`을 만들고 `start` 스크립트가 `PORT`로 서버를 실행하게 합니다.
- Go: `go.mod`를 만들고 `go run .`로 실행되게 합니다.
- Rust: `Cargo.toml`을 만들고 `cargo run --release`로 실행되게 합니다.
- Java: 루트에 실행 가능한 `*.jar` 산출물을 두거나 빌드 단계가 이를 만들게 합니다.
- 정적 SPA: 빌드 결과 `dist/index.html`을 만들거나 실행 가능한 Node 서버 계약을 둡니다.
- 사전 빌드 서버: 실행 권한이 있는 `bin/server`를 둡니다.

선택한 런타임에 맞춰 `Dockerfile`의 `FROM`과 의존성 설치 단계도 같이 갱신하세요.
`MINIAPP_RUN_CMD`는 위 마커로 표현하기 어려운 커스텀 서버에만 쓰고, 일반 앱의 기본 해결책으로
안내하지 않습니다.

## 구현 원칙

- 사용자의 업무 흐름을 먼저 파악한 뒤 한 화면에서 바로 쓸 수 있는 최소 기능으로 시작합니다.
- 화면, API, 상태 계산을 한 파일에 두더라도 함수 경계를 명확히 나눕니다.
- 입력 검증 실패, 처리 실패, 성공 결과는 모두 사용자 화면에 한국어로 표시합니다.
- 임시 파일, 업로드 결과, 샘플 데이터가 필요하면 저장소 밖 런타임 경로나 환경변수로 위치를 분리합니다.
- 새 의존성은 정말 필요한 경우에만 추가하고, 추가 이유가 코드에서 드러나게 합니다.
- 포털 / 배포 / 표준 OIDC 로그인 관련 변수 이름은 임의로 바꾸지 않습니다.

## 저장공간 / 오래 보관할 데이터

앱이 재생성되거나 재배포되어도 유지되어야 하는 데이터는 코드 저장소나 컨테이너 임시 파일시스템에만
두지 않습니다. 사용자 업로드, 생성 결과, SQLite/파일 DB, 사용자 설정, 재배포 후 보존할 로그가
생기면 앱 설정의 `저장공간` 탭에서 저장공간을 추가해야 합니다.

- 앱 데이터: `/app/data`
- 업로드 파일: `/app/uploads`
- 로그 파일: `/app/logs`
- 설정 파일: `/app/config`
- 임시 캐시: `/tmp`

영구 저장은 `/app/data`, `/app/uploads`, `/app/logs`, `/app/config` 중 목적에 맞는
경로를 쓰고, 임시 저장은 `/tmp`만 사용합니다. `/tmp`는 캐시 전용입니다. 앱 재생성 후 보존할 데이터는
`/tmp`에 쓰지 말고 위의 앱 내부 경로를 사용하세요.

저장공간은 자동 백업을 의미하지 않습니다. 앱 삭제 시 저장공간도 함께 삭제되며, 보존 기간과
복원은 VibeHub 운영자 책임입니다. 코딩 완료 후 재배포 뒤에도 데이터가 남아야 한다고 판단되면
사용자에게 `앱 설정 > 저장공간`에서 어떤 프리셋과 앱 내부 경로를 추가해야 하는지 명시해 보고합니다.

## 운영 접속 장애 대응

운영에서 앱이 열리지 않는다고 보고되면 VibeHub 내부 명령을 미니앱 개발자에게 안내하지 않습니다. VibeHub
운영자는 앱 상세의 `앱 설정 > 운영`에서 컨테이너 상태, 헬스체크, 로그를 보고 원인을 좁힙니다.

- 앱 코드는 시작 시 `PORT`, `/healthz`, 필수 환경변수 누락, 외부 API/DB 연결 실패, 저장공간 경로
  오류를 로그로 식별 가능하게 남깁니다.
- OIDC 실패는 `callback 401`, `invalid_client`, issuer, redirect URI, 누락 env, state cookie 존재
  여부, upstream HTTP 상태처럼 조치 가능한 정보로 기록합니다.
- authorization code, token, `MINIAPP_OIDC_CLIENT_SECRET`, session cookie, DB 비밀번호 원문은
  로그·화면·오류 응답에 남기지 않습니다.
- 환경변수, OIDC secret, redirect URI, 리소스 연결을 바꾼 뒤의 런타임 환경변수 동기화와 앱 재시작
  또는 재배포는 VibeHub 운영자/관리자 조치로 설명합니다.
- 앱 상세의 `앱 설정 > 리소스`에서 같은 소유자의 연결 가능한 앱·내부 서비스·DB를 확인하고 연결을
  관리합니다. DB 접속값을 사용자 환경변수에 복사하지 않으며, 화면에 표시되는 주입 변수 이름만
  확인합니다. 변경 결과가 재배포를 요구하면 VibeHub 운영자/관리자가 재배포합니다.

## 변경 순서

1. 사용자가 요청한 업무 이름, 입력값, 결과 형식을 짧게 정리합니다.
2. 언어와 프레임워크를 결정하고 entrypoint.sh가 감지할 수 있는 마커 파일(`app.py` / `main.py` /
   `package.json` / `go.mod` / `Cargo.toml` / `*.jar` / `dist/index.html` / `bin/server`)을 유지하거나
   새로 만듭니다. 감지 표준에 맞지 않는 커스텀 서버만
   `MINIAPP_RUN_CMD`로 직접 실행 명령을 지정합니다.
3. `Dockerfile`의 `FROM`과 의존성 설치 단계를 언어에 맞게 갱신합니다. `CMD ["./entrypoint.sh"]`와
   `EXPOSE 3000`은 유지합니다.
4. `/healthz`를 가장 먼저 구현하고, 그 위에 화면과 필요한 API를 추가합니다.
5. 사용자가 채워야 하는 새 환경변수가 있으면 `.env.example`에 이름만 추가합니다.
6. 파일 저장이 필요한 기능이면 `저장공간 / 오래 보관할 데이터` 기준에 맞춰 기본 경로를 정하고,
   완료 보고에 필요한 저장공간 설정을 포함합니다.
7. 해당 언어의 문법 확인 명령(예: `python -m compileall`, `tsc --noEmit`, `go vet ./...`,
   `cargo check`)을 통과시킵니다.
8. 로컬에서 `./entrypoint.sh`(또는 `entrypoint.cmd`)를 실행해 `/healthz`가 200을 반환하는지 확인합니다.
9. 변경한 동작과 확인 명령을 사용자에게 간단히 보고합니다.

## 관리형 도메인 공유 JWT

서버형 미니앱은 `MINIAPP_AUTH_JWT_COOKIE_NAME`의 HttpOnly 쿠키를
`MINIAPP_AUTH_JWT_PUBLIC_JWK`로 검증합니다. RS256만 허용하고 issuer, audience, kid,
exp/nbf/iat, sub, jti를 모두 검사합니다. 공개 JWK는 검증 전용이며 서명키를 생성하지 않습니다.
JWT는 사용자 식별만 담당하고 앱 권한과 IP 제한은 VibeHub ForwardAuth가 판단합니다.

## 표준 OIDC 로그인을 추가할 때

표준 OIDC Authorization Code Flow를 구현합니다. 미니앱 백엔드는 discovery 문서에서 authorization,
token, userinfo, JWKS endpoint를 읽고, redirect callback에서 받은 code를 token으로 교환한 뒤 ID
token 또는 userinfo 응답을 검증해 자체 세션을 만듭니다. client secret은 서버에서만 사용하고
브라우저 코드에 넣지 않습니다. VibeHub 세션과 미니앱 세션은 공유하지 않습니다. React-only 앱은
포털 SDK의 표시용 사용자 컨텍스트만 사용하고, 실제 사용자 세션이 필요하면 백엔드를 추가합니다.
사용자 세션이 필요한 앱은 첫 진입에서 업무 화면을 렌더링하기 전에 미니앱 자체 세션을 확인합니다.
자체 세션이 없으면 민감한 데이터나 업무 기능을 노출하지 말고 `/auth/login` 진입을 바로 제공합니다.
포털 iframe 안에서 OIDC 화면을 직접 진행하지 말고 `target="_blank"` 또는 동등한 top-level 탭/창으로
열어 `/auth/callback`에서 세션을 만든 뒤 돌아오게 합니다. `next` 같은 내부 복귀 경로는 허용하지만
URL 인자에 token, secret, authorization code, 사용자 정보를 넣지 않습니다.
다음 환경변수 이름은 반드시 그대로 읽습니다.

- `MINIAPP_APP_ID`
- `MINIAPP_HUB_URL`
- `MINIAPP_OIDC_ISSUER`
- `MINIAPP_OIDC_CLIENT_ID`
- `MINIAPP_OIDC_CLIENT_SECRET`
- `MINIAPP_OIDC_REDIRECT_URI`

`/auth/login`이 302로 Hub에 보낸 뒤 `/auth/callback?...`이 `callback 401`로 끝나면 업무 권한
문제가 아니라 OIDC 계약이 깨진 것입니다. 다음 규칙을 지키세요.

- `/auth/login`과 `/auth/callback`은 미니앱 세션이 생기기 전의 진입점이므로 로그인 보호 미들웨어,
  권한 검사, API key 검사, CSRF wrapper 뒤에 두지 않습니다. callback 유효성은 OIDC `state`와
  `nonce` 검증으로 판단합니다.
- authorize 요청과 token 교환에 쓰는 `redirect_uri`는 `MINIAPP_OIDC_REDIRECT_URI` 값을 그대로
  사용합니다. 운영 배포에서 localhost callback을 하드코딩하지 않습니다.
- `MINIAPP_OIDC_CLIENT_SECRET`은 서버 런타임 환경변수에서 비어 있지 않은 값으로 읽고, 배포 코드에서
  샘플 secret이나 새 client id/secret을 생성하지 않습니다.
- `state`와 `nonce`는 같은 미니앱 session cookie로 redirect 전후에 유지합니다. session secret을
  요청마다 새로 만들거나 replica마다 다르게 두지 않습니다.
- 실패 로그는 issuer, redirect URI, 앱 id, 누락된 환경변수 이름, state cookie 존재 여부, upstream
  HTTP 상태 정도만 남기고, authorization code, token, `MINIAPP_OIDC_CLIENT_SECRET`, session cookie 같은
  민감한 값은 기록하지 않습니다.

## 확인 명령

언어별 문법/타입 확인 후 entrypoint로 실행해 `/healthz`를 확인합니다.

```bash
# 1) 언어별 문법/타입 확인 (택1)
python -m compileall app.py        # Python
npm run typecheck                  # Node / Frontend
go vet ./...                       # Go
cargo check                        # Rust

# 2) 진입점으로 실행 (모든 언어 공통)
./entrypoint.sh                    # macOS / Linux
# Windows: entrypoint.cmd
# 다른 포트: PORT=4000 ./entrypoint.sh
# 커스텀 명령: MINIAPP_RUN_CMD='./my-server --port $PORT' ./entrypoint.sh

# 3) Health 확인
curl -fsS http://localhost:3000/healthz
```

## 공용 스킬 동기화

초기 샘플코드에는 기본 스킬 스냅샷이 `.claude/skills/<slug>/SKILL.md`와
`.codex/skills/<slug>/SKILL.md`에 포함되어 있습니다. 작업을 시작하기 전에 OS에 맞는
동기화 스크립트를 실행해 Hub의 최신 공용 스킬로 최신화하세요. 스크립트는
`MINIAPP_HUB_URL` 환경변수 또는 `.env.base`에서 VibeHub URL을 읽어 `/api/shared-skills`
피드를 호출해 각 스킬을 추가/갱신하며 로컬 스킬을 삭제하지 않습니다. VibeHub URL이 없거나
네트워크가 없으면 조용히 건너뛰므로 항상 먼저 실행해도 안전합니다.

```bash
# macOS / Linux
sh scripts/sync-skills.sh

# Windows (cmd.exe)
scripts\sync-skills.cmd
```

## 로컬 개발 환경변수 (.env.base)

`.env.base`는 VibeHub가 앱 생성 시 자동 생성한 실제 설정값입니다
(허브 주소, 앱 아이디, OIDC issuer/client id — 시크릿 제외).
로컬 개발 시 이 파일을 `.env`로 복사한 뒤,
`MINIAPP_OIDC_CLIENT_SECRET`을 VibeHub 앱 설정 페이지에서 복사해 채우세요.
`.env`는 절대 커밋하지 마세요(`.gitignore`에 포함됨).
배포 앱에서 새 일반/비밀 환경변수가 필요하면 `.env`를 배포용 설정으로 쓰라고 안내하지 말고
VibeHub 앱 상세의 `앱 설정 > 환경변수`에 값을 등록하도록 안내하세요.

## VibeHub edge access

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
있지만 권한은 계속 ForwardAuth가 판단합니다. 커스텀 도메인과 localhost에서는 표준 VibeHub OIDC
로그인을 계속 사용하세요.
