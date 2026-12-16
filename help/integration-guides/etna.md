# ETNA: integration with DT Analyzer

> [!NOTE]
> **Draft to agree with the owner of ETNA.** The calls, envelope and security are those of the live contract; the files of its hand-offs are proposals, not produced yet. Back to [Integration with Ericsson Active Test Suite](../integration-api.md#integration-guides-per-tool) · [Interactive API Reference](/api/v1/integration/docs) · [ReDoc](/api/v1/integration/redoc).

**Contract:** Integration API v1 (`/api/v1/integration/openapi.json`, reference at `/api/v1/integration/docs`).

- **ETNA:** end-to-end (E2E) analysis.
- **Role in the pipeline:** ETNA receives tests with their core network fields, from DT Analyzer or forwarded by GenBox, and looks for the end-to-end cause.
- **Its work comes from:** **NQ Calls** and **E2E Analysis** (Send to ETNA), or a GenBox forward.

## Your client

- **Connected by** a super-admin of DT Analyzer in **Super Admin → Integration API → Connect A Tool**, once per customer: tool `etna`, its Workspace / Customer, Connection ID (your Client ID), webhook address, sign-in addresses, case address (`…/{handoff_id}`) and back-channel logout address.
- **Secrets:** the client secret and the webhook secret are shown **once**, at registration and at **New Secret**. Keep them in the configuration of ETNA.
- **Token for the back end:** `POST /oauth/token` with `grant_type=client_credentials`, Client ID and secret (HTTP Basic or form). The answer is an RS256 JWT valid 1 hour, with the scopes `integration:read` and `integration:write`.
- **Base:** every call goes to the DT Analyzer portal, under `/api/v1/integration`. ETNA never calls a workspace node.

## Sign-in of your users

- ETNA signs its users in with DT Analyzer (OpenID Connect, authorization code with PKCE): see [What each tool exposes](../integration-api.md#what-each-tool-exposes) in the Integration with Ericsson Active Test Suite chapter.
- The ID token says who the user is and, in the `tools` claim, the tools they may use; `tool_role` is their role in yours. `customer` identifies the customer and never changes; `customer_name` is its name.

## What ETNA reads

- `GET /handoffs?status=ready`: its queue, oldest first, paged with `cursor` (only the hand-offs for `etna`).
- `GET /handoffs/{id}`: the envelope (`scope`, `problem_type`, `files`, `case_url`, `expires_at`).
- `GET /handoffs/{id}/files/tests.parquet`: 302 to a signed link valid 24 hours.
- `GET /handoffs/{id}/files/tma_fields.parquet`: 302 to a signed link valid 24 hours.
- `GET /handoffs/{id}/files/so_throughput.parquet`: 302 to a signed link valid 24 hours.
- `GET /catalog`: the workspaces it may read, with their campaigns and operator codes (`regions` and `clusters` are in the model, still empty).

## What ETNA sends

- `POST /handoffs/{id}/claim` (`Idempotency-Key`), with `analyst` when the back end claims it for a person. A second claim gets 409.
- `POST /handoffs/{id}/outcome` (`Idempotency-Key`), its `verdict`:
  - `rca_defined`: end-to-end cause found, in `root_cause`.
  - `forward`: `forward_to: "atas"` for a RAN investigation.
  - `inconclusive`: with `request_adhoc` (`services`, `operators`, `area_file`, `repeat_tests`): DT Analyzer opens the AURA hand-off.

## The files it reads

| File | Fields |
|---|---|
| `tests.parquet` | One row per test: `JOIN_ID`, Campaign, Operator (code), test start and end, service; `Source_IP` and IMSI only if agreed with the owner. |
| `tma_fields.parquet` | `JOIN_ID` and the `TMA_PCG_` (match, initial RTT, retransmissions, nodes), `TMA_AMF_` and `TMA_SMF_` (events, failures and their causes, state at the end of the test) fields. |
| `so_throughput.parquet` | When the tests were enriched with Smart Orchestrator: `JOIN_ID`, second, carrier, DL/UL throughput and radio KPIs. |

## What ETNA exposes

- **Sign-in return** (`/callback`, registered as a sign-in address): checks `state`, exchanges the code with the PKCE verifier and validates the ID token (keys at `/oauth/jwks`, `iss`, `aud` = your Client ID, `exp`, `nonce`).
- **Webhook receiver** (the webhook address): `handoff.created`, `handoff.updated`, `handoff.cancelled`.
  - Verify `X-DTA-Signature` = HMAC-SHA256 with the webhook secret over `<X-DTA-Timestamp>.<raw body>`, in constant time; refuse a timestamp older than 5 minutes.
  - Answer 2xx within 10 seconds, then GET the hand-off. Any other answer is sent again, at most 10 minutes apart, until delivered.
  - The same `X-DTA-Delivery` may arrive twice: ignore one already handled.
  - Without a webhook address, poll `GET /events?after=<cursor>`.
- **Case address** (`…/cases/{handoff_id}`): opens the case of a hand-off; DT Analyzer shows it as **Open in ETNA**. Without a session, sign the user in and come back; 403 when they have no access, 404 for an unknown id.
- **Sign-out notification** (back-channel logout address): DT Analyzer sends a `logout_token` when the user signs out or is deactivated or deleted; end their sessions.

## Worked example

```bash
# 1. Token for the back end
TOKEN=$(curl -s -u "$CLIENT_ID:$CLIENT_SECRET" -d grant_type=client_credentials \
  https://dt-analyzer.example/oauth/token | jq -r .access_token)
API=https://dt-analyzer.example/api/v1/integration

# 2. The queue, then one hand-off
curl -s -H "Authorization: Bearer $TOKEN" "$API/handoffs?status=ready"
curl -s -H "Authorization: Bearer $TOKEN" "$API/handoffs/$ID"

# 3. Claim it and take its files
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $(uuidgen)" \
  -H 'Content-Type: application/json' -d '{"analyst": "EUSER02"}' "$API/handoffs/$ID/claim"
curl -sL -H "Authorization: Bearer $TOKEN" -o tests.parquet "$API/handoffs/$ID/files/tests.parquet"

# 4. Close its part
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $(uuidgen)" \
  -H 'Content-Type: application/json' -d '{"verdict": "inconclusive", "summary": "Insufficient benchmark logs",
     "request_adhoc": {"services": ["Data"], "area_file": "area.geojson", "repeat_tests": 37}}' "$API/handoffs/$ID/outcome"
```

## Open points with the owner

- Whether ETNA needs IMSI and UE IP in clear, or can match on pseudonymised values.
- Which TMA sources it uses: PCG, AMF, SMF.
