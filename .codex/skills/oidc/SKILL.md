---
name: oidc
description: Implement VibeHub login with managed-domain shared JWT verification and standard OIDC fallback. Use when a miniapp needs "VibeHub 계정으로 로그인", MINIAPP_AUTH_JWT_*, /auth/login, /auth/callback, MINIAPP_OIDC_* server credentials, or local OIDC testing.
---

# VibeHub Shared JWT and Standard OIDC

Managed-domain backend miniapps first verify the Hub shared HttpOnly JWT. Custom
domains and localhost do not receive that parent-domain cookie and use 표준 OIDC
Authorization Code Flow instead. Do not send the iframe directly through an
identity-provider screen.

The Hub session cookie remains Hub-only. The shared JWT is a separate identity
token sent only to the managed app domain tree. It is not an authorization
decision; Hub ForwardAuth continues to enforce current app access and IP policy.

Auth profile: backend miniapps are confidential clients and may use
`MINIAPP_OIDC_CLIENT_SECRET` on the server. React-only/static miniapps use
`portal:init` only as display context; if they need an authenticated session,
add a backend and keep the secret there. Internal services and database apps do
not receive user-session OIDC clients.

## First Entry Session Check

If a miniapp requires a user session, verify the managed-domain shared JWT first
on 첫 진입, then check the miniapp's 자체 세션 (OIDC session). If neither is valid, do
not expose sensitive data or app actions; immediately provide a `/auth/login`
entry point and, when embedded in Hub, request top-level OIDC startup through
the iframe bridge below. A `next` value may be used only as an internal return
path. A `return_to` value may point back to an allowlisted Hub run page. Do not
put token, secret, authorization code, or user profile data in URL parameters.

## Runtime Contract

Hub injects these values into web-app runtimes. Read the names exactly as
written and keep secrets on the server.

| Variable | Meaning |
|---|---|
| `MINIAPP_APP_ID` | Hub app id/slug. Use for logs and app-specific checks. |
| `MINIAPP_HUB_URL` | Hub public base URL, for example `https://apphub.minisoft.kr`. |
| `MINIAPP_HUB_RUN_URL` | Optional Hub run-page URL to return to after local OIDC login, for example `http://localhost:5173/apps/my-app/run` during local development. |
| `MINIAPP_OIDC_ISSUER` | Standard issuer URL, normally `${MINIAPP_HUB_URL}/oidc`. |
| `MINIAPP_OIDC_CLIENT_ID` | Miniapp OIDC client id. |
| `MINIAPP_OIDC_CLIENT_SECRET` | Miniapp OIDC client secret. Server-side only; never expose it to browser code. |
| `MINIAPP_OIDC_REDIRECT_URI` | Callback URL handled by the miniapp backend, usually `/auth/callback`. |
| `MINIAPP_SESSION_SECRET` | Secret for signing the miniapp's own local session cookie. Hub injects a per-app value at container startup and keeps it stable across redeploys. Required: the backend template refuses to start (fail-fast) instead of falling back to a shared sample secret, so a missing value is a runtime-env problem to fix in Hub, never a reason to hardcode one. |
| `MINIAPP_AUTH_JWT_COOKIE_NAME` | Shared HttpOnly JWT cookie name. Read it from server requests, never browser JavaScript. |
| `MINIAPP_AUTH_JWT_ISSUER` | Exact issuer required while validating the shared JWT. |
| `MINIAPP_AUTH_JWT_AUDIENCE` | Exact audience required while validating the shared JWT. |
| `MINIAPP_AUTH_JWT_PUBLIC_JWK` | Single-line public RSA JWK. Verification-only; the Hub private signing key is never injected. |

## Managed-Domain Shared JWT

