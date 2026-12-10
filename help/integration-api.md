# Integration API

DT Analyzer is the common platform of the active testing tools: it signs them in and hands them the work.
- **Tools:** GenBox, ETNA, ATAS, SPECTRE and AURA.
- **Hand-offs:** each tool reads the hand-offs meant for it, claims one, takes its files and posts back what it concluded.
- **Chains:** DT Analyzer opens the next step of the chain on its own: a forward to another tool, or an ad hoc drive test for AURA.

- **Contract:** `/api/v1/integration/openapi.json`. It is generated from the code, and a copy is kept in `docs/integration/openapi-v1.json`.
- **Reference:** `/api/v1/integration/docs`, with every call and field.
- **Version:** v1 only ever gains fields. A change that breaks a tool would be a v2.

## Clients and tokens

- **Clients:** a super-admin registers one client per tool in **Admin → Integration API**. They choose the tool, a Client ID, the workspaces it may read (none means every one) and an optional webhook address.
- **Secret:** shown once, when the client is registered or given **New Secret**. It is kept only as a hash. It is entered in the configuration of the tool.
- **Token:** the back end of the tool asks for one with OAuth 2.0 client credentials:
  - `POST /oauth/token`;
  - `grant_type=client_credentials`;
  - Client ID and secret, by HTTP Basic or in the form.
  - The token is a JWT signed with RS256, valid for 1 hour. Its claims are `sub`, `tool`, `scope` and `workspaces`.
- **Keys:** `/oauth/jwks` publishes the public keys and `/.well-known/openid-configuration` describes the issuer. The workspace nodes and the tools check tokens with them.
- **Scopes:** `integration:read` reads hand-offs, files, catalog and events. `integration:write` opens, claims and closes hand-offs and uploads files.
- **Deactivate:** a deactivated client stops at once, with the tokens it still holds.
- **Users of DT Analyzer:** signed in, they call the same API with their session. Admins and super-admins may write.

## Users signing in to the tools

DT Analyzer is the identity provider of the tools (OpenID Connect): its users sign in to a tool with their DT Analyzer account, with no password of the tool.

- **Sign-in addresses:** the client of the tool lists them in **Admin → Integration API**. DT Analyzer sends users back only to one of them.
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
  - `tools` (the tools with an active client).
- **Scopes:** `openid`, `profile` and `email`, plus `integration:read` and `integration:write` when the client has them.
- **`/oauth/userinfo`:** the same claims for an access token of a user.
- **`/oauth/logout`:** signs the user out of DT Analyzer and of every tool (their refresh tokens stop working), then returns to `post_logout_redirect_uri` when it is a sign-in address of `client_id`.
- **Deactivated account:** its tokens stop at once.

## Hand-offs

A hand-off (`schema: dta.handoff/v1`) is one piece of work for one tool.

| Field | Meaning |
|---|---|
| `id` | ULID, unique across every server. |
| `chain_id`, `parent_id` | The case it belongs to and the hand-off it continues. |
| `tool` | `genbox`, `etna`, `atas`, `spectre`, `aura` or `golden_cluster`. |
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

- **Download:** `GET /handoffs/{id}/files/{name}` redirects (302) to a link signed by the portal, valid 24 hours, which needs no token.
- **Upload:** `PUT /handoffs/{id}/files/{name}` (for example AURA's `cdrs.zip`) can be resumed.
  - `Upload-Length` gives the full size; `Upload-Offset` says where the part starts.
  - A wrong offset gets 409 with the offset to resume from.
  - The file is listed in the hand-off once complete, with its size and SHA-256.
- **Storage:** files are kept beside the workspace, in `integration/<hand-off id>/`.

## Catalog and events

- **Catalog:** `GET /catalog` lists the workspaces the caller may read, with their campaigns and operators (codes).
- **Events:** `GET /events?after=<cursor>` lists `handoff.created`, `handoff.updated` and `handoff.cancelled` of the caller's hand-offs, for tools that poll.
- **Webhooks:** a client with a webhook address gets each event as a small JSON body (`event`, `id`, `chain_id`, `tool`, `created_at`), every 5 seconds.
  - `X-DTA-Signature: sha256=<HMAC of the body with the secret of the client>`.
  - `X-DTA-Delivery`: the cursor of the event, the same in a repeat.
  - An answer other than 2xx is sent again from the same event, waiting longer each time (up to 10 minutes). Delivery is at least once.

## Rules of every call

- **Idempotency:** POST and PUT take an `Idempotency-Key`. The same key with the same request gets the first answer again; with another request, 409. Keys are kept 2 days.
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
