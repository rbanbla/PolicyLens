---
name: vibehub-miniapp-mcp
description: Add or update official MCP tools inside a VibeHub miniapp or internal service. Use when a user asks to expose miniapp capabilities to AI agents, create mcp_server.py, register FastMCP tools, add the VibeHub streamable-http manifest marker, mount /_vibehub/mcp, implement actor-JWT verification, classify read/write/dangerous tools, or troubleshoot VibeHub miniapp MCP discovery and calls.
---

# Add MCP Tools to a VibeHub Miniapp

Implement MCP only when the user explicitly requests AI Agent tools for the miniapp. Keep the
default app free of MCP server files, dependencies, and manifest configuration otherwise. If the
starter already contains a generic conditional mount hook, reuse it without treating that hook as
an enabled MCP server.

Work only in the miniapp repository. Do not run VibeHub Hub management commands, edit Hub database
state, or request Hub server-shell access. Treat runtime secret injection, global MCP settings,
redirect registration, and secret rotation as VibeHub operator or administrator actions.

## Inspect Before Editing

1. Confirm the app has a server backend. VibeHub supports app-provided MCP Tools for `WEB_APP` and
   `INTERNAL_SERVICE`; a browser-only static frontend needs a backend before it can host MCP.
2. Find the server entrypoint, dependency file, application lifespan, deployment manifest, and
   health route.
3. Check whether `mcp_server.py`, an `mcp:` manifest marker, or `/_vibehub/mcp` already exists.
   Extend an existing official implementation instead of creating a second server.
4. Identify the app's real user and permission model. VibeHub authenticates the actor, but the
   miniapp must still authorize each business operation.

## Use the Official Protocol Contract

- Use the official MCP SDK and Streamable HTTP transport. Do not create MCP YAML Tool definitions,
  a custom dispatcher, or a VibeHub-specific MCP wrapper.
- Use local Tool names matching `[a-z][a-z0-9_-]{0,62}`. VibeHub publishes them as
  `<app-slug>.<local-name>`.
- Supply `_meta["com.vibehub/required-permission"]` on every Tool.
- Make type hints and docstrings the source of the input schema and description.
- Classify risk with `ToolAnnotations`:
  - read: `readOnlyHint=True`, `destructiveHint=False`
  - write: `readOnlyHint=False`, `destructiveHint=False`
  - dangerous: `destructiveHint=True`
- Keep inputs and outputs JSON-serializable objects. Do not expose secrets in Tool results.
- Never accept or forward the MCP client's OAuth token or API key. The app receives only a
  short-lived VibeHub actor JWT.

## Python FastAPI Implementation

For Python, add compatible dependencies without removing the app's existing pins:

```text
mcp>=1.28,<2
PyJWT>=2.10,<3
```

Create `mcp_server.py` with the official SDK. Adapt the example Tool to the requested domain and
replace the placeholder authorization check with the miniapp's real policy.

```python
import os

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl


class VibeHubTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = jwt.decode(
                token,
                os.environ["MINIAPP_MCP_SIGNING_SECRET"],
                algorithms=["HS256"],
                audience=os.environ["MINIAPP_APP_ID"],
                issuer=os.environ["MINIAPP_MCP_ISSUER"].rstrip("/"),
                options={"require": ["iss", "aud", "sub", "tool", "jti", "iat", "exp"]},
            )
        except (KeyError, jwt.PyJWTError):
            return None
        return AccessToken(
            token=token,
            client_id="vibehub-gateway",
            scopes=["vibehub:tools"],
            expires_at=int(claims["exp"]),
            subject=str(claims["sub"]),
            claims=claims,
        )


mcp = FastMCP(
    "My VibeHub App",
    stateless_http=True,
    json_response=True,
    token_verifier=VibeHubTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(os.environ["MINIAPP_MCP_ISSUER"]),
        resource_server_url=AnyHttpUrl(os.environ["MINIAPP_MCP_RESOURCE_URL"]),
        required_scopes=["vibehub:tools"],
    ),
)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    meta={"com.vibehub/required-permission": "task.read"},
)
async def task_list(status: str | None = None) -> dict:
    """현재 사용자가 볼 수 있는 작업 목록을 조회합니다."""

    access_token = get_access_token()
    if access_token is None or access_token.claims.get("tool") != "task_list":
        raise PermissionError("허용되지 않은 Tool 호출입니다.")
    actor_id = str(access_token.claims["sub"])
    # Query only records this actor may read according to the miniapp's own policy.
    return {"tasks": []}
```

