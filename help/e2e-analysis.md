# E2E Analysis

E2E Analysis shows what the external sources add to the CDR tests, one sub-module per source. Every view reads the CDRs of the open workspace; the fields of a test (Campaign, Operator…) are those of its CDR.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Open E2E Analysis and choose the selection | [Access and selection](#access-and-selection) |
| Look at the radio of each second of the tests | [Smart Orchestrator](#smart-orchestrator) |
| Look at the core network reports of the tests | [TMA Logs](#tma-logs) |
| Know what is coming | [ETNA KPIs and TWAMP](#etna-kpis-and-twamp) |

## Access and selection

Open **E2E Analysis** in the main tabs (`/e2e-analysis`).

- **Who:** the accounts whose Modules Profile has E2E Analysis (every super-admin without a Modules Profile); see [Super Admin](super-admin.md).
- **Sub-modules:** buttons at the top, by the part of the network they look at: **Radio** (**Smart Orchestrator**), **Core Network** (**TMA Logs**, **ETNA KPIs**) and **Transport** (**TWAMP**); ETNA KPIs and TWAMP say **Not available yet**.
- **Selection:** **Campaign** and **Operator** (of the Data CDRs; none chosen: every one), then **Apply**. The sub-modules keep it.

## Smart Orchestrator

The seconds of the capacity tests read from Smart Orchestrator ([Smart Orchestrator Logs](workspace-management.md#smart-orchestrator-logs)); a test in several of those datasets takes its seconds from the newest one.

- **Figures:** the CDR tests with seconds of Smart Orchestrator, the seconds and the datasets.
- **Coverage:** by campaign and operator, the CDR tests, those with seconds and their share.
- **KPIs:** by operator and direction (DL or UL), the tests, the seconds, the mean throughput of every carrier together (Mbps) with its 10th and 90th percentiles, the mean number of carriers with throughput, the share of seconds with NR throughput, and the mean RSRP and SINR of the LTE and NR PCC.
- **Carrier aggregation:** by operator, the mean DL throughput each carrier gives (LTE PCC, SCC1…; NR PCC, SCC1…).
- **Test detail:** the tests with most seconds (up to 200); a click on a JOIN_ID draws every second of it: the total, LTE and NR throughput and the LTE PCC RSRP.

## TMA Logs

The core network reports matched with the CDR tests, their `TMA_` fields (see [TMA Logs](workspace-management.md#tma-logs)).

- **Figures:** the CDR tests with a TMA report, the share of them whose LTE cell in TMA (`TMA_ECI`) is one of the cells of the test in the CDR (`Cell_ID`), and the TMA Logs.
- **Matching:** by CDR, the tests with a UE IP and IMSI, those with a TMA report and their share; and the time between the end of each test and its report.
- **Initial RTT and retransmissions:** by campaign and operator, the mean initial RTT of the server and of the user, the share of DL and UL TCP segments retransmitted and the RATs of the reports; and the same by PCG node.

## ETNA KPIs and TWAMP

- **ETNA KPIs:** the core network KPIs of each test (TCP RTT, losses, retransmissions, jitter, DNS and handshake times) will be read once their delivery is defined, as `ETNA_` fields of the CDR tests.
- **TWAMP:** the active measurements will be shown once their source is defined.
