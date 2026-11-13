---
name: email
description: Send transactional email, including multiple file attachments, from a VibeHub miniapp through the Hub mail relay. Use when a server-backed miniapp needs to notify active Hub users, call MINIAPP_MAIL_API_URL with JSON or multipart/form-data, handle Idempotency-Key or asynchronous delivery status, or avoid exposing SMTP credentials.
---

# VibeHub Email Relay

Send miniapp email through the Hub relay. Do not configure SMTP in a miniapp and do not ask a
miniapp developer for Hub-side `MAIL_` values. SMTP provisioning and remediation are Hub
administrator tasks.

## Runtime Contract

Hub injects these variables into web-app runtimes:

| Variable | Meaning |
|---|---|
| `MINIAPP_MAIL_API_URL` | App-specific Hub endpoint used to queue mail. |
| `MINIAPP_MAIL_TOKEN` | App-specific Bearer token. Keep it in server-side code only. |

Never expose `MINIAPP_MAIL_TOKEN` through 브라우저 JavaScript, HTML, API responses, logs, error
pages, or source control. A static React-only miniapp cannot safely use this capability; add a
backend before sending email.

## Queue Email Without Attachments

Send JSON from the miniapp backend with a unique, stable `Idempotency-Key` for the business
event. Recipients must be active, approved Hub users. One request accepts at most 20 unique
recipients and is subject to the app's hourly recipient limit.

```http
POST ${MINIAPP_MAIL_API_URL}
Authorization: Bearer ${MINIAPP_MAIL_TOKEN}
Idempotency-Key: order-123-approved
Content-Type: application/json

{
  "to": ["user@example.com"],
  "subject": "승인 완료",
  "text": "요청이 승인되었습니다.",
  "html": "<p>요청이 <strong>승인</strong>되었습니다.</p>"
}
```

`text` is required. `html` is optional and sanitized by Hub. Do not send CC, BCC, custom From, or
external recipients.

### Python

```python
import os
import httpx

response = httpx.post(
    os.environ["MINIAPP_MAIL_API_URL"],
    headers={
        "Authorization": f"Bearer {os.environ['MINIAPP_MAIL_TOKEN']}",
        "Idempotency-Key": "order-123-approved",
    },
    json={
        "to": ["user@example.com"],
        "subject": "승인 완료",
        "text": "요청이 승인되었습니다.",
    },
    timeout=10,
)
response.raise_for_status()
dispatch = response.json()["dispatch"]
```

### Server-side JavaScript

```javascript
const response = await fetch(process.env.MINIAPP_MAIL_API_URL, {
  method: "POST",
  headers: {
    Authorization: `Bearer ${process.env.MINIAPP_MAIL_TOKEN}`,
    "Idempotency-Key": "order-123-approved",
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    to: ["user@example.com"],
    subject: "승인 완료",
    text: "요청이 승인되었습니다.",
  }),
});
if (!response.ok) throw new Error(`Hub mail request failed: ${response.status}`);
const { dispatch } = await response.json();
```

## Queue Email With Attachments

Send `multipart/form-data` when attaching files. Repeat `to` for every recipient and
`attachments` for every file. Send exactly one `subject` and `text`, and at most one `html`.
Do not set the `Content-Type` header yourself; the HTTP client must add the multipart boundary.

Hub defaults to 5 attachments, 5 MiB per file, and 10 MiB total raw attachment bytes. A Hub
administrator can change these limits. File extensions and MIME types are not restricted, but the
filename and MIME syntax must be valid. Keep file order stable when retrying the same
`Idempotency-Key`.

### Python

```python
import os
from contextlib import ExitStack
from pathlib import Path

import httpx

paths = [Path("report.pdf"), Path("results.csv")]
with ExitStack() as stack:
    files = [
        (
            "attachments",
            (path.name, stack.enter_context(path.open("rb")), "application/octet-stream"),
        )
        for path in paths
    ]
    response = httpx.post(
        os.environ["MINIAPP_MAIL_API_URL"],
        headers={
            "Authorization": f"Bearer {os.environ['MINIAPP_MAIL_TOKEN']}",
            "Idempotency-Key": "order-123-approved",
        },
        data={
            "to": ["user@example.com", "reviewer@example.com"],
            "subject": "승인 자료",
            "text": "승인 자료를 첨부합니다.",
        },
        files=files,
        timeout=30,
    )
response.raise_for_status()
dispatch = response.json()["dispatch"]
```

### Server-side JavaScript

```javascript
import { readFile } from "node:fs/promises";
import { basename } from "node:path";

const form = new FormData();
form.append("to", "user@example.com");
form.append("to", "reviewer@example.com");
form.append("subject", "승인 자료");
form.append("text", "승인 자료를 첨부합니다.");
for (const path of ["report.pdf", "results.csv"]) {
  const bytes = new Uint8Array(await readFile(path));
  form.append("attachments", new Blob([bytes]), basename(path));
}

const response = await fetch(process.env.MINIAPP_MAIL_API_URL, {
  method: "POST",
  headers: {
    Authorization: `Bearer ${process.env.MINIAPP_MAIL_TOKEN}`,
    "Idempotency-Key": "order-123-approved",
  },
  body: form,
});
if (!response.ok) throw new Error(`Hub mail request failed: ${response.status}`);
const { dispatch } = await response.json();
```

## Delivery Status

The queue endpoint returns `202` with `dispatch.id`. Read aggregate status without recipient
details:

```http
GET ${MINIAPP_MAIL_API_URL}/${dispatchId}
Authorization: Bearer ${MINIAPP_MAIL_TOKEN}
```

Statuses are `QUEUED`, `PROCESSING`, `SENT`, `PARTIAL`, `FAILED`, or `EXPIRED`. Treat the initial
`202` as accepted, not delivered.

## Error Handling

- `400`: Fix recipients or content. Do not retry unchanged input.
- `401`: The app token is missing or rotated. This is a Hub operator/admin remediation followed
  by redeploying the app or copying the local `.env` block again.
- `409`: The same `Idempotency-Key` was reused with different content. Generate the key from one
  stable business event and keep its payload stable.
- `413 MAIL_ATTACHMENT_TOO_LARGE`: Reduce the attachment count or raw byte size. Ask a Hub
  administrator about the configured limits when necessary.
- `429`: Respect `Retry-After`; do not loop aggressively.
- `503 MAIL_UNAVAILABLE`: SMTP is not ready in Hub. Report the failure to a Hub administrator.

Log only the dispatch id, app id, recipient and attachment counts, status, safe error code, and
HTTP status. Never log the token, message body, attachment names or contents, authorization
header, SMTP values, or raw session cookies.