Mount the MCP application at `/_vibehub`. Preserve the app's existing lifespan work and run both
lifecycles together rather than replacing startup or shutdown logic.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from mcp_server import mcp


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async with mcp.session_manager.run():
        # Preserve existing startup/shutdown work inside this context.
        yield


app = FastAPI(lifespan=lifespan)
app.mount("/_vibehub", mcp.streamable_http_app())
```

The resulting protocol endpoint must be `POST /_vibehub/mcp`. Do not put that path behind the
miniapp's browser-session login middleware, CSRF checks, or interactive redirect flow; the MCP SDK
must authenticate it with the actor JWT.

## Opt In Through the App Manifest

Add this marker to `app-manifest.yaml`; keep all existing manifest fields:

```yaml
mcp:
  transport: streamable-http
  tools: []
```

Do not hand-maintain Tool schemas in the manifest. After a successful deployment, VibeHub calls
the running app's official `tools/list` and stores the discovered contracts. The deployment
webhook must continue sending the complete manifest as `appManifestBase64`; preserve the canonical
VibeHub CI job that already does this.

VibeHub injects these platform-managed values after MCP opt-in:

```text
MINIAPP_APP_ID
MINIAPP_MCP_ISSUER
MINIAPP_MCP_RESOURCE_URL
MINIAPP_MCP_SIGNING_SECRET
```

Do not add real values to `.env`, `.env.example`, source control, logs, or tests. If provisioning
or injection is missing in a deployed environment, report it as a Hub operator action.

## Authorization, Approval, and Idempotency

For every Tool:

1. Require an authenticated access token.
2. Verify `claims["tool"]` equals the local handler name.
3. Use stable `claims["sub"]` as the actor id; treat email and display name as mutable profile data.
4. Apply the miniapp's own record- and action-level authorization.
5. Return only data the actor may access.

VibeHub filters by installation, app visibility, IP policy, and global MCP/write settings.
Those checks do not replace miniapp authorization. Dangerous Tools are queued for user approval in
VibeHub before delivery to the app.

Make every write and dangerous handler idempotent. Store actor JWT `jti` in durable app storage
with a unique constraint and return the previous result for a repeated request. Do not rely only on
process memory. Never log raw JWTs, signing secrets, Tool arguments, idempotency keys, or response
payloads containing business data.

## Verify the Change

Run the miniapp's focused tests plus these checks:

1. Start the app with non-production test values for the four MCP environment variables.
2. Confirm `GET /healthz` still returns `200`.
3. Confirm `POST /_vibehub/mcp` is handled by the MCP server and is not redirected to browser login.
4. Use an official MCP client test session to call `initialize` and `tools/list` with a valid test
   actor JWT.
5. Confirm invalid signature, issuer, audience, expiration, or Tool claim is rejected.
6. Confirm each handler enforces the miniapp's own actor authorization.
7. Confirm write replay with the same `jti` does not repeat the side effect.
8. Build the deployment image and ensure `mcp_server.py` is included.

After a successful deployment, VibeHub automatically registers the discovered Tools. Once the
user installs the app, its Tools are available to connected agents under the policies above.
New Tools added by later deployments become available automatically to existing installations;
no per-Tool enable switch, permission-screen step, or reinstallation is required. Read and write
Tools run without per-Tool approval; dangerous Tools still require approval for each execution.
Connected agents can find a Tool with `search_tools`, inspect it with `get_tool`, and invoke it
with `call_tool`. A changed Tool contract invalidates older references; the caller must search
again after `TOOL_VERSION_CHANGED`.

## Diagnose Failures

- Tool absent from VibeHub: confirm the deployment is running, the manifest contains the MCP
  marker, `/_vibehub/mcp` is reachable internally, and official `tools/list` succeeds.
- Discovery fails: confirm all Tools have valid names, docstrings, object schemas,
  `ToolAnnotations`, and `com.vibehub/required-permission` metadata.
- `TOOL_NOT_FOUND`: confirm the user installed the app, the Tool was registered by a successful
  deployment, and the user can view the app and passes its IP policy. Do not reveal hidden Tool
  existence.
- `TOOL_VERSION_CHANGED`: run `search_tools` and `get_tool` again; do not retry old arguments
  blindly.
- Write Tool absent: a Hub operator must confirm `MCP_WRITE_TOOLS_ENABLED`; the miniapp developer
  must not change Hub runtime flags.
- Upstream authentication failure: check only the names and presence of injected MCP environment
  values plus issuer/audience configuration. Never print their raw values.

Report changed files, Tool names and risk classes, authorization behavior, tests run, and any Hub
operator action still required. Do not reproduce secrets or sensitive Tool inputs/results.