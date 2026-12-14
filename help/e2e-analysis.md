# E2E Analysis

E2E Analysis shows what the external sources add to the CDR tests, one sub-module per source. Every view reads the CDRs of the open workspace; the fields of a test (Campaign, Operator…) are those of its CDR.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Open E2E Analysis and choose the selection | [Access and selection](#access-and-selection) |
| Look at the radio of each second of the tests | [Smart Orchestrator](#smart-orchestrator) |
| Look at the core network of the tests: PCG reports, mobility and session events, DRA | [TMA Logs](#tma-logs) |
| Know what is coming | [ETNA KPIs and TWAMP](#etna-kpis-and-twamp) |

## Access and selection

Open **E2E Analysis** in the main tabs (`/e2e-analysis`).

- **Who:** the accounts whose Modules Profile has E2E Analysis (every super-admin without a Modules Profile); see [Super Admin](super-admin.md).
- **Sub-modules:** buttons at the top, by the part of the network they look at: **Radio** (**Smart Orchestrator**), **Core Network** (**TMA Logs**, **ETNA KPIs**) and **Transport** (**TWAMP**); ETNA KPIs and TWAMP say **Not available yet**.
- **Selection:** **Campaign** and **Operator** (of the Data CDRs; none chosen: every one), then **Apply**. The sub-modules keep it.

## Smart Orchestrator

The seconds of the capacity tests read from Smart Orchestrator ([Smart Orchestrator Logs](workspace-management.md#smart-orchestrator-logs)); a test in several of those datasets takes its seconds from the newest one.

- Hover over a log label to see its 4G and 5G functions.
- **Figures:** the CDR tests with seconds of Smart Orchestrator, the seconds and the datasets.
- **Coverage:** by campaign and operator, the CDR tests, those with seconds and their share.
- **KPIs:** by operator and direction (DL or UL), the tests, the seconds, the mean throughput of every carrier together (Mbps) with its 10th and 90th percentiles, the mean number of carriers with throughput, the share of seconds with NR throughput, and the mean RSRP and SINR of the LTE and NR PCC.
- **Carrier aggregation:** by operator, the mean DL throughput each carrier gives (LTE PCC, SCC1…; NR PCC, SCC1…).
- **Test detail:** the tests with most seconds (up to 200); a click on a JOIN_ID draws every second of it: the total, LTE and NR throughput and the LTE PCC RSRP.

## TMA Logs

The core network matched with the CDR tests, their `TMA_` fields (see [TMA Logs](workspace-management.md#tma-logs)). Only the SIMs of the core of TMA (Vodafone) have them; each section is shown when the TMA Logs have its source.

- Hover over a log label to see its 4G and 5G functions.
- **Figures:** the CDR tests with a PCG report, with AMF and with SMF events (and with the state of their SIM), and the sources of the TMA Logs.
- **Coverage:** by campaign and operator, the CDR tests and those with a PCG report, an AMF state or events, and an SMF state or events.
- **Mobility During The Tests (AMF / Mobility):**
  - By campaign and operator: tests with events, handovers, service requests, TAUs and pagings per test, the share of failed handovers and service requests, of tests with a failure, and the RAT at their end.
  - **Same cell as the CDR:** the share of tests whose cell of the MME at their end is one of the cells of the test (`Cell_ID`).
  - **Most frequent failures:** each failed event with its cause, and how many tests had it.
- **Sessions During The Tests (SMF / Session Management):** the same for the sessions created and updated and the downlink data notifications.
- **PCG / User Plane:** by CDR, the tests with an IMSI and those with a PCG report; the time between test end (start if end is missing) and its report; by campaign and operator and by PCG node, the mean initial RTT of the server and of the user, the share of DL and UL TCP segments retransmitted and the RATs. Without any test with a report, the dates the PCG exports cover.
- **Test detail:** the tests with events, the most failed first (up to 200); a click on a JOIN_ID lists every event and PCG report of its SIM from a minute before to a minute after it: time, source, event, result, cause, node, RAT, cell, TAC and APN. Events outside the test are dimmed and failed ones in red.
- **Diameter Routing Of The Core (DRA):** by DRA node and realm, the remote peers (PCRF, OCS, HSS…), how many are locked and their capability profiles; **Remote peers** lists them with their host, state and addresses.

## ETNA KPIs and TWAMP

- **ETNA KPIs:** the core network KPIs of each test (TCP RTT, losses, retransmissions, jitter, DNS and handshake times) will be read once their delivery is defined, as `ETNA_` fields of the CDR tests.
- **TWAMP:** the active measurements will be shown once their source is defined.
