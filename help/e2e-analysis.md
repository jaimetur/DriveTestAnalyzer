# E2E Analysis

Follow each Data test along its whole path: what the device measured, the radio that carried it and the core network behind it. Compare operators, campaigns and gateways in the dashboards, then open a single test to see its seconds and its core events.

> [!NOTE]
> **It works with the CDRs alone.** Throughput, access times and signal come from the Data CDRs. Smart Orchestrator Logs add the radio of every second and TMA Logs add the core network; a chart without its source says which one it needs.

## Presentation & Guide

```presentations
e2e-analysis
guide:e2e-analysis.md
```

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Know which source gives each measurement | [The sources](#the-sources) |
| Open E2E Analysis | [Access](#access) |
| Choose campaigns, operators and tests | [Choose the tests](#choose-the-tests) |
| Compare operators, campaigns or gateways | [Performance Dashboards](#performance-dashboards) |
| <span class="guide-sub">↳ Change how the charts are grouped</span> | <span class="guide-sub">↳ [Filters and comparison](#filters-and-comparison)</span> |
| <span class="guide-sub">↳ Read curves, scatter plots and percentiles</span> | <span class="guide-sub">↳ [Read the charts](#read-the-charts)</span> |
| <span class="guide-sub">↳ Check the figures behind a chart</span> | <span class="guide-sub">↳ [Check the evidence](#check-the-evidence)</span> |
| Find out whether a gateway is slower | [Compare gateways](#compare-gateways) |
| See what happened in one test | [Test Explorer](#test-explorer) |
| Take the results to PowerPoint or CSV | [Export](#export) |
| Generate the quarterly report of the Main Cities | [Quarterly report](#quarterly-report) |
| Look at the radio of each second of the tests | [Smart Orchestrator](#smart-orchestrator) |
| Look at the core network of the tests | [TMA Logs](#tma-logs) |
| Know what is coming | [ETNA KPIs and TWAMP](#etna-kpis-and-twamp) |
| Fix an empty chart or view | [Troubleshooting](#troubleshooting) |

## The sources

| Part of the path | Source | What it adds | Where it is loaded |
| --- | --- | --- | --- |
| Device | Data CDR | Throughput, transfer and access times, LTE and NR signal, packet loss | [Workspace → Data Ingestion](workspace-management.md#data-ingestion) |
| Radio | Smart Orchestrator Logs | Every second of the capacity tests, carrier by carrier | [Smart Orchestrator Logs](workspace-management.md#smart-orchestrator-logs) |
| Core network | TMA Logs | The report of the gateway (PCG), mobility (AMF), sessions (SMF) and Diameter routing (DRA) | [TMA Logs](workspace-management.md#tma-logs) |
| Core network | ETNA KPIs | TCP round trip, retransmissions, gaps and flight size | Not available yet |
| Transport | TWAMP | Active delay, loss and jitter probes | Not available yet |

- **How they join:** each source is matched to the test by its `JOIN_ID`, or by its SIM, address and time. The fields of a test (Campaign, Operator, City…) are always those of its CDR.
- **Who has core data:** only the SIMs of the core network of TMA can have `TMA_` fields.

## Access

- **Open it:** **E2E Analysis** in the main tabs (`/e2e-analysis`).
- **Who:** the accounts whose Modules Profile has E2E Analysis, and every super-admin without a Modules Profile (see [Super Admin](super-admin.md)).
- **Two areas**, at the top of the page:
  - **Performance Dashboards:** KPI comparisons, the detail of a test and PowerPoint. The page opens here.
  - **Data Sources & Statistics:** the coverage of each source, the radio logs and the core events.

## Choose the tests

Both areas share the campaigns and operators applied.

- **Latest campaign by default:** opening the module from its tab starts on the latest campaign. Reloading the page brings back the last selection applied.
- **Relative campaigns:** Latest campaign, Latest 2, 3 or 4 campaigns, Previous campaign and All available campaigns. They count the standard Final campaigns, newest first, and are worked out again at each visit.
- **Campaign list:** filter it by Standard or Flex and by Final, Weekly or Daily, search by name, and use **Select filtered** or **Clear filtered**. Flex and unfinished campaigns are chosen by hand.
- **NR mode:** NSA, SA or both. A campaign has one label for both modes, and a quarter counts once.
- **Names and colours:** those of [Campaign Maps and Operator Maps](workspace-config.md). A label includes all its aliases. The CSV files keep the names of the CDR.

> [!TIP]
> **Nothing chosen means everything.** An empty filter includes every value. Click a filter chip to clear that field, or **Reset filters** to clear them all.

## Performance Dashboards

Each dashboard answers a question. Click a card to open it with the filters applied.

| Dashboard | Question | What it shows | Needs |
| --- | --- | --- | --- |
| **E2E Overview** | What do the available measurements show? | Medians of every KPI, and throughput against transfer and access times | Data CDR |
| **CDR Performance** | What did the device measure? | Transfer and access times, LTE and NR signal | Data CDR |
| **TCP Performance** | What limits TCP? | Flight size, gaps and retransmissions | ETNA |
| **Core Network** | Do gateways differ? | Initial round trip, retransmitted segments, mobility and session events | TMA Logs |
| **Transport** | Where is delay visible? | Packet loss and jitter of the device, TCP delays and probes | Data CDR, ETNA, TWAMP |
| **Radio & Core Correlation** | Does signal track speed? | Throughput against RSRP, SINR and core events | Data CDR, TMA Logs |
| **Campaign Comparison** | What changed over time? | P10, median and P90 of each campaign | Data CDR |
| **Test Explorer** | What happened in one test? | The list of tests and the detail of each one | Data CDR |

It starts with the completed **FDFS HTTP DL ST** tests of the latest campaign. Check the chips next to **Filters & comparison** before comparing results.

### Filters and comparison

- **Main filters:** Campaign, Operator, City, Test and NR mode. **Apply filters** updates the charts.
- **Quick filters** apply at once:
  - HTTP Tests, HTTPS Tests, UDP Tests, Ping, Video Streaming, Browsing and Interactivity replace the test chosen and keep the geography.
  - **Main Cities** changes only the City, to the [Main Cities](workspace-config.md) of the workspace.
  - A dark button with a check mark is the selection applied.
- **Cascading lists:** each list offers the values that match the other filters. What is already chosen stays visible, so it can be removed.
- **Advanced comparison:**
  - **Group charts by:** Operator, Campaign, NR mode, city, RAT, vendor, gateway and more.
  - **Operator breakdown:** **Split by operator** keeps each operator apart within the groups. To follow each operator over time, group by Campaign and split by operator.
  - **Include tests with:** every CDR test, those with a source (TMA, ETNA, TWAMP), or **Common across available KPIs**, the tests with every KPI of the view.
  - **More filters:** dates, minimum NR SINR, TMA handovers, geography, vendor, RAT and the nodes of the core.

### Read the charts

- **Curves:** the share of tests at or below each value. The further right, the higher the values. The table below gives P5, P10, P50, P90 and P95 with the number of tests.
- **Campaign curves:** the latest campaign has the thickest line.
- **Scatter plots:** one point per test and one plot per group, all with the same scales. The table gives the Spearman correlation. A correlation is not a cause.
- **Legend:** click a name to hide or show it.
- **Larger view:** **Expand**, or a double click on the chart. Escape closes it.
- **Percentiles use every valid test.** A curve draws up to 500 points and a scatter plot up to 1,000.

### Check the evidence

- **Which tests have supporting measurements?** How many of the filtered tests each source covers.
- **KPI catalogue:** the source, the field or formula, the better direction and the valid tests of each metric.
- **Quarterly overview** (E2E Overview): eight reference metrics with their valid and missing tests, each one a link to its chart.
- **Measured differences and correlations:** the latest campaign against the previous one, or the best group against the worst, at P10, P50 and P90.
- **View samples**, on each chart: the tests behind it in pages of 50, to inspect or download.
- **Charts without measurements:** listed at the end of the page with the source each one needs.

> [!WARNING]
> **Fewer than 30 tests is a small sample.** Those groups are marked: take their differences as a hint, never as a result.

### Compare gateways

Open **Core Network** and group the charts by PCG, or choose a PCG in **Advanced comparison**.

1. **Performance by PCG** gives the tests, the median throughput and the initial round trip of each gateway.
2. **Geographic distribution by PCG** shows whether a gateway serves other cities.
3. **Comparable radio conditions** compares gateways only within the same campaign, city, RAT, NR mode, carriers and 5 dB band of NR SINR.
4. With a PCG chosen, **Selected PCGs vs other PCGs of the same operator** puts it beside its peers.

A gateway that stays behind under comparable radio is worth checking. These tables do not control every difference between tests.

### Test Explorer

- **Find a test** by all or part of its `JOIN_ID`, or order the list by throughput, duration or date.
- **View** opens its detail: the CDR measurements, the radio seconds and the core events matched with it.
- **Radio timeline** and **Core events** open the same test in [Smart Orchestrator](#smart-orchestrator) and [TMA Logs](#tma-logs).
- **From a chart:** click a point of a scatter plot, or use **View samples** → **Inspect**.

### Export

- **Export PowerPoint:**
  1. Tick the dashboards to include, or **Select all**. The current one takes the charts with **Include in PPT** ticked.
  2. Or choose another content: a section such as City Performance, or the Full Quarterly Report.
  3. Review the slides and their titles, then **Export PPTX**. A message says whether a chart could not be drawn.
- **Download tests CSV:** every test of the selection, also those without measurements.
- **SVG:** one chart, from its card.

## Quarterly report

The report of the quarter is a Design, so it is prepared once and generated again for each campaign.

- **One deck with every Main City:** **E2E NetCheck BMP Report · Main Cities** in [Reporting](reporting.md#e2e-netcheck-bmp-report-main-cities). Choose **Generate**, or schedule it every quarter (see [Schedule and email](reporting.md#schedule-and-email)).
- **Change its slides:** the **E2E - NetCheck BMP Report** Design in [PPT Designer](ppt-designer.md#e2e-performance-designs).

Campaign-specific exclusions (routes, tariffs) are not applied on their own: check them before sharing the report.

## Smart Orchestrator

**Data Sources & Statistics → Radio.** Every second of the capacity tests, read from the [Smart Orchestrator Logs](workspace-management.md#smart-orchestrator-logs). A test in several datasets takes its seconds from the newest one.

| Panel | What it shows |
| --- | --- |
| Figures | The CDR tests with seconds, the seconds and the datasets |
| Coverage | By campaign and operator, how many tests have their seconds |
| KPIs | By operator and direction: mean throughput with its P10 and P90, carriers in use, share of seconds with NR, and RSRP and SINR of the main LTE and NR cells |
| Carrier aggregation | The downlink throughput each LTE and NR carrier gives |
| Test detail | The tests with most seconds (up to 200). Click a `JOIN_ID` to draw its total, LTE and NR throughput with the LTE signal |

## TMA Logs

**Data Sources & Statistics → Core Network.** The core network matched with the tests. Each panel shows when the [TMA Logs](workspace-management.md#tma-logs) have its source. Point at a log name to read its role in 4G and 5G.

| Panel | What it shows |
| --- | --- |
| Coverage | By campaign and operator, the tests with a PCG report, AMF events and SMF events |
| PCG · User Plane | The tests with a report and how far in time it is; the initial round trip to the server and to the user, the segments retransmitted and the RAT, by campaign and by node |
| AMF · Mobility | Handovers, service requests, tracking area updates and pagings per test, the share that failed and the most frequent causes |
| SMF · Session Management | Sessions created and updated, downlink data notifications, the share that failed and their causes |
| Test detail | The tests with events, the most failed first (up to 200). Click a `JOIN_ID` to list every event of its SIM, from a minute before the test to a minute after it |
| DRA · Diameter routing | The realms and remote peers (PCRF, OCS, HSS…) of each node, those locked and their addresses |

- **Same cell as the CDR:** the share of tests whose cell in the core is one of the cells of the test. A low share points to a wrong match.
- **In the list of events,** those outside the test are dimmed and the failed ones are red.

## ETNA KPIs and TWAMP

- **ETNA KPIs:** TCP round trip, losses, retransmissions, jitter, DNS and handshake times of each test. They fill TCP Performance once their delivery is defined.
- **TWAMP:** active delay, loss and jitter probes of the transport. They complete Transport once their source is defined.
- **What the providers need to send:** the [ETNA and TWAMP delivery proposal](e2e-inputs.md).

## Troubleshooting

| What you see | Why, and what to do |
| --- | --- |
| **No tests match this selection** | Two filters exclude each other. Clear one, or use **Reset filters** |
| Core Network asks for TMA Logs | No test of the selection has a core report. Check their dates and coverage in [TMA Logs](#tma-logs), or change the campaign |
| TCP Performance is empty | It needs ETNA. Use CDR Performance for transfer and access times |
| A list does not offer a value | It does not match the other filters. Clear the most restrictive one |
| **Operator breakdown** is disabled | The charts are already grouped by operator. Group by Campaign to split by operator |
| A test has no radio seconds | Smart Orchestrator covers the capacity tests loaded. See its coverage table |
| The figures do not match another report | Compare the filters, the NR mode and the number of valid tests of both |

## Good to know

- **Definitions that look alike:** the initial round trip of TMA and the round trip of ETNA are different measurements. The TMA retransmissions count segments; those of ETNA will count bytes.
- **Handovers:** a **Minimum TMA handovers** of 1 keeps the tests with handovers. Empty includes the tests without a count.
- **Limits:** up to 60 series per comparison.
- **Checks of the module:** the [acceptance checklist](e2e-delivery.md), with the reference index of the quarterly report.
