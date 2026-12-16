# Integration with Ericsson Active Test Suite

DT Analyzer is the common platform of the active testing tools: it signs them in and hands them the work.
- **Tools:** GenBox, ETNA, ATAS, SPECTRE and AURA.
- **Hand-offs:** each tool reads the hand-offs meant for it, claims one, takes its files and posts back what it concluded.
- **Chains:** DT Analyzer opens the next step of the chain on its own: a forward to another tool, or an ad hoc drive test for AURA.
- **Interconnection map:** [Active Testing Tools Integration](/documents/reports/active-testing-integration), below this chapter in Help Navigation: the pipeline of the tools, every call between them and DT Analyzer step by step, what each owner reads, sends and exposes, and an explorer of the calls with examples.
- **Integration API v1:** the contract every tool uses, described in this chapter.

<span class="api-reference-links"><a class="api-reference-link" href="/api/v1/integration/docs" target="_blank" rel="noopener">Interactive API Reference (Swagger UI)</a> <a class="api-reference-link secondary" href="/api/v1/integration/redoc" target="_blank" rel="noopener">API Reference (ReDoc)</a> <a class="api-reference-link secondary" href="/api/v1/integration/openapi.json" target="_blank" rel="noopener">openapi.json</a></span>

- **Contract:** `/api/v1/integration/openapi.json`. It is generated from the code, and a copy is kept in `docs/integration/openapi-v1.json`.
- **Reference:** `/api/v1/integration/docs` (try the calls with **Authorize**) and `/api/v1/integration/redoc`. Every call, field, error and webhook is there, with examples.
- **Version:** v1 only ever gains fields. A change that breaks a tool would be a v2.
- **Guides per tool:** one for each tool, for its product owner: see [Integration guides per tool](#integration-guides-per-tool).
- **Workspaces on the server of their customer:** each [server](super-admin.md#servers-of-the-customers) runs this API for its own workspaces. `GET /catalog` of the portal names them with their server (`api_url`): call it there with the same token. Sign-in is always of the portal.
- **Customers:** a tool sees only what is of its own customer (see [Workspace / Customer Servers](super-admin.md#workspace-customer-servers)).

## Integration guides per tool

One guide for each tool, for its product owner and developers. Each covers:
- **Reads and sends:** what the tool reads from DT Analyzer and what it sends back (its verdicts).
- **Its files:** the fields of the files of its hand-offs.
- **What it exposes:** its webhook, sign-in return, case address and sign-out notification.
- **Example and open points:** a worked example with `curl`, and the points to agree with its owner.

| Tool | What it does with DT Analyzer | Guide |
|---|---|---|
| GenBox | Analyses the non-qualified calls and closes each with a root cause, a forward to ETNA or a request for a new drive test. | [GenBox Integration Guide](integration-guides/genbox.md) |
| ETNA | Looks for the end-to-end cause of tests with their core network fields, from DT Analyzer or forwarded by GenBox. | [ETNA Integration Guide](integration-guides/etna.md) |
| ATAS | Finds the RAN cause of the GAPs of the scoring and hands it to Golden Cluster. | [ATAS Integration Guide](integration-guides/atas.md) |
| SPECTRE | Slot-level RAN analysis of the cases of ATAS; signs its users in with DT Analyzer. | [SPECTRE Integration Guide](integration-guides/spectre.md) |
| AURA | Runs the ad hoc drive tests DT Analyzer asks for and uploads their CDRs. | [AURA Integration Guide](integration-guides/aura.md) |

> [!NOTE]
> **Drafts to agree with each owner.** The calls, envelope and security are those of the live contract, which can be tried in the [Interactive API Reference](/api/v1/integration/docs). The files each guide proposes are not produced yet: they come with the **Send to <tool>** actions of DT Analyzer, once agreed. The guides are also listed in Help Navigation, below this chapter.

## Clients and tokens

- **Clients:** a super-admin registers one client per tool in **Super Admin → Integration API**. They choose:
  - the tool and a Client ID;
  - its customer, which is a workspace: it reads and is told only of what is of that workspace (see [Workspace / Customer Servers](super-admin.md#workspace-customer-servers));
  - optional addresses: webhook, case, sign-in and sign-out notification (see [What each tool exposes](#what-each-tool-exposes)).
- **Secrets:** shown once, when the client is registered or given **New Secret**, and entered in the configuration of the tool.
  - The client secret signs the tool in. It is kept only as a hash.
  - The webhook secret checks the signature of its webhooks. It is kept encrypted.
- **Token:** the back end of the tool asks for one with OAuth 2.0 client credentials:
  - `POST /oauth/token`;
  - `grant_type=client_credentials`;
  - Client ID and secret, by HTTP Basic or in the form.
  - The token is a JWT signed with RS256, valid for 1 hour. Its claims are `sub`, `tool`, `scope`, `workspaces` and `customer` (the identity of its workspace, which stays the same when it is renamed).
- **Keys:** `/oauth/jwks` publishes the public keys and `/.well-known/openid-configuration` describes the issuer. The workspace nodes and the tools check tokens with them.
- **Scopes:** `integration:read` reads hand-offs, files, catalog and events. `integration:write` opens, claims and closes hand-offs and uploads files.
- **Deactivate:** a deactivated client stops at once, with the tokens it still holds.
- **Users of DT Analyzer:** signed in, they call the same API with their session. Admins and super-admins may write.

## Users signing in to the tools

DT Analyzer is the identity provider of the tools (OpenID Connect): its users sign in to a tool with their DT Analyzer account, with no password of the tool.

- **Sign-in addresses:** the client of the tool lists them in **Super Admin → Integration API**. DT Analyzer sends users back only to one of them.
- **Flow:** authorization code with PKCE (S256 only):
  1. The tool sends the browser to `/oauth/authorize` with `response_type=code`, `client_id`, `redirect_uri`, `scope`, `state`, `code_challenge`, `code_challenge_method=S256` and optionally `nonce`.
  2. A user not yet signed in goes through the login page of DT Analyzer and comes back. There is no consent page: the clients are registered by super-admins.
  3. The browser returns to the sign-in address with `code` and `state`.
  4. The back end of the tool exchanges the code at `/oauth/token` (`grant_type=authorization_code`, `code_verifier`, `redirect_uri`, with its Client ID and secret). The code works once, within 60 seconds.
- **Tokens:**
  - **Access token** (1 hour), for the API in the name of the user. It sees the hand-offs of the tool and the workspaces of the user (and of the client).
  - **ID token** (`aud` = Client ID, with the `nonce`).
  - **Refresh token** (30 days): `grant_type=refresh_token` gives new tokens once and a new refresh token.
- **Claims:**
  - `sub` and `preferred_username` (the username);
  - `name`, `email`, `dta_role`;
  - `workspaces` (those the user may open);
  - `tools`: the tools the user may enter, `tool_roles`: its role in each tool that has roles, and `tool_role`: its role in the tool of the token (see [Access per tool](super-admin.md#access-per-tool)).
- **Access per tool:** a user who does not have the tool is not sent back to it: DT Analyzer shows a page that says so and offers to ask for it; a renewal is refused once the tool is taken away (`invalid_grant`). The login page names the tool that sent the user.
- **Scopes:** `openid`, `profile` and `email`, plus `integration:read` and `integration:write` when the client has them.
- **`/oauth/userinfo`:** the same claims for an access token of a user.
- **`/oauth/logout`:** signs the user out of DT Analyzer and of every tool (their refresh tokens stop working, and each tool with a sign-out notification address is told), then returns to `post_logout_redirect_uri` when it is a sign-in address of `client_id`.
- **Deactivated account:** its tokens stop at once.

## Hand-offs

A hand-off (`schema: dta.handoff/v1`) is one piece of work for one tool.

| Field | Meaning |
|---|---|
| `id` | ULID, unique across every server. |
| `chain_id`, `parent_id` | The case it belongs to and the hand-off it continues. |
| `tool` | `genbox`, `etna`, `atas`, `spectre` or `aura`. |
| `kind` | `analysis`, or `adhoc_test` (a drive test for AURA). |
| `problem_type` | What the case is about, for example `non_qualifier` or `suspected_e2e`. |
| `status` | `ready` → `claimed` → `done`, or `cancelled`. |
| `scope` | `workspace`, and optionally `campaign`, `nr_mode`, `operator` (its code), `region` and `period`. |
| `files` | Each with `name`, `direction` (`in` to the tool, `out` from it), `size`, `sha256` and, once there, `url`. |
| `outcome` | What the tool concluded (below). |
| `expires_at` | A hand-off still `ready` after 14 days is cancelled (reason `expired`). |

**Calls:**
- `GET /api/v1/integration/handoffs?status=ready`: the queue of the tool, oldest first, paged with `cursor`.
- `POST /handoffs`: open one (DT Analyzer, or a tool with `integration:write`).
- `GET /handoffs/{id}`: its envelope.
- `POST /handoffs/{id}/claim`: take it. A second claim gets 409. `analyst` names the person when a back end claims it.
- `POST /handoffs/{id}/outcome`: close the tool's part.

**Outcome:** its `verdict` is one of:
- `rca_defined`: root cause found, given in `root_cause` (`domain`, `category`, `cause`).
- `forward`: DT Analyzer opens the child hand-off for `forward_to` (same chain), with the `problem_type` given.
- `inconclusive`: with `request_adhoc` (`services`, `operators`, `area_file`, `repeat_tests`), DT Analyzer opens an ad hoc test for AURA.
- `completed`: the work is done (AURA after its test).

The answer gives `child_id` when a child was opened.

## Files

- **Download:** `GET /handoffs/{id}/files/{name}` redirects (302) to a link signed by the server that has the workspace, valid 24 hours, which needs no token.
- **Upload:** `PUT /handoffs/{id}/files/{name}` (for example AURA's `cdrs.zip`) can be resumed.
  - `Upload-Length` gives the full size; `Upload-Offset` says where the part starts.
  - A wrong offset gets 409 with the offset to resume from.
  - The file is listed in the hand-off once complete, with its size and SHA-256.
- **Storage:** files are kept beside the workspace, in `integration/<hand-off id>/`.

## Catalog and events

- **Catalog:** `GET /catalog` lists the workspaces the caller may read, with their campaigns and operators (codes).
- **Events:** `GET /events?after=<cursor>` lists `handoff.created`, `handoff.updated` and `handoff.cancelled` of the caller's hand-offs, for tools that poll.
- **Webhooks:** a client with a webhook address gets each event as a small JSON body (`event`, `id`, `chain_id`, `tool`, `created_at`), every 5 seconds, signed (see [What each tool exposes](#what-each-tool-exposes)).
  - An answer other than 2xx within 10 seconds is sent again from the same event, waiting longer each time (at most 10 minutes apart) until delivered. Delivery is at least once.

## What each tool exposes

A tool signs in at the portal, calls the server that has each workspace (the portal, or the one its `api_url` names), and exposes up to four addresses, registered with its client.

**Webhook** (optional; `POST`, the Webhook Address):
- **Headers:**
  - `X-DTA-Event`: `handoff.created`, `handoff.updated` or `handoff.cancelled`.
  - `X-DTA-Delivery`: the id of the delivery, the same in a repeat. It recognises duplicates: the cursor of the event from the portal, `<node>:<cursor>` from the server of a customer. Do not use it as the `after` of `GET /events`.
  - `X-DTA-Timestamp`: Unix seconds.
  - `X-DTA-Signature`: `sha256=<hex>`, the HMAC-SHA256 of `<X-DTA-Timestamp>.<raw body>` with the webhook secret.
- **Check:** compare the signature in constant time and refuse a timestamp more than 5 minutes away, so a captured request cannot be sent again later.
- **Answer:** any 2xx within 10 seconds, then read the hand-off with `GET /handoffs/{id}`.

```python
import hashlib, hmac, time

def is_from_dt_analyzer(headers: dict, body: bytes, webhook_secret: str) -> bool:
    timestamp = headers.get('X-DTA-Timestamp', '')
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > 300:
        return False
    expected = 'sha256=' + hmac.new(webhook_secret.encode(), timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, headers.get('X-DTA-Signature', ''))
```

**Sign-in return** (for users; `GET`, each Sign-in Address, exact per environment):
- **Arrival:** DT Analyzer sends the browser back with `code` and `state`.
- **Exchange:** the back end exchanges the code at `/oauth/token` with its `code_verifier`.
- **ID token checks:**
  - verify it with `/oauth/jwks`;
  - `iss` is the portal and `aud` is the Client ID;
  - `exp` and `nonce` are valid.
- **The account:** create or update the user of the tool from the claims (`sub`, `name`, `email`, `dta_role`, `workspaces`).

**Sign-out notification** (optional; `POST`, the Sign-out Notification Address):
- **When:** a user signs out through `/oauth/logout`, or is deactivated or deleted in Super Admin.
- **Form:** DT Analyzer posts `logout_token=<JWT>` as a form.
- **Checks:**
  - verify it with `/oauth/jwks`;
  - `aud` is the Client ID;
  - it has the event `http://schemas.openid.net/event/backchannel-logout`.
- **Then:** end every session of the user `sub` and answer 200.

**Case address** (optional; the Case Address, with `{handoff_id}`, for example `https://tool.example.com/cases/{handoff_id}`):
- **Use:** each hand-off of the tool gives it filled in as `case_url`, which DT Analyzer shows as **Open in <tool>**.
- **No session yet:** the tool signs the user in with DT Analyzer and comes back to the case.
- **Errors:** 403 with a clear message for a user without access, and 404 for an unknown id.

## Rules of every call

- **Idempotency:** POST takes an `Idempotency-Key`. The same key with the same request gets the first answer again; with another request, 409. Keys are kept 2 days. A PUT of a file is safe to repeat through `Upload-Offset`.
- **Errors:** RFC 9457 problems (`application/problem+json` with `title`, `status`, `detail`).
- **Limits:** 600 calls a minute per caller. Above that, 429 with `Retry-After`.
- **App Events:** every call that changes something, every token issued and every webhook that fails is recorded, never with a secret.

## Database

The tables live in the control database of the application (PostgreSQL when the control state was moved there). They show in Database Management:

| Table | What it holds |
|---|---|
| Integration Hand-offs | The hand-offs and their outcomes. |
| Integration Events | The events the tools poll and the webhooks send. |
| Integration Clients | The clients, their secret as a hash and their webhook secret encrypted. |
| Integration Idempotency Keys | The answers kept for each key (2 days). |
| Integration Signing Keys | The keys of the tokens, the private one encrypted with the key of the server. |
| Integration Authorization Codes | The codes of the users signing in to a tool, as hashes (60 seconds, once). |
| Integration Refresh Tokens | The refresh tokens of the users, as hashes (30 days, once each). |

The clients and keys belong to their server. They travel in its backups, not in transfers to another server.
