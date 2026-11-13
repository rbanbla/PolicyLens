---
name: vibehub-mcp
description: Configure and use VibeHub MCP from Codex, Claude Code, or another MCP client, registering Claude Code in user scope so the connection is available across projects. Use when connecting to VibeHub, creating or updating an app, applying local Git changes, inspecting CI or deployments, managing runtime environment and resource connections, or troubleshooting VibeHub build, health, log, permission, and OIDC failures.
---

# VibeHub MCP

Use VibeHub MCP as the Hub-side control plane while keeping source edits in the local miniapp
repository. Discover the live Tool list before acting, inspect with read-only Tools first, and make
the smallest authorized change that resolves the request.

## Resolve and Register the MCP URL

Find the VibeHub base URL in this order:

1. Read `MINIAPP_HUB_URL` from the process environment.
2. Read `VITE_MINIAPP_HUB_URL` when working in a browser-only Vite project.
3. Read either variable from the project root `.env.base` file.
4. Use the origin of the current VibeHub page when browser context is available.
5. Ask the user for the VibeHub base URL only when none of the above exists.

Parse the candidate as a URL. Keep only its scheme, host, and optional port; discard its path,
query, and fragment. Remove a trailing slash and append exactly `/mcp`. Do not append `/mcp` to
an OIDC, API, app-run, or other nested path. Do not hardcode an organization-specific domain.

Treat the MCP URL shown in VibeHub `코딩도구 > MCP · API` as authoritative when it is available.
Register the normalized URL with the client the user is using:

```text
codex mcp add vibehub --url <VIBEHUB_BASE_URL>/mcp

claude mcp add --transport http --scope user vibehub <VIBEHUB_BASE_URL>/mcp
claude mcp login vibehub
```

Always register VibeHub in Claude Code with `--scope user` so the same connection is available in
every project. Codex normally opens the browser for OAuth while adding the server. Complete Claude
OAuth with `claude mcp login vibehub` when registration does not finish it automatically. Adapt the
same normalized endpoint and OAuth flow for other Streamable HTTP MCP clients.

After connecting:

1. Call `whoami` and confirm the expected VibeHub identity and role.
2. Refresh or inspect the MCP protocol `tools/list`; treat the live response as authoritative.
3. Read `vibehub://guides/miniapp-development` or call
   `get_miniapp_development_guide` before creating or implementing a web app or internal service.

## Available VibeHub Capabilities

Tools can be absent because VibeHub enables read, write, command, and installed-app capabilities
separately. Never infer availability from this catalog when `tools/list` says otherwise.

| Area | Tools and purpose |
|---|---|
| Identity and discovery | `whoami`; find manageable or visible apps with `list_apps`; inspect one app with `get_app`; read the platform contract with `get_miniapp_development_guide`; discover shared skills with `list_skills` and `get_skill`. |
| AI Agent model access | Discover enabled model aliases and public pricing with `list_ai_models`; inspect an app's access, budget, and usage with `get_app_ai_agent_access`; request an app key with `request_app_ai_agent_access` when write Tools are enabled. |
| App lifecycle and review | Create an app or resource with `create_app`; edit metadata with `update_app`; prepare an icon upload with `create_app_icon_upload`, then send the local file to its short-lived multipart URL; submit with `request_app_review`; approve or reject with `review_app` when the caller has the required role. |
| Repository and CI | Inspect commits, jobs, and repository state with `get_repository_status`; read a bounded redacted Job tail with `get_repository_job_log`; obtain canonical CI with `get_gitlab_ci_config`; obtain one-time Git credentials with `issue_git_credentials`; start CI with `trigger_pipeline`. |
| Environment and resources | Inspect redacted runtime configuration with `get_app_environment`; change user-managed values with `update_app_environment`; inspect available and active connections with `get_app_connections`; connect or disconnect resources with `create_app_connection` and `delete_app_connection`. |
| Deployment and runtime | Inspect history with `list_deployments` and `get_deployment`; redeploy with `redeploy_app`; restore a known deployment with `rollback_app`; inspect health and resource usage with `get_runtime_status`; read bounded logs with `get_app_logs`; change the probe path with `set_app_health_check_path`; run a bounded container command with `run_app_command` only as a last-resort operator action. |
| Installed app Tools | Use namespaced Tools exposed by installed apps when present. Poll a conditional or approval-backed execution with `get_app_tool_execution` when that Tool is advertised. |

