# SPECTRE: integration with DT Analyzer

> [!NOTE]
> **Draft to agree with the owner of SPECTRE.** The calls, envelope and security are those of the live contract; the files of its hand-offs are proposals, not produced yet. Back to [Integration with Ericsson Active Test Suite](../integration-api.md#integration-guides-per-tool) · [Interactive API Reference](/api/v1/integration/docs) · [ReDoc](/api/v1/integration/redoc).

**Contract:** Integration API v1 (`/api/v1/integration/openapi.json`, reference at `/api/v1/integration/docs`).

- **SPECTRE:** RAN drive-test slot-level analysis.
- **Role in the pipeline:** SPECTRE gets its cases from ATAS through their own interface, not from DT Analyzer. It uses DT Analyzer to sign its users in, like every tool, and may report to it so that the case keeps one chain from the NQ call to Golden Cluster or AURA.
- **Its work comes from:** ATAS, through their own interface (no SPECTRE hand-offs unless SPECTRE joins the hub).

## Your client

- **Connected by** a super-admin of DT Analyzer in **Super Admin → Integration API → Connect A Tool**, once per customer: tool `spectre`, its Workspace / Customer, Connection ID (your Client ID), webhook address, sign-in addresses, case address (`…/{handoff_id}`) and back-channel logout address.
- **Secrets:** the client secret and the webhook secret are shown **once**, at registration and at **New Secret**. Keep them in the configuration of SPECTRE.
- **Token for the back end:** `POST /oauth/token` with `grant_type=client_credentials`, Client ID and secret (HTTP Basic or form). The answer is an RS256 JWT valid 1 hour, with the scopes `integration:read` and `integration:write`.
- **Base:** every call goes to the DT Analyzer portal, under `/api/v1/integration`. SPECTRE never calls a workspace node.

## Sign-in of your users

- SPECTRE signs its users in with DT Analyzer (OpenID Connect, authorization code with PKCE): see [What each tool exposes](../integration-api.md#what-each-tool-exposes) in the Integration with Ericsson Active Test Suite chapter.
- The ID token says who the user is and, in the `tools` claim, the tools they may use; `tool_role` is their role in yours. `customer` identifies the customer and never changes; `customer_name` is its name.

## What SPECTRE reads and sends

- **Reads:** nothing from the hand-offs; only `/oauth/userinfo` when it signs a user in.
- **May send (optional):**
  - `POST /handoffs/{id}/outcome` with its RAN RCA or an inconclusive verdict, if ATAS forwards the case through DT Analyzer.
  - `POST /handoffs` with `tool: "aura"`, `kind: "adhoc_test"` to ask AURA for a test (needs `integration:write`).

## What SPECTRE exposes

- **Sign-in return** (`/callback`): as every tool (OpenID Connect with PKCE).
- **Sign-out notification** (back-channel logout address): end the user's sessions when DT Analyzer sends the `logout_token`.
- **Webhook receiver and case address:** only if SPECTRE joins the hand-offs.

## Open points with the owner

- Whether ATAS → SPECTRE stays direct or goes through DT Analyzer, as GenBox → ETNA does.
- How SPECTRE asks AURA for a test: its own interface, or a hand-off of kind `adhoc_test` through DT Analyzer (`POST /handoffs`).
- Whether SPECTRE posts its RAN RCA to DT Analyzer so the chain closes there.
