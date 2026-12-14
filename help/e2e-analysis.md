# E2E Analysis

E2E Analysis shows what the external sources add to the CDR tests, one sub-module per source. Every view reads the CDRs of the open workspace; the fields of a test (Campaign, Operator…) are those of its CDR.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Open E2E Analysis and choose the selection | [Access and selection](#access-and-selection) |
| Compare tests and generate PowerPoint reports | [Performance Dashboards](#performance-dashboards) |
| Look at the radio of each second of the tests | [Smart Orchestrator](#smart-orchestrator) |
| Look at the core network of the tests: PCG reports, mobility and session events, DRA | [TMA Logs](#tma-logs) |
| Know what is coming | [ETNA KPIs and TWAMP](#etna-kpis-and-twamp) |

## Access and selection

Open **E2E Analysis** in the main tabs (`/e2e-analysis`).

- **Who:** the accounts whose Modules Profile has E2E Analysis (every super-admin without a Modules Profile); see [Super Admin](super-admin.md).
- **Sub-modules:** under **Data Sources & Statistics**, by the part of the network they look at: **Radio** (**Smart Orchestrator**), **Core Network** (**TMA Logs**, **ETNA KPIs**) and **Transport** (**TWAMP**); ETNA KPIs and TWAMP say **Not available yet**.
- **Selection:** **Campaign** and **Operator** (of the Data CDRs; none chosen: every one), then **Apply**. Opening E2E Analysis from the module menu selects Latest campaign. Reloading a dashboard restores the last successfully applied filters, grouping and dashboard for that browser history entry and workspace. Relative campaign choices are evaluated again on reload. A campaign has one label for both NR modes. Choose NSA, SA or All separately. Latest campaign, Latest 2, 3 or 4 campaigns, Previous campaign and All available campaigns use the distinct standard Final campaigns available in those modes, newest first. With All, a quarter counts once even when both modes have it. Previous with no earlier campaign returns no tests. Select Flex or unfinished campaigns explicitly. Filter the campaign list by Standard or Flex and by Final, Weekly or Daily. Search by name and use Select filtered or Clear filtered to change matching campaigns. Empty selection still includes all stages. Weekly and Daily labels identify the stage even when the campaign name is shared. Small operator and NR mode lists have direct buttons. All clears the field. The source statistics load separately so filters and navigation stay available. The two views share the applied campaign and operator selection. Campaign Maps and Operator Maps set the displayed labels and list order. Selecting a shared label includes its aliases, which also share a series. Test CSVs retain original CDR names. Operator series retain Operator Mapping colours across campaigns. Campaign curves follow PPT Designer recency order. On screen, the latest uses 2.2 px and the previous one uses 1 px for two periods. Longer histories use 2.2, 1.7, 1.35 and then 1 px. Expanding the chart keeps the same stroke widths.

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
- **PCG / User Plane:** by CDR, the tests with an IMSI and those with a PCG report; the time between test end (start if end is missing) and its report; by campaign and operator and by PCG node, the mean initial RTT of the server and of the user, the share of DL and UL TCP segments retransmitted and the RATs. Without any test with a report, the dates the PCG exports cover.
- **Mobility During The Tests (AMF / Mobility):**
  - By campaign and operator: tests with events, handovers, service requests, TAUs and pagings per test, the share of failed handovers and service requests, of tests with a failure, and the RAT at their end.
  - **Same cell as the CDR:** the share of tests whose cell of the MME at their end is one of the cells of the test (`Cell_ID`).
  - **Most frequent failures:** each failed event with its cause, and how many tests had it.
- **Sessions During The Tests (SMF / Session Management):** the same for the sessions created and updated and the downlink data notifications.
- **Test detail:** the tests with events, the most failed first (up to 200); a click on a JOIN_ID lists every event and PCG report of its SIM from a minute before to a minute after it: time, source, event, result, cause, node, RAT, cell, TAC and APN. Events outside the test are dimmed and failed ones in red.
- **Diameter Routing Of The Core (DRA):** by DRA node and realm, the remote peers (PCRF, OCS, HSS…), how many are locked and their capability profiles; **Remote peers** lists them with their host, state and addresses.

## ETNA KPIs and TWAMP

- **ETNA KPIs:** the core network KPIs of each test (TCP RTT, losses, retransmissions, jitter, DNS and handshake times) will be read once their delivery is defined, as `ETNA_` fields of the CDR tests.
- **TWAMP:** the active measurements will be shown once their source is defined.

## Performance Dashboards

E2E Analysis opens **Performance Dashboards** on E2E Overview with median bars for available metrics and scatter plots of throughput against transfer and access times. Campaign Comparison shows P10, median and P90 tables. PowerPoint exports these summaries as distribution curves. Each distribution has one dashboard. CDR Performance covers device transfer, access and radio, TCP Performance covers ETNA TCP behaviour, Transport covers device loss and jitter, ETNA delay and TWAMP probes. Core Network requires TMA measurements for every plot, including correlations with device throughput. Without usable TMA measurements it shows a coverage message. When switching dashboards, a progress bar names the requested view until its results are ready. Open **Filters & comparison** to change the selection. **Advanced comparison** contains grouping, operator breakdown, test population, dates, minimum NR SINR and all geography, radio, core and test filters in one section. **Data Sources & Statistics** opens source coverage and event details. The core node filters appear together as PCG / User Plane, AMF / MME / Mobility and SMF / Session Management before APN. The dashboard reads Data CDRs. It initially selects completed FDFS HTTP DL ST tests when those choices exist. Check the selection before comparing reports. A completed transfer may still need campaign-specific qualification, route and tariff exclusions.

- Choose E2E Overview, CDR Performance, TCP Performance, Core Network, Transport, Radio & Core Correlation, Campaign Comparison or Test Explorer. Select the comparison dimension and apply. Split by operator separates operators within each group. Grouping by Operator combines selected campaigns into one series per operator and disables Operator breakdown. To compare campaigns per operator, group by Campaign and choose Split by operator. CDF tables show P5, P10, P50, P90 and P95 with the sample count below each series. Core Network uses PCG when matched, otherwise a matched PGW, SMF or AMF dimension, then operator. Device transfer and access times describe end-to-end performance and cannot identify a gateway by themselves. Quick filters apply immediately. HTTP Tests, HTTPS Tests and UDP Tests match the protocol in transfer names. Streaming, Browsing and Interactivity use Test type where available, falling back to matching test names. A test shortcut replaces the Test and Test type selections and keeps geography. Dark buttons with a check mark indicate exact applied selections. In the City selector, Main Cities selects the available workspace Main Cities without changing geography filters. Choose Apply filters to update the charts. The Main Cities shortcut changes only City. It lights up when City matches the workspace Main Cities available in the CDRs, regardless of either G Level filter. Map area is a separate geographic mapping. Empty filters include every value. Click a filter chip to clear that field or use Reset filters to clear the whole selection. Use Export PowerPoint for a PPTX without saving a Design or Download tests CSV for the applied test rows. NR mode comes from the dataset. Minimum NR SINR uses the average NR PCell SINR.
- Coverage counts precede the population and JOIN_ID filters. TMA includes tests with a measured TMA KPI or a PCG, AMF or SMF node. PCG counts only tests with a PCG node. Common keeps tests with numeric values for every KPI available in this view. Blank groups appear as Unmatched. Limit a comparison to 60 series.
- Hover to read a chart. The marker follows the colour of the series in the readout, including in the expanded view. Toggle series in the legend or export SVG. Choose **Expand** or double-click the plot to open an interactive dialog with a 2% margin on each side. Press Escape, choose **Close** or double-click again to return. CDF curves use the PPT Designer automatic horizontal scale before sampling. The view trims a converged tail once at least 80% of curves exceed 99% and those curves differ by less than 1.5 percentage points. The vertical scale stays at 0–100%. Percentiles use all valid tests. Each scatter metric pair occupies one wide card when there are multiple groups. Each operator and group combination has its own plot with matching axis scales. One checkbox includes the whole pair in the dashboard export, with separate slides per operator. Scatter statistics use pairwise complete tests and Spearman rank correlation. Curves show up to 500 points per series and scatter plots up to 1,000. The warning below 30 tests is a review cue. A correlation does not establish a cause.
- Each gallery card describes the question and its measurements. Select one to apply the filters and open its results. Use the chart group links to jump to a section. Unavailable charts are grouped under the measurements they require.
- **Inspect tests** opens Test Explorer. Search for all or part of a JOIN_ID and sort by transfer speed, longest duration or newest timestamp. The table keeps the column headings visible while scrolling and shows field names on each row on narrow screens. Speed bars compare the current page. Common population applies only to charts and resets to All on entering Test Explorer.
- Choose a scatter point or test row for test fields, coordinates, radio seconds and core events when matched. CSV exports the applied test selection including rows without measurements. Series visibility affects the screen and SVG only.
- Each TMA segment percentage is 100 times retransmitted segments divided by total segments of that direction per test. Missing values and nonpositive denominators give no measurement. ETNA byte ratios and initial TMA RTT have distinct definitions. TWAMP fields here describe matched test context, never a count of independent probe windows.
- **Export PowerPoint → Selected dashboards** starts with the active dashboard. Tick more dashboards or choose **Select all** for all seven chart views. Test Explorer exports rows through CSV. The active dashboard respects Include in PPT. Additional dashboards include every available metric using the same filtered tests and their default grouping. Common population is determined by the active view. Review counts, skipped sections and slide titles before exporting. A completion message lists charts that failed to render. Use the UK - NetCheck E2E BMP Report link for the reusable city report in PPT Designer.
- See [ETNA and TWAMP delivery proposal](e2e-inputs.md) for missing inputs and [PPT Designer](ppt-designer.md#e2e-performance-designs) for the reusable UK - NetCheck E2E BMP Report Design.

### Reading and checking the results

- The quarterly overview lists valid and missing counts for eight reference metrics. Choose a distribution to open its chart in the dashboard that owns it. Apply pending filter edits first. Common population recalculates when you change dashboards.
- **KPI catalogue** lists the source, field or formula, preferred direction and valid count after filtering. Context measures have no general preferred direction. Per-test fields retain their source units unless a unit is shown. Percentiles use linear interpolation. **View samples** lists every test contributing to that chart in pages of 50, including hidden series and trimmed tails. Inspect a row or download the full chart population as CSV.
- **Measured differences and correlations** compares the latest two available campaigns or the groups with the highest and lowest median. Differences use the displayed metric units. The largest adverse change uses P5, P10, P50, P90 and P95. Treat small samples as exploratory.
- In Core Network and Radio & Core Correlation select a PCG to see its cohort beside other identified gateways of the same operator and test. Only the comparison tables relax the PCG filter. Common population is recalculated over that wider pool. The charts and their exports retain the original filters. The tables include cities, median throughput and initial TCP user RTT for NR SINR above 20 dB. Comparable rows require multiple groups in the same campaign, city, RAT, NR mode, 5 dB NR SINR interval and recorded LTE and NR carrier counts. Missing counts form unknown groups. These comparisons do not control for every difference in test conditions.
- Use **Minimum TMA handovers** of 1 for tests with handovers. A minimum of 0 requires a reported count. Leave it empty to include missing counts. NetCheck uses Completed as its qualification criterion. Confirm any additional benchmark rules separately.
- For a complete city report, open **UK - NetCheck E2E BMP Report · Main Cities** in **Reporting** and choose Generate. To automate it, use Schedule in [Reporting](reporting.md#schedule-and-email), choose the filters and areas, select PowerPoint, set Quarterly and choose the day and time. Preview the report before enabling automatic generation. Email delivery is optional.

See the [acceptance checklist](e2e-delivery.md) for dashboard checks and the QBM reference index.