Successful and failed built-in Tool calls normally use an envelope containing `ok`, `data`,
`error`, and `requestId`. Retry only errors explicitly marked retryable, normally timeout or
upstream-unavailable failures. Do not retry validation, conflict, authentication, or permission
errors without correcting their cause.

## Enable AI Agent Model Access for a Miniapp

1. Call `list_ai_models` before implementing a model-backed feature. Use a returned `name` value
   as the OpenAI-compatible `model`; do not use or infer an internal provider model identifier.
   VibeHub owns provider routing and fallback configuration.
2. Call `get_app_ai_agent_access(appId)` to confirm the resource is supported and inspect the
   current request, key, budget, and usage state. Only web apps and internal services are eligible.
3. If the state allows a request and `request_app_ai_agent_access` is advertised, call it once.
   A VibeHub administrator must approve the request in the Hub UI; MCP does not approve requests
   or reveal or rotate the resulting key.
4. After approval, VibeHub schedules or requires a redeployment. The deployed miniapp receives
   `MINIAPP_LLM_BASE_URL` and `MINIAPP_LLM_API_KEY` as platform-managed environment variables.
   Read them only in the miniapp backend and never copy their values into source, user-managed
   environment settings, logs, prompts, or Tool results.
5. Recheck `get_app_ai_agent_access` after approval and deployment. Treat `usageAvailable=false`
   as a temporary usage-reporting limitation, not proof that the approved key is invalid.

## Create a Project

1. Read the miniapp development guide and identify the requested resource type, source type,
   framework, required environment variables, health path, and login needs.
2. Call `whoami` and `list_apps` to avoid duplicates and verify creation permission.
3. Call `create_app` with the minimum requested metadata. Keep the returned `appId` for every
   following operation.
4. For a managed or existing GitLab source, call `get_gitlab_ci_config` immediately. Preserve an
   existing custom pipeline while merging or restoring the returned canonical VibeHub jobs and
   never request the values of VibeHub-managed CI secrets.
5. Call `issue_git_credentials` only when repository access is actually needed. Treat the returned
   token as a one-time secret; use it without echoing, logging, committing, or repeating it in the
   completion report.
6. Implement and test code in the local miniapp repository. Listen on `PORT`, defaulting to `3000`,
   and return `200 OK` from the configured health path, normally `GET /healthz`.
7. Commit and push through the local Git workflow. Do not use `run_app_command` to edit the
   deployed container as a substitute for source control.
8. Call `trigger_pipeline`, then verify `get_repository_status`, `list_deployments`,
   `get_deployment`, and `get_runtime_status`. Use `get_app_logs` when runtime verification fails.

## Apply Changes

- Inspect the current app, repository, deployment, environment, and connections before changing
  them. Do not assume the local checkout or app id is current.
- Make code changes locally, test them, commit, push, and trigger the intended ref's pipeline.
- Use `update_app` only for requested VibeHub metadata changes.
- To change an app icon, call `create_app_icon_upload(appId, filename)`, then immediately upload
  the local PNG, JPG, or WebP file as multipart field `file` to the returned URL with the returned
  Bearer token. The grant expires after five minutes and is consumed by the first successful
  upload. Do not print, persist, commit, or repeat the upload token in the completion report.
- Use `update_app_environment` only for user-managed keys. Preserve an existing Secret when no new
  value was supplied, and never attempt to modify platform-managed `PORT`, `MINIAPP_*`, CI, or
  connection variables.
