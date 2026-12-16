# AURA: integration with DT Analyzer

> [!NOTE]
> **Draft to agree with the owner of AURA.** The calls, envelope and security are those of the live contract; the files of its hand-offs are proposals, not produced yet. Back to [Integration with Ericsson Active Test Suite](../integration-api.md#integration-guides-per-tool) · [Interactive API Reference](/api/v1/integration/docs) · [ReDoc](/api/v1/integration/redoc).

**Contract:** Integration API v1 (`/api/v1/integration/openapi.json`, reference at `/api/v1/integration/docs`).

- **AURA:** ad hoc drive testing.
- **Role in the pipeline:** AURA receives the ad hoc test requests (hand-offs of kind `adhoc_test`) that DT Analyzer opens when an analysis is inconclusive, runs the drive test and uploads its CDRs to the same hand-off. DT Analyzer processes them as an Ad hoc campaign of the workspace.
- **Its work comes from:** an inconclusive outcome with `request_adhoc` (ETNA, GenBox, ATAS), or a tool with `integration:write` opening `kind: "adhoc_test"`.

## Your client

- **Connected by** a super-admin of DT Analyzer in **Super Admin → Integration API → Connect A Tool**, once per customer: tool `aura`, its Workspace / Customer, Connection ID (your Client ID), webhook address, sign-in addresses, case address (`…/{handoff_id}`) and back-channel logout address.
- **Secrets:** the client secret and the webhook secret are shown **once**, at registration and at **New Secret**. Keep them in the configuration of AURA.
- **Token for the back end:** `POST /oauth/token` with `grant_type=client_credentials`, Client ID and secret (HTTP Basic or form). The answer is an RS256 JWT valid 1 hour, with the scopes `integration:read` and `integration:write`.
- **Base:** every call goes to the DT Analyzer portal, under `/api/v1/integration`. AURA never calls a workspace node.

## Sign-in of your users

- AURA signs its users in with DT Analyzer (OpenID Connect, authorization code with PKCE): see [What each tool exposes](../integration-api.md#what-each-tool-exposes) in the Integration with Ericsson Active Test Suite chapter.
- The ID token says who the user is and, in the `tools` claim, the tools they may use; `tool_role` is their role in yours. `customer` identifies the customer and never changes; `customer_name` is its name.

## What AURA reads

- `GET /handoffs?status=ready`: its queue, oldest first, paged with `cursor` (only the hand-offs for `aura`).
- `GET /handoffs/{id}`: the envelope (`scope`, `problem_type`, `files`, `case_url`, `expires_at`).
- `GET /handoffs/{id}/files/area.geojson`: 302 to a signed link valid 24 hours.
- `GET /handoffs/{id}/files/tests_to_repeat.parquet`: 302 to a signed link valid 24 hours.
- `GET /catalog`: the workspaces it may read, with their campaigns and operator codes (`regions` and `clusters` are in the model, still empty).

## What AURA sends

- `POST /handoffs/{id}/claim` (`Idempotency-Key`), with `analyst` when the back end claims it for a person. A second claim gets 409.
- `PUT /handoffs/{id}/files/cdrs.zip`: resumable. `Upload-Length` is the full size, `Upload-Offset` where the part starts; a wrong offset gets 409 with the offset to resume from (so a repeated part is never written twice; no `Idempotency-Key`).
- `POST /handoffs/{id}/outcome` (`Idempotency-Key`), its `verdict`:
  - `completed`: after the upload: `summary` says what was run. Planned: DT Analyzer processes `cdrs.zip` as an Ad hoc campaign of the workspace and gives the file its `dataset_id`.

## The files it reads

| File | Fields |
|---|---|
| `area.geojson` | The polygon of the area to test, with its Region and Cluster. Today an ad hoc hand-off lists `request.json` (its `request_adhoc`), not built yet; these files replace it once agreed. |
| `tests_to_repeat.parquet` | `JOIN_ID`, service, operator code, route and time of each original test to repeat. |
| `cdrs.zip (out)` | The CDRs of the test, in the format of the benchmarking provider; AURA uploads it. Optional `logs.zip` and `summary.json` (what was run, its conclusion). |

## What AURA exposes

- **Sign-in return** (`/callback`, registered as a sign-in address): checks `state`, exchanges the code with the PKCE verifier and validates the ID token (keys at `/oauth/jwks`, `iss`, `aud` = your Client ID, `exp`, `nonce`).
- **Webhook receiver** (the webhook address): `handoff.created`, `handoff.updated`, `handoff.cancelled`.
  - Verify `X-DTA-Signature` = HMAC-SHA256 with the webhook secret over `<X-DTA-Timestamp>.<raw body>`, in constant time; refuse a timestamp older than 5 minutes.
  - Answer 2xx within 10 seconds, then GET the hand-off. Any other answer is sent again, at most 10 minutes apart, until delivered.
  - The same `X-DTA-Delivery` may arrive twice: ignore one already handled.
  - Without a webhook address, poll `GET /events?after=<cursor>`.
- **Case address** (`…/tests/{handoff_id}`): opens the case of a hand-off; DT Analyzer shows it as **Open in AURA**. Without a session, sign the user in and come back; 403 when they have no access, 404 for an unknown id.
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
curl -sL -H "Authorization: Bearer $TOKEN" -o area.geojson "$API/handoffs/$ID/files/area.geojson"

# 4. Upload the CDRs of the test (one part here; resend from UploadResult.received if cut)
SIZE=$(stat -c%s cdrs.zip)
curl -s -X PUT -H "Authorization: Bearer $TOKEN" \
  -H "Upload-Offset: 0" -H "Upload-Length: $SIZE" --data-binary @cdrs.zip "$API/handoffs/$ID/files/cdrs.zip"

# 5. Close its part
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $(uuidgen)" \
  -H 'Content-Type: application/json' -d '{"verdict": "completed", "summary": "37 Data tests repeated in R-02"}' "$API/handoffs/$ID/outcome"
```

## Open points with the owner

- The format of AURA CDRs: the benchmarking provider's or its own.
- Whether AURA uploads logs with the CDRs.
