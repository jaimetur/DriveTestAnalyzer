# DT Analyzer RCA

**Attribution check.** Rules in the table give candidate results. A CORE candidate without evidence locating a core fault becomes **E2E → Potential E2E Issue**. An explicit trace request gives **E2E trace required**. Only an analyst selects **End-to-End → Unclear** after investigation. See [CORE and E2E decisions](root-cause-analysis.md#core-and-e2e-decisions).


The **DT Analyzer RCA** finds the Root Category, Root Cause and root domain of every Non-Qualified call, test and Speech sample from the data of its CDR. It works in every workspace, whatever its CDR type and also when the provider brings an RCA of its own, and comes first wherever the RCA sources are listed: the [Root Cause Sources](root-cause-analysis.md#root-cause-sources) and [Root Cause Analysis](root-cause-analysis.md#root-cause-analysis-panel) panels and filters, the RCA tab, the [recommendation](root-cause-analysis.md#root-cause-recommendation), the fields and the exports.

**NQ Analysis Configuration → DT Analyzer RCA Rules** shows its rules to every user; admins and super-admins change them. What is common to every RCA source (the RCA tab of a call, Root Cause Sources, the Root Cause Analysis panel, the Root Cause Catalog and the recommendation) is in [Root Cause Analysis](root-cause-analysis.md).

## Presentation & Guide

```presentations
dt-analyzer-rca
guide:dt-analyzer-rca.md
```

The presentation shows its architecture (from the CDR to the Selected Cause), what it reads, how its rules decide, the lack of resources, the network around the call, handovers and service, the result and evidence of each call and how to change the rules.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Know what it reads of each call | [What it reads](#what-it-reads) |
| Read why it chose a root cause | [The evidence](#the-evidence) |
| Know how it reads the sites around the call | [The network around the call](#the-network-around-the-call) |
| Know how sure a result is | [Confidence and shared failures](#confidence-and-shared-failures) |
| Know how it finds a lack of resources | [Lack of resources](#lack-of-resources) |
| Change its rules or let it learn from the analysts | [DT Analyzer RCA Rules](#dt-analyzer-rca-rules) |
| <span class="guide-sub">↳ Read every default rule</span> | <span class="guide-sub">↳ [Default rules](#default-rules)</span> |
| Keep its rules in exports and backups | [Storage and portability](#storage-and-portability) |

## What it reads

It reads every call through the field profile of the CDR type of the workspace, and the network around it in the Network Inventory:

| Values | What it reads |
| --- | --- |
| Call | Result, Test Name, Technology, Direction and Environment. |
| Failure | The **failure description** (the Failure Classification, Category, Subcategory and Comment of the provider's RCA, its failure events and SCG failures); the **signalling events** alone (failure events and SCG failures, without the provider's RCA); Failure Phase, Technology and Side; the **technology at the failure** (the Failure Technology, else of the call or those it used); the **RSRP** and **SINR at the failure** (of NR when it failed in NR alone, else of LTE, the anchor), from the most precise source: the Layer3 Log at the failure, else the RadioLogs RCA before it, else the CDR average. |
| Failed side and other side | **UE A** calls (MO, Mobile Originated), **UE B** is called (MT, Mobile Terminated). The **failed side** is the one the Failure Side of the CDR names (MO = A, MT = B), else the failure description when it names MO or MT alone. For it and the **other side**: the LTE and NR PCell RSRP and SINR, UE Tx Power and how far the strongest LTE and NR neighbour was above the PCell (below when negative), from its Layer3 Log at the failure, else its RadioLogs RCA (for the neighbour, the highest of both: the log measures the channel of the PCell, the RadioLogs RCA other frequencies too). The RSRP and SINR at the failure are then those of the failed side when measured, else the worst of both. Without a known failed side, it stands for the worst of both sides (or the device of a Data test) and the other side has no values. |
| LTE and NR radio | Average and minimum RSRP, RSRQ, average and minimum SINR, maximum transmit power and BLER of the A side of a call or the playing side of a Speech sample; RSRP and SINR of its B side; the **DL resource blocks used** by a Data test (the average share of its primary LTE or NR carrier, from its bandwidth); and the **radio measured** (LTE, NR or both, when the CDR has their RSRP or SINR). |
| Mobility | The technologies used and their timeline, the handovers and their types, and the **ping-pong handovers** (back to a cell right after leaving it, A → B → A, a cell repeated in a row counted once). |
| Network Inventory | The **serving site distance** (from where the call ended to the site of its last cell), the **ISD** of that site and that distance in ISDs, the **nearest site distance** of the serving networks and that in its own ISDs, the **PCI collisions around** (cells within 2 km with the PCI and channel of a cell of the call) and the **cells out of service on its sites** (locked, halted or disabled); see [The network around the call](#the-network-around-the-call). |
| Layer3 Logs | For a call with a session in the [Layer3 Logs](workspace-management.md#layer3-logs) (by `JOIN_ID`, both UEs of a voice call), worked out once when the log is imported: the LTE and NR PCell RSRP and SINR in its last 5 seconds (**at the failure**) and their minimum, the RAN Configuration at the failure; in its last 10 seconds its RRC re-establishments, SCG failures, handover attempts, inter-RAT moves (IRAT, redirections) and RRC releases, LTE and NR BLER, UE Tx Power samples reaching 22 dBm, how far a neighbour of the serving channel rose above the serving cell (and for how many seconds by 3 dB or more); the rejects of its signalling, its worst **SIP error** (from 400, leaving out 401, 407, 487 and 489 of a normal call or registration), the records without measurements and the **signalling before the failure** (events and L3 messages of its last 10 seconds). The counts of the two UEs add up and the worst radio is kept; each UE's radio is also kept for the failed side and the evidence. A log without measurements is no cause of the failure: the rules read the CDR of the call and the evidence notes it. |
| RadioLogs RCA | For a call with [RadioLogs RCA results](radiologs-rca.md#import-results-by-hand) (by `JOIN_ID`): the LTE and NR PCell RSRP and SINR, the UE Tx Power and how far a stronger neighbour was above the PCell (*RSRP diff*) it measured before the failure, read from its evidence (*LTE PCell RSRP=-82.8 dBm, SINR=5.24, TxPower=-13.0*); with both sides, the worst (lowest RSRP and SINR, highest power and neighbour), each side also kept for the failed side and the evidence. |
| KPIs | Throughput (Mbit/s), service access time (s), DNS time (ms) and success (%), TCP round-trip time (ms), packet loss (%), latency (ms), call setup time (s), duration (s), speech quality (MOS), RTP packet loss (%) and jitter (ms). |
| Tests around | The other operators tested at the same moment and place, how many failed too and whether the failure is **shared**, and the tests of the operator at the same place at other times with their median LTE RSRP and SINR; see [Confidence and shared failures](#confidence-and-shared-failures). |

The calls are calculated when indexed, and again when its rules, the [Root Cause Catalog](root-cause-analysis.md#root-cause-catalog), the Network Inventory or the [Serving Networks](workspace-config.md#serving-networks) change; importing or deleting RadioLogs RCA results calculates their calls again, and a log imported, processed again or deleted those of its campaign. It is done in the background: the pages keep the former results until it ends, and nobody waits for it.

## The evidence

The **evidence** of each call has a line per subject, so the values of each source never mix:

| Line | What it says |
| --- | --- |
| The rule | The values that met the rule (*LTE RSRP (average) −118.4 dBm (< −110 dBm)*); an RSRP or SINR at the failure names its technology and source (*RSRP at the failure (LTE, RadioLogs RCA, before the failure) −112 dBm (< −105 dBm)*), a failure description only the word it contains. |
| Provider description | When the rule read it: the provider's Failure Classification, Category, Subcategory and Comment and the failure events, without the averages of its comment. |
| Radio | The radio before the failure of each source, a line each, the most precise first: the Layer3 Log at the failure (*Radio (Layer3 Log, at the failure): LTE PCell RSRP −82.79 dBm, SINR 5.24 dB · NR PCell RSRP −74.2 dBm, SINR 6.6 dB, UE Tx Power (maximum) −10 dBm*), else the RadioLogs RCA (*Radio (RadioLogs RCA, before the failure): …*). With both sides measured, or a known failed side, each side apart and the failed one marked (*A (failed side): LTE PCell RSRP −108.5 dBm; neighbour 15.5 dB above the PCell \| B: NR PCell RSRP −105.8 dBm, SINR −0.8 dB*). |
| Call average | The averages of the whole call: those of the provider's failure comment, each technology apart (*ENDC-5G mean RSRP −71.54 dBm, mean SINR 6.77 dB (RSRP ≤ −115 dBm in 0 %, SINR ≤ 0 dB in 12 % of the samples)*), else the CDR's LTE and NR averages. |
| Network and logs | The sites around the call and what the Layer3 Logs show before the failure (*Layer3 Logs: 5G EN-DC - SCG Failure NR SCG 2.1 s before the end on PCI 997*), when the rule read them (the logs also when it read the radio of the sides). |
| Tests around | Always, when there are tests around: *Tests around: 2 of 3 other operators failed too within 2 min and 500 m (shared failure) · 6 tests of the operator within 300 m at other times: LTE RSRP median −114 dBm, LTE SINR median 3 dB*. |
| Confidence | Always last: the [confidence](#confidence-and-shared-failures) and why (*Confidence: High, the radio confirms it: the other operators failed there too; a weak place (LTE RSRP median −114 dBm at other times).*). |

In the RCA tab, the evidence of the DT Analyzer RCA and of the RadioLogs RCA shows a bullet per subject and each side (**UE A**, the caller, MO; **UE B**, the called side, MT) in an indented block, the failed one marked **Failed side**.

**The radio of the sides** (rules 17–38): on the failed side, then on the other side of a voice call, they tell apart weak coverage, a stronger neighbour not handed over to, a weak signal limited by noise, no dominant cell, downlink interference and the UE at high power (uplink coverage or interference). They come after the rejects of the network, a UE attached to a foreign network and the network around the call. The core, identity, IMS, paging, authentication and radio link failure causes the provider reports come after every radio rule and the coverage and interference the provider reports: a poor radio at the failure brings those about more often than they cause it (the analysts mostly chose Coverage or Interference for them), and the setup of a voice call needs both sides (the QCI1 bearer of the caller waits for the answer of the called side), so a poor radio on the other side explains the failure reported on the failed side. The evidence then also gives the provider's description.

> [!NOTE]
> The averages of the whole call and the radio the logs measured before the failure can differ by several dB: they cover different periods, and the provider's comment may give the NR leg of an EN-DC call while the RadioLogs RCA gives the LTE PCell.

## The network around the call

With a Network Inventory of the networks that serve the operator of the call ([Serving Networks](workspace-config.md#serving-networks)), the DT Analyzer RCA finds, as the [Map of the call](non-qualified-calls.md#map-of-the-call) does, the inventory cell of each cell of its trace (its own network first, nearest to where it served the call) and the site of the cell where it ended.

**Inter-site distance (ISD):** a city site serves a few hundred metres, a rural or road site several kilometres, so distances are compared with the ISD of the site: the mean distance to its 3 nearest sites in service of the same network, from the positions of the newest snapshot of the Network Inventory. It needs neither neighbour lists (the inventories lack them) nor Timing Advance (the CDRs lack it). A site without other sites of its network within 40 km has no ISD, so no rule reads its distance. For example, the urban sites of a UK network are about 1 km apart and the rural ones about 3.4 km.

- **Overshooting:** the serving site is at least **twice its ISD** (and 1 km) from where the call ended: with weak coverage (RSRP below −105 dBm) it is **Coverage · Served from a far site**, else with interference (SINR below 3 dB) **Interference · Overshooting**. The evidence names the serving site and the nearest one, a hint of a missing neighbour.
- **Coverage hole:** the nearest serving site in service is at least **1.5 times its own ISD** away, with weak coverage (RSRP below −110 dBm) or no radio measured: no cell covers the place.
- **PCI collision:** a cell within 2 km has the technology, PCI and channel of a cell of the call, with interference.
- **Cells out of service:** cells of the sites of the call are locked, halted or disabled in the inventory, with weak coverage or interference.

## Confidence and shared failures

The DT Analyzer RCA looks at the **tests around** each call, read from the located tests of the CDRs that hold the latest version of their calls (only data of the CDRs, no third-party RCA):

- **The same moment:** the tests of the other operators in the same campaign, NR Mode and CDR type within **2 minutes** and **500 m** of the call (the same car). When at least **half** of those operators failed too, the failure is **shared**: a hole every operator has, not a problem of the operator alone.
- **The place at other times:** the tests of the same operator within **300 m**, any campaign, except those of its own campaign within 2 minutes of the call. From **5 tests**, their median LTE RSRP tells a **weak place** (below −110 dBm) and their median LTE SINR an **interfered place** (below 0 dB).

Every result then has a **confidence**, how far the data confirms it:

| Confidence | When |
| --- | --- |
| **High** | A **Coverage** root category that the other operators failed at too, at a weak place, or with a SINR below 0 dB at the failure or at the place; an **Interference** one with a SINR below 0 dB at the failure or at the place. |
| **Medium** | A Coverage or Interference root category nothing in the radio of the call or around it confirms, or another root category that measurements of the call decided (a number condition of its rule held). |
| **Low** | Another root category that only descriptions decided (the provider's description, the events or the technologies), or a call no rule explains (**Not identified**). |
| **Learned** | The root cause comes from the analysts ([Learn from the decisions of the analysts](#dt-analyzer-rca-rules)). |

- **Where:** **DT Analyzer RCA Confidence** and **Shared Failure** are fields of the RCA section (filters, columns, the call panel and the Excel export); a shared failure also shows in the header of the call, beside its service and result, as a yellow **⚠ Shared failure · 2/3** label (2 of the 3 other operators tested there failed too; its tooltip says so); the card of the DT Analyzer RCA in the RCA tab shows its confidence and a **Shared failure** label; the last lines of the evidence say why.
- **Why it matters:** on the UK calls the analysts decided, the Coverage and Interference results the radio confirms matched their choice about 7 times in 10, those nothing confirms about 4 in 10. A shared failure does not lose ground against the other operators: it helps to [prioritize](non-qualified-calls.md#nq-prioritization).
- **Rules:** the tests around are also values the [rules](#dt-analyzer-rca-rules) can read (**Tests around** group); no default rule reads them.

## Lack of resources

The DT Analyzer RCA finds a lack of resources in three ways:

- **What the provider reports:** insufficient resources of the core (a PDU Session Establishment Reject with the 5GSM cause *Insufficient resources*) or a congestion reject (a CM Service Reject for congestion) give **Session & Mobility Management · Insufficient resources**, before such a reject is taken for an authentication one. Only the provider's RCA tells these causes: the CDR has no NAS cause of its own.
- **The signalling of the CDR itself:** an access the network rejected (*RRCConnectionReject*, *RRCReject* or *Immediate Assignment Reject* in its failure events), or an RRC Connection Reject the provider reports, gives **Capacity · Access rejected (no resources)**.
- **The resource blocks of a Data test:** a Cutoff test with its radio measured and good (no radio rule took it) whose primary carrier gave it less than **25 %** of its resource blocks on average gives **Capacity · Cell overload**. A completed test usually gets about two thirds. A server or TCP connection sending little also leaves resource blocks unused, so these rules come after those of the protocols and servers.

## DT Analyzer RCA Rules

**DT Analyzer RCA Rules** shows the rules to every user; admins and super-admins change them.

- **How they apply:** tried from top to bottom, the first enabled rule of the service of the call (Voice, Speech, Data, or every service when none is checked) whose conditions hold — all of them, or any — gives its Root Category and Root Cause from the catalog, with their domain and the [evidence](dt-analyzer-rca.md). A rule without conditions takes every call of its services that reaches it; a disabled rule is skipped. Each rule shows the NQ calls it explains.
- **Conditions:** a number compared (<, ≤, >, ≥, =, ≠) with a value in the unit shown; a text that contains, or does not contain, one of its words, separated by commas (`a+b` needs both); any value empty or not empty.
- **Default rules:** the same in every workspace, listed in [Default rules](#default-rules); **Default Rules** fills the dialog with them and **Save** applies them.
- **Saving** calculates every call again in the background, which takes a few minutes in a large workspace (while the CDRs are being indexed, when the indexing ends); the calls keep their former results until then. The rules travel with the NQ Calls Configuration (export, import, transfers and backups). The values they give stay in the [Root Cause Catalog](root-cause-analysis.md#root-cause-catalog).

> [!WARNING]
> **The order of the rules matters.** A rule only takes the calls the rules above it leave, so a broad rule high in the list hides the rules below it.

**Learn from the decisions of the analysts**, at the top of the dialog and off by default, lets the DT Analyzer RCA learn from the Root Category and Root Cause the analysts choose.

- **Pattern:** calls explained by the same rule, of the same service, whose failure the provider describes the same way (Failure Classification, Category and Subcategory).
- **What it learns:** a call takes the Root Category and Cause the analysts gave most other calls of its pattern when at least 2 of them, and more than half of those decided, agree (its own decision never counts); also for the calls the rules leave Not identified. The other calls keep what their rule gives.
- **When:** a few seconds after an analyst saves a Root Category or Cause, in the background; this dialog always has it up to date.
- **Shown:** the evidence says what was learned and from how many calls (*Learned from the analysts: 3 of the 3 other calls of the rule “Voice failure with good radio”…*), the card of the source says **Learned from the analysts**, and the dialog counts the calls that learned.
- **When:** after each new decision of the analysts and each indexing (also **Reindex**); turning it off gives every call the root cause of its rule again. The setting travels with the rules.

## Default rules

The default rules of the DT Analyzer RCA, in the order they are tried. *All* rules take every service. A text condition holds when the text contains one of its words (`a+b` needs both). *In NR alone* means the technology at the failure is NR without LTE (an SA call); *in 2G or 3G alone*, without LTE nor NR. The domain of each category is in the [Root Cause Catalog](root-cause-analysis.md#root-cause-catalog).

> [!NOTE]
> **Good radio** means that the radio was measured and no radio rule took the call: without radio values neither the Cutoff tests nor the Voice failures with good radio are given a cause.

> [!NOTE]
> - **Ping-pong handovers** come almost last: the tests that go well have them nearly as often as those that fail, so they explain a call only when nothing more specific does.
> - **2G or 3G** is Coverage where the operator has only weak LTE to go back to, and Mobility elsewhere.

| # | Rule | Services | When | Root Category · Root Cause (Root Technology) |
| --- | --- | --- | --- | --- |
| | **What the provider reports of the device and a foreign network, and the lack of resources** | | | |
| 1 | Device or test setup | All | Failure description contains `modem`, `device`, `test setup`, `ue crash`, `at command`, `script error`, `battery` | Device & Test Setup · Device or test setup |
| 2 | Insufficient resources of the core | All | Failure description contains `insufficient resources`, `service reject+congestion` | Session & Mobility Management · Insufficient resources |
| 3 | Access rejected by the network | All | Signalling events contains `rrcconnectionreject`, `rrcreject`, `immediate assignment reject` or Failure description contains `rrc connection reject` or Signalling before the failure (log) contains `rrcconnectionreject`, `rrcreject` | Capacity · Access rejected (no resources) |
| 4 | Attached to a foreign network | All | Failure description contains `wrong network`, `wrong plmn`, `foreign plmn`, `foreign network`, `mcc/mnc from` | Interference · DL interference |
| | **The network around the call (Network Inventory)** | | | |
| 5 | Cells out of service on its sites | All | Cells out of service on its sites ≥ 1 and RSRP at the failure < −105 dBm | Network Operations · Cell/Site Outage |
| 6 | Cells out of service on its sites with interference | All | Cells out of service on its sites ≥ 1 and SINR at the failure < 3 dB | Network Operations · Cell/Site Outage |
| 7 | NR coverage hole | All | Nearest site distance / its ISD ≥ 1.5 × and NR RSRP (average) < −110 dBm, in NR alone | Coverage · Large distance to the nearest site (5G - NR) |
| 8 | Coverage hole | All | Nearest site distance / its ISD ≥ 1.5 × and LTE RSRP (average) < −110 dBm | Coverage · Large distance to the nearest site (4G - LTE) |
| 9 | Coverage hole without service | All | Nearest site distance / its ISD ≥ 1.5 × and Radio measured is empty | Coverage · Coverage hole (no service) |
| 10 | NR overshooting | All | Serving site distance / its ISD ≥ 2 × and Serving site distance ≥ 1 km and NR SINR (average) < 3 dB and NR RSRP (average) ≥ −105 dBm, in NR alone | Interference · Overshooting or excessive cell overlap (5G - NR) |
| 11 | Overshooting | All | Serving site distance / its ISD ≥ 2 × and Serving site distance ≥ 1 km and LTE SINR (average) < 3 dB and LTE RSRP (average) ≥ −105 dBm | Interference · Overshooting or excessive cell overlap (4G - LTE) |
| 12 | NR overshooting with weak coverage | All | Serving site distance / its ISD ≥ 2 × and Serving site distance ≥ 1 km and NR RSRP (average) < −105 dBm, in NR alone | Coverage · Served from a far site (overshooting) (5G - NR) |
| 13 | Overshooting with weak coverage | All | Serving site distance / its ISD ≥ 2 × and Serving site distance ≥ 1 km and LTE RSRP (average) < −105 dBm | Coverage · Served from a far site (overshooting) (4G - LTE) |
| 14 | NR PCI collision | All | PCI collisions around ≥ 1 and NR SINR (average) < 3 dB, in NR alone | Interference · PCI Collision/PCI MOD 3 Collision (5G - NR) |
| 15 | PCI collision | All | PCI collisions around ≥ 1 and LTE SINR (average) < 3 dB | Interference · PCI Collision/PCI MOD 3 Collision (4G - LTE) |
| | **The radio of the failed side, then of the other side of a voice call, at the failure (Layer3 Logs, else RadioLogs RCA)** | | | |
| 16 | Weak LTE coverage on the failed side | All | LTE RSRP of the failed side < −110 dBm | Coverage · DL coverage (4G - LTE) |
| 17 | Weak NR coverage on the failed side | All | NR RSRP of the failed side < −110 dBm | Coverage · DL coverage (5G - NR) |
| 18 | Stronger LTE neighbour on the failed side | All | Strongest LTE neighbour above the PCell of the failed side ≥ 3 dB and LTE SINR of the failed side < 3 dB | Mobility · Missing or late handover (4G - LTE) |
| 19 | Weak LTE signal with a low SINR on the failed side | All | LTE RSRP of the failed side < −105 dBm and LTE SINR of the failed side < 0 dB | Coverage · Weak signal with low SINR (4G - LTE) |
| 20 | No dominant LTE cell on the failed side | All | LTE SINR of the failed side < 0 dB and Strongest LTE neighbour above the PCell of the failed side ≥ −3 dB and LTE RSRP of the failed side ≥ −105 dBm | Interference · Lack of dominant cell (4G - LTE) |
| 21 | LTE interference on the failed side | All | LTE SINR of the failed side < 0 dB and LTE RSRP of the failed side ≥ −105 dBm | Interference · DL interference (4G - LTE) |
| 22 | Stronger NR neighbour on the failed side | All | Strongest NR neighbour above the PCell of the failed side ≥ 3 dB and NR SINR of the failed side < 3 dB | Mobility · Missing or late handover (5G - NR) |
| 23 | Weak NR signal with a low SINR on the failed side | All | NR RSRP of the failed side < −105 dBm and NR SINR of the failed side < 0 dB | Coverage · Weak signal with low SINR (5G - NR) |
| 24 | No dominant NR cell on the failed side | All | NR SINR of the failed side < 0 dB and Strongest NR neighbour above the PCell of the failed side ≥ −3 dB and NR RSRP of the failed side ≥ −105 dBm | Interference · Lack of dominant cell (5G - NR) |
| 25 | NR interference on the failed side | All | NR SINR of the failed side < 0 dB and NR RSRP of the failed side ≥ −105 dBm | Interference · DL interference (5G - NR) |
| 26 | UE at high power with weak coverage on the failed side | All | UE Tx Power of the failed side ≥ 21 dBm and LTE RSRP of the failed side < −100 dBm | Coverage · UL coverage (UE at maximum power) (4G - LTE) |
| 27 | UE at high power with good coverage on the failed side | All | UE Tx Power of the failed side ≥ 21 dBm and LTE RSRP of the failed side ≥ −95 dBm | Interference · UL interference (4G - LTE) |
| 28 | Weak LTE coverage on the other side | Voice, Speech | LTE RSRP of the other side < −110 dBm | Coverage · DL coverage (4G - LTE) |
| 29 | Weak NR coverage on the other side | Voice, Speech | NR RSRP of the other side < −110 dBm | Coverage · DL coverage (5G - NR) |
| 30 | Stronger LTE neighbour on the other side | Voice, Speech | Strongest LTE neighbour above the PCell of the other side ≥ 3 dB and LTE SINR of the other side < 3 dB | Mobility · Missing or late handover (4G - LTE) |
| 31 | Weak LTE signal with a low SINR on the other side | Voice, Speech | LTE RSRP of the other side < −105 dBm and LTE SINR of the other side < 0 dB | Coverage · Weak signal with low SINR (4G - LTE) |
| 32 | No dominant LTE cell on the other side | Voice, Speech | LTE SINR of the other side < 0 dB and Strongest LTE neighbour above the PCell of the other side ≥ −3 dB and LTE RSRP of the other side ≥ −105 dBm | Interference · Lack of dominant cell (4G - LTE) |
| 33 | LTE interference on the other side | Voice, Speech | LTE SINR of the other side < 0 dB and LTE RSRP of the other side ≥ −105 dBm | Interference · DL interference (4G - LTE) |
| 34 | Stronger NR neighbour on the other side | Voice, Speech | Strongest NR neighbour above the PCell of the other side ≥ 3 dB and NR SINR of the other side < 3 dB | Mobility · Missing or late handover (5G - NR) |
| 35 | Weak NR signal with a low SINR on the other side | Voice, Speech | NR RSRP of the other side < −105 dBm and NR SINR of the other side < 0 dB | Coverage · Weak signal with low SINR (5G - NR) |
| 36 | No dominant NR cell on the other side | Voice, Speech | NR SINR of the other side < 0 dB and Strongest NR neighbour above the PCell of the other side ≥ −3 dB and NR RSRP of the other side ≥ −105 dBm | Interference · Lack of dominant cell (5G - NR) |
| 37 | NR interference on the other side | Voice, Speech | NR SINR of the other side < 0 dB and NR RSRP of the other side ≥ −105 dBm | Interference · DL interference (5G - NR) |
| | **What its Layer3 Logs show at the failure (calls with a log only)** | | | |
| 38 | SCG failure with weak NR coverage (drivetest log) | All | SCG failures before the failure (log) ≥ 1 and NR RSRP at the failure (log) < −110 dBm | Coverage · DL coverage (5G - NR) |
| 39 | Re-establishment with weak LTE coverage (drivetest log) | All | RRC re-establishments before the failure (log) ≥ 1 and LTE RSRP at the failure (log) < −110 dBm | Coverage · DL coverage (4G - LTE) |
| 40 | Stronger neighbour without a handover (drivetest log) | All | Neighbour of the serving channel above the serving cell (log) ≥ 6 dB and Seconds a neighbour was 3 dB above the serving cell (log) ≥ 3 s and Handovers before the failure (log) = 0 | Mobility · Missing or late handover (4G - LTE) |
| 41 | Weak LTE coverage at the failure (drivetest log) | All | LTE RSRP at the failure (log) < −115 dBm | Coverage · DL coverage (4G - LTE) |
| 42 | Weak NR coverage at the failure (drivetest log) | All | NR RSRP at the failure (log) < −115 dBm and RAN Configuration at the failure (log) contains `5g sa` | Coverage · DL coverage (5G - NR) |
| 43 | UE at maximum power before the failure (drivetest log) | All | UE Tx Power from 22 dBm before the failure (log) ≥ 50 % and LTE RSRP at the failure (log) < −100 dBm | Coverage · UL coverage (UE at maximum power) (4G - LTE) |
| 44 | LTE interference at the failure (drivetest log) | All | LTE SINR at the failure (log) < −3 dB and LTE RSRP at the failure (log) ≥ −105 dBm | Interference · DL interference (4G - LTE) |
| 45 | NR interference at the failure (drivetest log) | All | NR SINR at the failure (log) < −3 dB and NR RSRP at the failure (log) ≥ −105 dBm and RAN Configuration at the failure (log) contains `5g` | Interference · DL interference (5G - NR) |
| 46 | SCG failure before the failure (drivetest log) | All | SCG failures before the failure (log) ≥ 1 | Mobility · SCG failure (5G - NR) |
| 47 | RRC re-establishment before the failure (drivetest log) | All | RRC re-establishments before the failure (log) ≥ 1 | Radio Signalling · Radio link failure |
| 48 | High LTE BLER before the failure (drivetest log) | All | LTE BLER before the failure (log) > 30 % | Radio Link Quality · High DL BLER (4G - LTE) |
| 49 | High NR BLER before the failure (drivetest log) | All | NR BLER before the failure (log) > 30 % | Radio Link Quality · High DL BLER (5G - NR) |
| | **The radio of the call** | | | |
| 50 | Poor LTE coverage | All | LTE RSRP (average) < −110 dBm | Coverage · DL coverage (4G - LTE) |
| 51 | Poor NR coverage | All | NR RSRP (average) < −110 dBm and NR SINR (average) ≥ 0 dB | Coverage · DL coverage (5G - NR) |
| 52 | LTE uplink at maximum power | All | LTE transmit power (maximum) ≥ 23 dBm and LTE RSRP (average) < −100 dBm and LTE SINR (average) ≥ 0 dB | Coverage · UL coverage (UE at maximum power) (4G - LTE) |
| 53 | LTE downlink interference | All | LTE SINR (average) < 0 dB | Interference · DL interference (4G - LTE) |
| 54 | NR downlink interference | All | NR SINR (average) < 0 dB | Interference · DL interference (5G - NR) |
| 55 | No dominant LTE cell | All | LTE RSRQ (average) < −15 dB | Interference · Lack of dominant cell (4G - LTE) |
| 56 | Poor LTE coverage of the B side | Voice, Speech | B side LTE RSRP (average) < −110 dBm | Coverage · DL coverage (4G - LTE) |
| 57 | Poor NR coverage of the B side | Voice, Speech | B side NR RSRP (average) < −110 dBm | Coverage · DL coverage (5G - NR) |
| 58 | LTE interference on the B side | Voice, Speech | B side LTE SINR (average) < 0 dB | Interference · DL interference (4G - LTE) |
| 59 | No service (PLMN lost) | All | Failure description contains `no service`, `noservice`, `plmn lost`, `plmn cellsearch` | Coverage · Coverage hole (no service) |
| 60 | In 2G or 3G at a place with weak LTE | All | Technologies used contains `gsm`, `umts`, `wcdma`, `hspa`, `2g`, `3g` and LTE RSRP of the operator at the same place (median) < −110 dBm and Tests of the operator at the same place at other times ≥ 5 | Coverage · DL coverage (4G - LTE) |
| 61 | Fallback to 2G or 3G | All | Technologies used contains `gsm`, `umts`, `wcdma`, `hspa`, `2g`, `3g` | Mobility · Inter-RAT transition |
| 62 | High LTE BLER | All | LTE BLER > 20 % and LTE SINR (average) < 3 dB | Radio Link Quality · High DL BLER (4G - LTE) |
| 63 | High NR BLER | All | NR BLER > 20 % and NR SINR (average) < 3 dB | Radio Link Quality · High DL BLER (5G - NR) |
| | **Its handovers** | | | |
| 64 | NR handover failure | All | Failure description contains `handover` and Failure Technology contains `5g`, `nr` | Mobility · Handover failure (5G - NR) |
| 65 | Handover failure | All | Failure description contains `handover` or Signalling before the failure (log) contains `handover failure` | Mobility · Handover failure (4G - LTE) |
| 66 | Inter-RAT transition | All | Failure description contains `inter-rat`, `irat`, `redirection`, `4g -> 5g`, `5g -> 4g` or Inter-RAT moves before the failure (log) ≥ 1 | Mobility · Inter-RAT transition |
| | **The coverage and interference the provider reports** | | | |
| 67 | NR coverage reported by the provider | All | Failure description contains `coverage`, `plmn lost`, `no service`, `out of service`, in NR alone | Coverage · DL coverage |
| 68 | 2G or 3G coverage reported by the provider | All | Failure description contains `coverage`, `plmn lost`, `no service`, `out of service`, in 2G or 3G alone | Coverage · DL coverage |
| 69 | Coverage reported by the provider | All | Failure description contains `coverage`, `plmn lost`, `no service`, `out of service` | Coverage · DL coverage |
| 70 | NR uplink interference reported by the provider | All | Failure description contains `ul interference`, `uplink interference`, in NR alone | Interference · UL interference |
| 71 | Uplink interference reported by the provider | All | Failure description contains `ul interference`, `uplink interference` | Interference · UL interference |
| 72 | NR interference reported by the provider | All | Failure description contains `interference`, in NR alone | Interference · DL interference |
| 73 | 2G or 3G interference reported by the provider | All | Failure description contains `interference`, in 2G or 3G alone | Interference · DL interference |
| 74 | Interference reported by the provider | All | Failure description contains `interference` | Interference · DL interference |
| | **The causes the provider reports that a poor radio can also bring about (core, identity, IMS, paging, authentication, radio link)** | | | |
| 75 | Tracking area update | All | Failure description contains `tracking area update` or Signalling before the failure (log) contains `tracking area update reject` | Session & Mobility Management · TAU reject |
| 76 | Subscriber identity | All | Failure description contains `imsi`, `ue identity cannot be derived` | Registration & Authentication · Subscriber identity (IMSI) |
| 77 | Bearer deactivated by the network | All | Failure description contains `bearer deactivation`, `deregistered`, `detach request` | Session & Mobility Management · EPS bearer deactivation |
| 78 | No QCI1 bearer for the call | Voice, Speech | Failure description contains `qci1`, `qci 1` | Voice Core (IMS) · No QCI1 established |
| 79 | VoLTE or IMS core | Voice, Speech | Failure description contains `volte core`, `ims core`, `ims registration`, `sip`, `server internal error` or SIP error (log) ≥ 400 | Voice Core (IMS) · VoLTE core |
| 80 | EPS fallback | Voice, Speech | Failure description contains `epsfb`, `eps fallback` | Fallback & Legacy · EPS fallback failure |
| 81 | Paging | All | Failure description contains `paging` | Radio Signalling · Paging |
| 82 | Session in GSM | All | Failure description contains `session in gsm` | Fallback & Legacy · WhatsApp session in GSM |
| 83 | Authentication or registration rejected | All | Failure description contains `authentication`, `authorization`, `registration reject`, `attach reject`, `pdu session establishment reject` or Signalling before the failure (log) contains `authentication reject`, `registration reject`, `attach reject`, `pdu session establishment reject` | Registration & Authentication · Authentication/Authorization |
| 84 | Radio link failure | All | Failure description contains `radio link failure`, `t310`, `reestablishment`, `random access`, `rach`, `scg failure`, `scgfailure` or Signalling before the failure (log) contains `radio link failure`, `rlf` | Radio Signalling · Radio link failure |
| | **The service, once the radio is not the cause** | | | |
| 85 | DNS | Data | Failure description contains `dns` or DNS success < 100 % or DNS time > 1000 ms | Server & Protocol · DNS |
| 86 | HTTP or server error | Data | Failure description contains `http`, `server error`, `200 ok` | Server & Protocol · HTTP |
| 87 | TCP connection | Data | Failure description contains `tcp`, `handshake` or TCP round-trip time > 1000 ms | Server & Protocol · TCP connection errors |
| 88 | No downlink packets | Data | Failure description contains `no dl packets` | Data Transport · No DL packets |
| 89 | Packet loss | Data | Failure description contains `packet loss`, `no answer to ping`, `retransmission`, `no answer to hello` or Packet loss > 5 % | Data Transport · Packet loss |
| 90 | High latency | Data | Failure description contains `latency` or Latency (round-trip time) > 150 ms | Data Transport · Latency |
| 91 | Data transfer timeout | Data | Failure description contains `timeout` | Data Transport · Data transfer timeout |
| 92 | NR cell short of resource blocks | Data | Result contains `cutoff` and Radio measured is not empty and NR DL resource blocks used < 25 % | Capacity · Cell overload |
| 93 | Cell short of resource blocks | Data | Result contains `cutoff` and Radio measured is not empty and LTE DL resource blocks used < 25 % | Capacity · Cell overload |
| 94 | Low throughput reported by the provider | Data | Failure description contains `low throughput` | Capacity · Low throughput |
| 95 | NR ping-pong handovers | All | Ping-pong handovers ≥ 1, in NR alone | Mobility · Ping-pong handover (5G - NR) |
| 96 | Ping-pong handovers | All | Ping-pong handovers ≥ 1 | Mobility · Ping-pong handover (4G - LTE) |
| 97 | Low throughput with good radio | Data | Result contains `cutoff` and Radio measured is not empty | Capacity · Low throughput |
| 98 | RTP packet loss | Speech | RTP packet loss > 5 % | Data Transport · Packet loss |
| 99 | Voice failure with good radio | Voice, Speech | Radio measured is not empty | End-to-End · Potential E2E Issue |
| 100 | End-to-end trace required | All | Failure description contains `e2e` | End-to-End · E2E trace required |
| | **The calls none of them explains** | | | |
| 101 | Not identified | All | Every call that reaches it | Indeterminate · Unclear |

## Storage and portability

- **Its rules** and the learning setting are kept in the workspace and travel with the NQ Calls Configuration and NQ Call Tracking (exports, imports, transfers and backups; see [Storage and portability](non-qualified-calls.md#storage-and-portability)); **Default Rules** goes back to those of a new workspace.
- **Its results** are calculated, never imported: the **NQ DT Analyzer RCA Results** and **NQ DT Analyzer RCA Learned** tables of the workspace are calculated again by themselves.
- **App Events:** each save of the rules, with what changed (also the learning switch), among the configuration events of [Non-Qualified Calls](non-qualified-calls.md#app-events-of-the-module).