- Use resource connection Tools instead of copying DB URLs or passwords into user environment
  variables. Verify only the redacted `injectedKeys` returned by VibeHub.
- Call `redeploy_app` when an environment, connection, or health-path result says restart or
  redeployment is required. Recheck deployment state, runtime health, and logs afterward.

## Troubleshoot from Evidence

Start with read-only Tools and preserve the Hub operator versus miniapp developer boundary. A
miniapp developer normally uses the miniapp repository, VibeHub web UI, and injected environment;
do not tell them to run Hub repository management commands, edit Hub database state, or access a
Hub server shell.

### CI Failure

1. Call `get_repository_status` and identify the failed pipeline and Job.
2. Call `get_repository_job_log` for the relevant Job and inspect the redacted tail.
3. Call `get_gitlab_ci_config` and compare the canonical VibeHub jobs with the local
   `.gitlab-ci.yml`.
4. Fix source or CI locally, push, call `trigger_pipeline`, and monitor the new Job. Do not reveal
   managed CI variable values.

### Deployment or Runtime Failure

1. Call `list_deployments`, then `get_deployment` for the failing deployment and its public events.
2. Call `get_runtime_status` and `get_app_logs` to distinguish image startup, port binding, health
   path, missing environment, upstream dependency, storage, and application errors.
3. Inspect environment and resource connections when the evidence points to configuration.
4. Apply the minimum fix and redeploy. Use `rollback_app` only when the user explicitly selects a
   known-good deployment or clearly authorizes rollback.

### Health, Environment, or Connection Failure

- Confirm the configured health path and the application's implemented route before calling
  `set_app_health_check_path`.
- Compare `get_app_environment` missing-required keys with the app's `.env.example`. Ask for a new
  Secret value only when it is absent or the user requested rotation.
- Use `get_app_connections` to detect unavailable targets, prefix collisions, or a missing
  connection. Create or delete only the specific connection requested, then redeploy if required.

### OIDC `callback 401`

Treat `/auth/login` redirect followed by `/auth/callback` 401 as an OIDC contract failure, not a
generic app-role problem. Check that:

- `MINIAPP_OIDC_CLIENT_SECRET` is non-empty and belongs to the configured client id.
- `MINIAPP_OIDC_REDIRECT_URI` is used unchanged in both authorization and token exchange.
- Token exchange uses `client_secret_post`, not `Authorization: Basic`.
- `/auth/login` and `/auth/callback` are not behind login-required middleware.
- `state` and `nonce` remain in the same miniapp session cookie across the redirect.

Describe secret rotation, redirect registration, runtime environment synchronization, restart,
and redeployment as VibeHub operator or administrator actions. Log only issuer, redirect URI, app
id, missing environment names, state-cookie presence, error class, and upstream status. Never log
authorization codes, tokens, raw client secrets, or session cookie values.

### Authentication or Permission Failure

Call `whoami`, then confirm app visibility, ownership, membership, and the role needed by the Tool.
Seeing an app does not imply access to repository, deployment, runtime, environment, review, or
command operations. Do not bypass VibeHub RBAC or reinterpret `NOT_FOUND` as proof that a hidden
app exists.

## Protect Destructive Actions and Secrets

- Confirm the exact app, deployment, environment keys, connection, ref, or command before a
  destructive call.
- Obtain explicit user authorization before `rollback_app`, deleting environment keys, calling
  `delete_app_connection`, approving or rejecting a review, or using `run_app_command`.
- Prefer redeploying source-controlled code over container commands. When a bounded diagnostic
  command is necessary, avoid commands that print environment variables, tokens, cookies,
  credentials, database URLs, or file contents likely to contain secrets.
- Never place Git credentials, MCP API keys, authorization codes, access tokens, raw Secret values,
  session cookies, temporary upload tokens, or database passwords in source control, shell
  history, logs, prompts, or the final response.
- Report the actions performed, `appId`, pipeline or deployment identifiers, final status, tests,
  and remaining safe next steps without reproducing secret-bearing Tool input or output.