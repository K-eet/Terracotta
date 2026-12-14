# Live Mailbox Connectors (Microsoft Graph & Gmail)

Terracotta reads the bundled synthetic hackathon dataset by default (`TERRACOTTA_MAILBOX_SOURCE=synthetic` or unset). No credentials are required for local development, tests, or `make eval`.

To run the agent against a real inbox instead, set `TERRACOTTA_MAILBOX_SOURCE` to `graph` (Microsoft Outlook / Exchange Online) or `gmail`. Both connectors implement the read-only `MailboxConnector` protocol (`terracotta/connectors/base.py`) and map provider responses into the existing `Mailbox` / `GraphMessage` model (`terracotta/dataset.py`).

## Smoke-test without provider credentials

From the repository root, after `make install`, start with the synthetic mailbox.
These commands do not contact Graph or Gmail:

```sh
TERRACOTTA_MAILBOX_SOURCE=synthetic make dev
```

In a second terminal, check readiness and define a source check you can reuse
after switching providers:

```sh
curl --fail --silent --show-error http://127.0.0.1:8000/api/health
check_source() {
  curl --fail --silent --show-error http://127.0.0.1:8000/api/demo |
    python3 -c '
import json
import sys

actual = json.load(sys.stdin).get("source")
expected = sys.argv[1]
if actual != expected:
    sys.exit(f"Expected source {expected!r}, got {actual!r}")
print(f"source: {actual}")
' "$1"
}
check_source synthetic
```

Expect `{"status":"ok"}` and `source: synthetic`. The bundled fixture contains
250 conversations, but a count does not establish which source is running.
The UI opens at http://127.0.0.1:3000. Stop the launcher with Ctrl+C before changing sources.

## Read-only guarantees

- `ReadOnlyHttpClient` (`terracotta/connectors/http.py`) only exposes `get_json()` (HTTP `GET`). It cannot send mail, create drafts, or modify labels/folders.
- Provider scopes are strictly read-only:
  - Microsoft Graph: `Mail.Read` (+ `offline_access` for refresh tokens). Never request `Mail.Send` or `Mail.ReadWrite`.
  - Gmail: `https://www.googleapis.com/auth/gmail.readonly`. Never request `gmail.send` or `gmail.modify`.
- Draft approval in the Terracotta UI remains simulated locally; no outbound email is sent.

## Thread identity

| Provider | Raw conversation key | Terracotta identity key | Public URL / API ID |
| --- | --- | --- | --- |
| Synthetic / Microsoft Graph | `conversationId` | `(owner_id, conversationId)` | Bare `conversationId`, or `~{base64url(owner_id)}.{base64url(conversationId)}` when the ID starts with `~` or appears in more than one mailbox |
| Gmail | `threadId` | `(owner_id, threadId)` | Bare `threadId`, or `~{base64url(owner_id)}.{base64url(threadId)}` under the same collision / `~`-prefix rule |

Gmail's `threadId` is mapped into `GraphMessage.conversationId` so `Dataset.thread_ids_by_mailbox()`, the deterministic agent, and the API handle both providers with one identity rule. Neither tenant nor provider is part of the key; Terracotta assumes one provider per deployment.

## Microsoft Graph (Outlook) OAuth app setup

1. In the **Microsoft Entra admin center**, open **App registrations** and click **New registration**.
2. Name the app (for example, `Terracotta Local Read-Only`), choose the supported account type for your tenant (single-tenant for a work mailbox, or multitenant + personal accounts if needed), and set a Redirect URI (for example, `http://localhost:8400/callback` for a local OAuth helper).
3. Under **API permissions -> Add a permission -> Microsoft Graph -> Delegated permissions**, add:
   - `Mail.Read`
   - `offline_access`
   Do **not** add `Mail.Send` or `Mail.ReadWrite`. Grant admin consent if your tenant requires it.
4. For a desktop/CLI Authorization Code + PKCE client (no client secret needed), register a redirect URI under **Authentication -> Add a platform -> Mobile and desktop applications**. For a confidential web client instead, create a client secret under **Certificates & secrets**.
5. Follow Microsoft's [authorization-code flow with PKCE](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) to obtain a refresh token with the delegated scopes above. Terracotta does not perform that initial browser consent flow for you.
6. In a dedicated local shell, replace the quoted placeholders and set these variables. Never commit tokens or paste them in tickets or logs:

```sh
export TERRACOTTA_MAILBOX_SOURCE=graph
export TERRACOTTA_OWNER_EMAIL=you@example.com
export TERRACOTTA_OWNER_ID=live_owner
export TERRACOTTA_OWNER_NAME="Your Name"
export TERRACOTTA_GRAPH_TENANT_ID=common            # or your Entra tenant ID
export TERRACOTTA_GRAPH_CLIENT_ID='<app-client-id>'
export TERRACOTTA_GRAPH_REFRESH_TOKEN='<refresh-token>'
# Optional for confidential clients:
# export TERRACOTTA_GRAPH_CLIENT_SECRET='<client-secret>'
# Optional sync window (ISO-8601 date or UTC datetime):
export TERRACOTTA_SYNC_SINCE=2026-12-01
```