Verify the shared cookie before checking the local OIDC session. Allow only
`RS256`; require the configured `kid`, issuer and audience plus `sub`, `jti`,
`iat`, `nbf`, and `exp`, with at most 30 seconds of clock skew. Treat validation
failure exactly like a missing login and never log the token. Use its claims for
identity only. Do not copy it into a new long-lived session or make app access
decisions from profile claims. Add `Cache-Control: no-store` to responses whose
content depends on either shared-JWT or OIDC-session authentication.

When the active identity came from the shared JWT, do not present the miniapp's
local `/auth/logout` as though it ended that login. Explain that the user must
log out globally in Hub and provide a top-level Hub link. Keep `/auth/logout`
for clearing the miniapp-owned OIDC fallback session.

## Standard Flow

1. The miniapp page links to `/auth/login`. In iframe shells, use the embedded
   auto-login bridge below so the OIDC redirect starts in the 최상위 창.
2. The miniapp backend reads
   `${MINIAPP_OIDC_ISSUER}/.well-known/openid-configuration`.
3. `/auth/login` redirects to the discovered `authorization_endpoint` with
   `response_type=code`, `scope=openid profile email`, `client_id`,
   `redirect_uri`, `state`, and `nonce`.
4. Hub authenticates the user with its normal session or upstream Microsoft
   login.
5. Hub redirects back to `MINIAPP_OIDC_REDIRECT_URI`.
6. `/auth/callback` exchanges the code at the discovered `token_endpoint`.
7. The miniapp validates the ID token using the discovered `jwks_uri`, expected
   issuer, client id audience, nonce, expiry, and issued-at claims.
8. The miniapp stores a minimal user profile in its own session cookie.

Use `sub` as the stable user key. Treat `email`, `team`, `job_title`, and
`jobTitle` as mutable profile claims from Hub.

Token exchange client authentication: VibeHub managed confidential clients use
`client_secret_post`. If you implement the token request manually, send
`grant_type`, `code`, `redirect_uri`, `client_id`, and `client_secret` in the
`application/x-www-form-urlencoded` POST body. Do not send
`Authorization: Basic`; with VibeHub this can return `401 invalid_client` even
when the runtime secret is correct.

## Embedded Hub Auto Login

When a user is already logged into Hub but has not yet created the miniapp's
own session, the miniapp can feel like "auto login" while still using standard
OIDC:

1. Render no business data.
2. Build an auth URL on the miniapp origin, usually
   `/auth/login?return_to=<Hub run page>`.
3. If embedded, send `window.parent.postMessage({ type: "miniapp:auth-required",
   version: 1, href: authUrl }, hubOrigin)`.
4. Also render a visible fallback link:
   `<a href="/auth/login?return_to=..." target="_top">VibeHub 계정으로 로그인</a>`.
5. Hub validates the message `origin` and iframe `source`, then navigates the
   top-level page to the miniapp `/auth/login`.
6. `/auth/login` stores the safe `return_to` in the miniapp OAuth/session
   cookie before redirecting to the Hub authorization endpoint.
7. `/auth/callback` verifies `state` and `nonce`, exchanges the code, creates
   the miniapp's own session cookie, and redirects to `return_to` or `/`.

The shipped Python FastAPI template already implements this: `/auth/login`
stores the validated `return_to` in the miniapp session before redirecting to
Hub, its home page posts `miniapp:auth-required` to the Hub shell when embedded
without a session, and `/auth/callback` redirects back to the stored
`return_to`. Keep that contract when you extend the template so the top-level
round trip returns the user to the Hub run page.

Only allow `return_to` values that are relative paths or trusted Hub run-page
origins. Reject external origins. Never include authorization codes, tokens,
client secrets, raw user profiles, or session values in `return_to`.

This bridge is only a navigation helper. It is not a custom auth protocol and
must not exchange browser messages for app sessions. The session is created
only after `/auth/callback` completes the OIDC code flow.

## Callback 401 Prevention

If production logs show `/auth/login` returning 302 and `/auth/callback?...`
returning `callback 401`, debug the OIDC contract before changing business
authorization.

