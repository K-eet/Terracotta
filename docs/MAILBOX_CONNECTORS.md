# Live Mailbox Connectors (Microsoft Graph & Gmail)

Terracotta reads the bundled synthetic hackathon dataset by default (`TERRACOTTA_MAILBOX_SOURCE=synthetic` or unset). No credentials are required for local development, tests, or `make eval`.

To run the agent against a real inbox instead, set `TERRACOTTA_MAILBOX_SOURCE` to `graph` (Microsoft Outlook / Exchange Online) or `gmail`. Both connectors implement the read-only `MailboxConnector` protocol (`terracotta/connectors/base.py`) and map provider responses into the existing `Mailbox` / `GraphMessage` model (`terracotta/dataset.py`).

## Start or recover without credentials

Install dependencies from the repository root with `make install`. An explicit
live source fails closed when credentials are missing or invalid; it does not
substitute synthetic data. To return to the bundled fixture, stop the current
launcher and run:

```sh
TERRACOTTA_MAILBOX_SOURCE=synthetic make dev
```

The workspace banner and `GET /api/demo` identify the source. A default
synthetic run uses no mailbox credentials. The standalone browser sample is
illustrative and is labeled separately.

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
5. Complete the OAuth 2.0 Authorization Code (with PKCE) flow against `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize` and exchange the code at `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token` for an access token and refresh token.
6. Set environment variables (never commit tokens):

```sh
export TERRACOTTA_MAILBOX_SOURCE=graph
export TERRACOTTA_OWNER_EMAIL=you@example.com
export TERRACOTTA_OWNER_ID=live_owner
export TERRACOTTA_OWNER_NAME="Your Name"
export TERRACOTTA_GRAPH_TENANT_ID=common            # or your Entra tenant ID
export TERRACOTTA_GRAPH_CLIENT_ID=<app-client-id>
export TERRACOTTA_GRAPH_REFRESH_TOKEN=<refresh-token>
# Optional for confidential clients:
export TERRACOTTA_GRAPH_CLIENT_SECRET=<client-secret>
# Optional sync window (ISO-8601 date or UTC datetime):
export TERRACOTTA_SYNC_SINCE=2026-12-01
```

For quick one-off testing with a short-lived token, you may set `TERRACOTTA_GRAPH_ACCESS_TOKEN` alone instead of `CLIENT_ID` + `REFRESH_TOKEN`.

## Gmail (Google Cloud) OAuth app setup

1. In **Google Cloud Console**, create or select a project and enable the **Gmail API** (**APIs & Services -> Library -> Gmail API**).
2. Open **Google Auth Platform** to configure **Branding**, **Audience** (**External** for personal Gmail or **Internal** for Google Workspace), and **Data Access** (add the read-only scope `https://www.googleapis.com/auth/gmail.readonly`). If using **External** in **Testing** mode, add your mailbox address under **Audience -> Test users**. Note that **External** apps in **Testing** mode issue refresh tokens that **expire after 7 days**, and `gmail.readonly` is a restricted scope requiring Google verification for production publishing.
3. Under **Google Auth Platform -> Clients -> Create client**, create a **Desktop app** (or Web application with a localhost redirect URI) OAuth client and note both the Client ID and Client Secret (Google's token endpoint requires `client_secret` on `grant_type=refresh_token` for both Desktop and Web clients).
4. Complete the OAuth 2.0 Authorization Code flow with `access_type=offline` and `prompt=consent` against `https://accounts.google.com/o/oauth2/v2/auth` and exchange the code at `https://oauth2.googleapis.com/token` for an access token and refresh token.
5. Set environment variables (never commit tokens):

```sh
export TERRACOTTA_MAILBOX_SOURCE=gmail
export TERRACOTTA_OWNER_EMAIL=you@example.com
export TERRACOTTA_OWNER_ID=live_owner
export TERRACOTTA_OWNER_NAME="Your Name"
export TERRACOTTA_GMAIL_CLIENT_ID=<oauth-client-id>
export TERRACOTTA_GMAIL_CLIENT_SECRET=<oauth-client-secret>
export TERRACOTTA_GMAIL_REFRESH_TOKEN=<refresh-token>
# Optional sync window (ISO-8601 date or UTC datetime):
export TERRACOTTA_SYNC_SINCE=2026-12-01
```

As with Graph, `TERRACOTTA_GMAIL_ACCESS_TOKEN` can be used alone for a short-lived token without refresh.

## Optional CRM and signal enrichment

When running live, `crm_export.json` and `signals.json` default to empty exports. To pair a live inbox with local CRM/signal files, set `TERRACOTTA_DATA_DIR=/path/to/dir` containing `crm_export.json` and/or `signals.json`.

## What has NOT been verified against a real mailbox

All connector tests currently run against faked HTTP responses (`httpx.MockTransport`). None of the following have been verified against a live Microsoft Graph or Gmail account yet:

- Live OAuth 2.0 consent, PKCE/authorization-code exchange, and token refresh/rotation against Microsoft Entra ID and Google OAuth endpoints.
- Live Microsoft Graph `/me/mailFolders/inbox/messages` and `/me/mailFolders/sentitems/messages` pagination (`@odata.nextLink`), `$filter`, and real Exchange Online payloads (including inline images, Windows timezone names such as `GMT Standard Time`, shared mailboxes, and Graph throttling headers).
- Live Gmail `users/me/messages` query filtering (`after:`), `nextPageToken` pagination, rate-limit behavior, and complex real-world MIME trees (forwarded digests, S/MIME, calendar `.ics` invites, and bounced DSN messages).
- Agent classification accuracy on real-world email phrasing outside the synthetic Claret Capital benchmark (which remains 40/40 dev and 60/60 held-out).
- Multi-user authentication, session-bound owner scoping, and persistent incremental sync (the API currently loads the mailbox once via `get_dataset()` on startup).