For quick one-off testing with a short-lived token, you may set `TERRACOTTA_GRAPH_ACCESS_TOKEN` alone instead of `CLIENT_ID` + `REFRESH_TOKEN`.

## Gmail (Google Cloud) OAuth app setup

1. In **Google Cloud Console**, create or select a project and enable the **Gmail API** (**APIs & Services -> Library -> Gmail API**).
2. Open **Google Auth Platform** to configure **Branding**, **Audience** (**External** for personal Gmail or **Internal** for Google Workspace), and **Data Access** (add the read-only scope `https://www.googleapis.com/auth/gmail.readonly`). If using **External** in **Testing** mode, add your mailbox address under **Audience -> Test users**. Note that **External** apps in **Testing** mode issue refresh tokens that **expire after 7 days**, and `gmail.readonly` is a restricted scope requiring Google verification for production publishing.
3. Under **Google Auth Platform -> Clients -> Create client**, create a **Desktop app** (or Web application with a localhost redirect URI) OAuth client and note both the Client ID and Client Secret (Google's token endpoint requires `client_secret` on `grant_type=refresh_token` for both Desktop and Web clients).
4. Follow Google's [desktop app flow](https://developers.google.com/identity/protocols/oauth2/native-app) or [web server flow](https://developers.google.com/identity/protocols/oauth2/web-server). Request offline access (`access_type=offline`) and consent (`prompt=consent`) to obtain a refresh token for the read-only scope above.
5. In a dedicated local shell, replace the quoted placeholders and set these variables. Never commit tokens or paste them in tickets or logs:

```sh
export TERRACOTTA_MAILBOX_SOURCE=gmail
export TERRACOTTA_OWNER_EMAIL=you@example.com
export TERRACOTTA_OWNER_ID=live_owner
export TERRACOTTA_OWNER_NAME="Your Name"
export TERRACOTTA_GMAIL_CLIENT_ID='<oauth-client-id>'
export TERRACOTTA_GMAIL_CLIENT_SECRET='<oauth-client-secret>'
export TERRACOTTA_GMAIL_REFRESH_TOKEN='<refresh-token>'
# Optional sync window (ISO-8601 date or UTC datetime):
export TERRACOTTA_SYNC_SINCE=2026-12-01
```

As with Graph, `TERRACOTTA_GMAIL_ACCESS_TOKEN` can be used alone for a short-lived token without refresh.

## Launch the selected connector and return to synthetic

From the repository root, in the shell where you set the provider variables:

```sh
make dev
```

Repeat the readiness request in the second terminal, then run
`check_source graph` or `check_source gmail` to require the source you selected.
Do not share mailbox contents. If the connector is misconfigured, the launcher
reports the readiness failure instead of silently switching to synthetic data.

`make dev` waits for `/api/health` before it starts the web app. Running ASGI
directly does not perform the launcher preflight: the server can answer
`/openapi.json` before the first data-dependent request triggers mailbox loading.
Successful loads are cached per API process; restart after changing settings.

To return to the bundled data, stop the launcher with Ctrl+C, close the shell
with provider credentials, and run from the repository root in a fresh shell:

```sh
TERRACOTTA_MAILBOX_SOURCE=synthetic make dev
```

In the second terminal, repeat the readiness request and run `check_source synthetic`.
The workspace banner also identifies the source.

For the frontend-only sample, run `make install` from the repository root and
stop `make dev` or any existing Next.js dev server for this checkout first:

```sh
NEXT_PUBLIC_TERRACOTTA_DEMO=1 npm --prefix web run dev
```

## Optional CRM and signal enrichment

When running live, `crm_export.json` and `signals.json` default to empty exports. To pair a live inbox with local CRM/signal files, set `TERRACOTTA_DATA_DIR=/path/to/dir` containing `crm_export.json` and/or `signals.json`.

## What has NOT been verified against a real mailbox

All connector tests currently run against faked HTTP responses (`httpx.MockTransport`). None of the following have been verified against a live Microsoft Graph or Gmail account yet:

- Live OAuth 2.0 consent, PKCE/authorization-code exchange, and token refresh/rotation against Microsoft Entra ID and Google OAuth endpoints.
- Live Microsoft Graph `/me/mailFolders/inbox/messages` and `/me/mailFolders/sentitems/messages` pagination (`@odata.nextLink`), `$filter`, and real Exchange Online payloads (including inline images, Windows timezone names such as `GMT Standard Time`, shared mailboxes, and Graph throttling headers).
- Live Gmail `users/me/messages` query filtering (`after:`), `nextPageToken` pagination, rate-limit behavior, and complex real-world MIME trees (forwarded digests, S/MIME, calendar `.ics` invites, and bounced DSN messages).
- Agent classification accuracy on real-world email phrasing outside the synthetic Claret Capital benchmark (which remains 40/40 dev and 60/60 held-out).
- Multi-user authentication, session-bound owner scoping, and persistent incremental sync.