- In short, do not protect `/auth/login` or `/auth/callback`.
- Do not wrap these routes with login-required middleware, app-role checks,
  API-key checks, or CSRF wrappers. These routes run before the miniapp session
  exists; only the OIDC `state` and `nonce` checks should decide whether the
  callback is valid.
- Use `MINIAPP_OIDC_REDIRECT_URI` unchanged as the `redirect_uri` sent to the
  authorization endpoint, and use the same value for the code-to-token exchange.
  In production it must be the app's external callback URL, not a localhost URL.
- Require non-empty `MINIAPP_OIDC_CLIENT_ID` and `MINIAPP_OIDC_CLIENT_SECRET`
  from server runtime environment. Never generate a new OIDC client id/secret in
  app code, and never fall back to sample secrets in deployed code.
- Use `client_secret_post` for the token endpoint: put `client_id` and
  `client_secret` in the form body. If a hand-written implementation sends
  `Authorization: Basic`, VibeHub can reject the token request with
  `invalid_client` even when all runtime env values are present.
- If `/auth/callback` receives both `code` and `state` but the OAuth error is
  `invalid_client`, treat it as token-endpoint client authentication failed.
  This usually means the miniapp runtime has a missing, stale, or mismatched
  `MINIAPP_OIDC_CLIENT_SECRET`, the `MINIAPP_OIDC_CLIENT_ID` belongs to a
  different Hub client, or Hub-side secret rotation was not followed by runtime
  env sync and app restart. Do not fix this by changing business permissions,
  bypassing callback validation, or creating a new client in app code. A Hub
  operator must compare the Hub app's current OIDC client id/secret with the
  deployed runtime env, run the Hub runtime env sync path when needed, and
  restart/redeploy the app.
- Keep `state` and `nonce` in the same miniapp session cookie across the
  top-level redirect. Do not regenerate the session signing secret per request
  or per worker; all replicas of the same app must share the same session
  secret.
- When logging failures, sanitize sensitive values. Log issuer, redirect URI,
  app id, missing env names, state-cookie presence, error class, and upstream
  HTTP status. Do not log authorization codes, tokens, raw
  `MINIAPP_OIDC_CLIENT_SECRET`, or session cookie values.

## Operator Log Runbook

When the deployed miniapp cannot be opened, keep the boundary clear: miniapp
developers should not run Hub repository commands, edit Hub DB state, or access
Hub server shells. A Hub operator uses the Hub app detail screen, especially
`앱 설정 > 운영`, to inspect container status, health checks, logs, and recent
deployment history.

1. Confirm the container is running, the image tag/digest matches the expected
   deployment, and the health check route responds. A port or health path
   mismatch is a runtime setting problem, not an authorization problem.
2. Open logs and look first for startup errors, port bind failures, missing
   runtime env names, upstream API/DB failures, storage path errors, and OIDC
   `callback 401` or `invalid_client`.
3. If logs show `callback 401` or `invalid_client`, check redirect URI,
   client id/secret, `client_secret_post`, and state/nonce session continuity.
   Secret rotation, redirect registration, and runtime env sync are Hub
   operator/admin actions followed by app restart or redeploy.
4. If the app worked on the previous release, compare the current image
   tag/digest with recent deployment history and roll back to a known-good
   image or redeploy a fixed image.
5. Keep logs safe: issuer, redirect URI, app id, image tag/digest, missing env
   names, state-cookie presence, error class, and upstream HTTP status are
   acceptable. Authorization codes, tokens, raw
   `MINIAPP_OIDC_CLIENT_SECRET`, DB passwords, and session cookie values are
   not.

## Backend Pattern

The Python FastAPI template already implements this shape with Authlib:

```python
from authlib.integrations.starlette_client import OAuth

oauth = OAuth()
oauth.register(
    name="miniapp_hub",
    server_metadata_url=f"{MINIAPP_OIDC_ISSUER}/.well-known/openid-configuration",
    client_id=MINIAPP_OIDC_CLIENT_ID,
    client_secret=MINIAPP_OIDC_CLIENT_SECRET,
    client_kwargs={
        "scope": "openid profile email",
        "token_endpoint_auth_method": "client_secret_post",
    },
)
```

Required routes:

```text
GET /auth/login
GET /auth/callback
GET /auth/logout
```

After callback, store only the user/session data the miniapp needs:

```json
{
  "sub": "hub-user-id",
  "email": "user@example.com",
  "name": "사용자",
  "picture": null,
  "team": null,
  "jobTitle": null
}
```

## 로컬 테스트

Miniapp developers do not run Hub repository commands. They should get local
OIDC values from the Hub UI or from a Hub operator.

### Miniapp Developer Path

1. Ask the Hub operator to create/open the app in Hub if you cannot access the
   app detail screen.
2. Go to the app detail/settings screen in Hub.
3. In `로컬 개발용 표준 OIDC 설정`, enter the local miniapp port, usually
   `3000`.
4. Copy the generated `.env` block into the miniapp checkout.
5. Run the miniapp and open `http://localhost:3000`.
6. If you run the Hub frontend on a separate dev port, set
   `MINIAPP_HUB_RUN_URL` to the Hub run page, for example
   `http://localhost:5173/apps/my-miniapp/run`.
7. Open the miniapp through the Hub run page. If Hub is already logged in, the
   miniapp should start the OIDC flow automatically and return to the run page.
8. Confirm the callback hits `http://localhost:3000/auth/callback`, creates the
   miniapp session, and then shows the logged-in user.

### Hub Operator Path

Only a Hub operator or maintainer working inside the Hub system may prepare the
local test values.

1. Start Hub locally with the Hub repository's normal startup command.
2. Create or open a web-app miniapp in Hub.
3. In `로컬 개발용 표준 OIDC 설정`, enter the local miniapp port, usually
   `3000`.
4. Copy the generated `.env` block and give it to the miniapp developer through
   the approved channel.

The generated block has this shape:

```dotenv
PORT=3000
MINIAPP_SESSION_SECRET=...
MINIAPP_APP_ID=my-miniapp
MINIAPP_HUB_URL=http://localhost:8000
MINIAPP_HUB_RUN_URL=http://localhost:5173/apps/my-miniapp/run
MINIAPP_OIDC_ISSUER=http://localhost:8000/oidc
MINIAPP_OIDC_CLIENT_ID=...
MINIAPP_OIDC_CLIENT_SECRET=...
MINIAPP_OIDC_REDIRECT_URI=http://localhost:3000/auth/callback
```

Check OIDC discovery before debugging application code:

```bash
curl "$MINIAPP_OIDC_ISSUER/.well-known/openid-configuration"
```

## Browser-Only Apps

React-only or static miniapps cannot safely hold
`MINIAPP_OIDC_CLIENT_SECRET`. Use the Hub portal context passed to the runtime
shell for display-only personalization only. If the miniapp needs its own
authenticated session, add a backend and implement the flow above there.

## Korean Error Copy

- 환경변수 누락: `"로그인 설정을 확인하세요."`
- OIDC discovery 실패: `"OIDC 설정을 불러오지 못했습니다."`
- 로그인 시작 실패: `"로그인 화면으로 이동하지 못했습니다."`
- callback 실패: `"로그인 처리 중 문제가 발생했습니다."`
- 권한 부족: `"이 미니앱을 사용할 권한이 없습니다."`

## Do Not Use

- Do not create Hub-specific browser message login flows.
- Do not create one-time auth tickets.
- Do not exchange custom browser tickets for app sessions.
- Do not store OIDC client secrets in frontend code.
- Do not share the Hub session cookie with miniapp domains; only the managed,
  verification-only identity JWT may use the parent app domain.