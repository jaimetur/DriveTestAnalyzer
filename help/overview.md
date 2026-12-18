# Product overview

DriveTest Analyzer turns processed CDR datasets into interactive KPI analysis, reusable charts and template-driven PowerPoint reports. It is a multi-user application: datasets, generated output, Auto-calculated Fields and Report Templates are isolated by workspace, while users and access permissions are shared configuration.

> [!NOTE]
> **Workspace ownership.** Open the intended workspace before selecting datasets, methodologies or templates. Application Config and user accounts have a separate global scope.

> [!TIP]
> **Choose an analysis workflow.** Use CDR Analysis for one CDR, Builders for ad-hoc exploration, PPT Designer for a complete template, Scoring & GAP Analysis for scoring comparisons and Network Insights for radio quality, sites and spectrum.

To present the tool to an audience, every presentation of DriveTest Analyzer is in [Product Presentations](presentations.md).

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| See the whole workflow, from the CDRs to the report | [End-to-end workflow](#end-to-end-workflow) |
| Find my way around the header and the modules | [Header and navigation](#header-and-navigation) |
| Load CDRs into a workspace | [Workspace](#workspace) |
| Score the operators and find the GAPs | [Scoring & GAP Analysis](#scoring-gap-analysis) |
| Compare the networks of the operators | [Network Insights](#network-insights) |
| Find out whether the device, the radio or the core network held a test back | [E2E Analysis](#e2e-analysis) |
| Follow up the calls that fail | [Non-Qualified Calls](#non-qualified-calls) · [Root Cause Analysis](#root-cause-analysis) |
| Build PowerPoint reports and send them | [PPT Designer](#ppt-designer) · [Reporting](#reporting) |
| Know what each role can do | [Roles at a glance](#roles-at-a-glance) |

## End-to-end workflow

1. Sign in and open a workspace.
2. Upload Data, Voice or Speech CDRs from **Workspace**.
3. Confirm the detected input type (and, for CDRs, the NR Mode) and wait for processing to finish.
4. Optionally map the Vendor of the CDRs from Multivendor Mappings and Network Inventories.
5. Create or open a saved **PPT Designer** to analyse a complete template interactively, reuse prepared selections and generate its PowerPoint. Use **CDR Analysis**, **Chart Builder** or **Query Builder** for focused exploration. Use **Reporting** to build reports with the parts you choose of every module, generate them on demand or on their schedule and email them.
6. Follow PPT preparation and generation in the status bar of the header and **PPT Generation Jobs**.
7. Use **Scoring & GAP Analysis** for saved NetCheck scores and GAP reference operator comparisons across selected CDRs and Split by levels; CDR processing also queues default Operator scoring when compatible companion CDRs are available. See [Scoring & GAP Analysis](scoring-gap-analysis.md).
8. Use **Network Insights** to compare RSRP and SINR, map weak-coverage and high-interference areas and review sites, spectrum and network deployment. See [Network Insights](network-insights.md).
9. Use **Non-Qualified Calls** to review every call and test that did not complete in the ready CDRs: summarise them, compare the NQ rate of each campaign and operator, find their root causes and follow each one up in the NQ Analysis Center (status, team, analyst, root cause and comments) until it is closed. See [Non-Qualified Calls](non-qualified-calls.md).
10. Ask the workspace in your own words in the [AI Assistant](assistant.md): it answers with the calculations of the modules and shows how it calculated every figure.
11. Report the bugs you find in the tool, suggest improvements and ask for new features, with their screenshots and files, in [Ticket Center](ticket-center.md), and follow them until they are resolved.
12. Use **App Logs** for traceability and **Admin** for shared configuration.

## Header and navigation

The header is available throughout the authenticated application.

- **Workspace badge** shows the active workspace and its disk usage, measured in the background and kept between restarts (`…` until a new workspace is first measured).
- **Workspace selector** switches directly to another accessible workspace.
- **Username button** opens the password-change dialog.
- **Help Home** is the default page after login.
- **Readme** shows the product and deployment quick start.
- **Changelog** shows release history.
- **Help** opens this detailed guide.
- **App Logs** opens operational events for the active workspace.
- **Config** opens application-wide runtime settings for `user-editor`, `admin` and `super-admin`.
- **Workspace Config** opens workspace-owned mapping and methodology panels for authorised roles (the PPT Templates are in PPT Designer).
- **Admin** opens user, portability, database and dataset administration tools according to the signed-in role.

## Application and workspace configuration

**Application Config** controls runtime settings shared by every workspace. The dedicated **Workspace Config** page groups Main Cities, Mappings & Reference Data (Operator, Vendor and Campaign Maps, Map Areas, Spectrum Holdings, Serving Networks and the CDR Field Dictionary), Auto-calculated Fields and Scoring & GAP Analysis Setup for the active workspace. These are separate scopes: changing a workspace template or chart mapping does not change application runtime settings. See [Application Config](app-config.md) and [Workspace Config](workspace-config.md).

## Background tasks and the status bar

Long operations continue while the user navigates between modules or signs out. This includes ingestion and mapping, Auto-calculated Field materialization, combined-table recreation, workspace duplication/deletion/cache clearing, PPT preparation and model warming, PowerPoint generation, backup, import, export and server transfer.

The status bar of the header counts the tasks running and queued from any application page (and, for admins and super-admins, the CPU, memory and disk the tool uses). Selecting it opens a panel whose cards group the live tasks by execution context, with their label, detail, percentage, elapsed time and progress bar (see [Status bar and background tasks](web-interface.md#status-bar-and-background-tasks)):

- **Yellow — Active workspace**: work attached to the workspace currently open in the browser.
- **Blue — Other workspaces**: work that continues for other workspaces after the user switches away from them, in one card, each task under the name of its workspace.
- **Red — Server**: deployment-wide work such as portable-package and server-transfer operations.

Cards identify the real active preparation or rendering task. An **Interrupt task** action appears when the job supports cancellation.

Cards can be minimized without interrupting their tasks, retain that state while moving between modules or reloading the page, refresh automatically, and retain a completed task briefly so its final state is visible before the card disappears. Persistent generation jobs remain available in their module table after the floating notification closes.

Workspace data jobs run on the server in this order: Vendor Mappings and Regions, Clusters and Vendors polygons by ID, other datasets by ID, combined CDR table recreation, then Auto-calculated Field materialization. One data job runs per Workspace at a time. The server also caps total background concurrency to leave an interactive CPU available.

Queued and processing datasets can be stopped individually or with **Stop All**; large CDR workers run in lower-priority processes and respond to the same Stop request.

## Workspace

Workspace is the entry point for data and storage management.

### Workspaces Management

- Create, open, close, rename, duplicate and delete workspaces.
- Review the current size of each workspace.
- Control workspace access when authorised.
- Keep databases, uploaded files and generated outputs isolated.

### Data Ingestion

- Upload `CSV`, `XLS`, `XLSX` and `XLSM` files (and `KMZ`, `KML`, `GeoJSON`, `JSON` or zipped shapefiles for network inventories and polygons).
- Review the proposed type for every file in a batch.
- Import CDR-Data, CDR-Voice, CDR-Speech, Layer3 Logs (the parsed drivetest logs of each campaign), the CA Appendix (the Carrier Aggregation details of each test), Multivendor Mappings, Network Inventories or generic datasets.
- Optionally apply ready Multivendor Mappings and Network Inventories while a CDR is processed.

### Queue and Status

- Follow processing progress.
- Filter the queue by dataset type.
- Preview processed rows with searchable, Excel-style column filters.
- Open eligible datasets in CDR Analysis.
- Stop, retry or delete work.
- Apply, clear and reapply vendor mappings.

### Auto-calculated Fields and combined CDR tables

- Create, edit, duplicate, delete, import and export Auto-calculated Fields from their panel in Workspace Config, a card per field with its CDR types and the state of their tables, the values it gives in the CDRs and where it is used, with rules built from a field, an operator and values (or a formula), checked while they are edited and tried on the CDRs before saving.
- A field is applied only to the CDR types selected in **Applies to**.
- **Save** saves one field and updates its column in the CDR tables in the background; importing or **Re-materialize All Fields** starts a background job too. The CDR Tables Updates card shows its percentage and completion state.
- Existing combined `CDR-Data`, `CDR-Voice` and `CDR-Speech` tables appear in their own card of Datasets, below the Final, Weekly and Daily CDRs. They include the Final CDRs and the Weekly and Daily CDRs that no Final CDR replaces yet (see [CDR Stage](workspace-management.md#cdr-stage-final-weekly-and-daily)). Preview them with the same filters as individual CDRs.
- Use the circular **Recreate** action when a combined table needs rebuilding. It restores missing individual persisted rows from their source file when possible, then verifies contributed and total row counts.

Example: upload `NetCheck_CDR_Data_2026_Q2.xlsx`, confirm **CDR-Data**, wait for **Processed**, then use **Show Analysis** or select it from Reporting.

## CDR Analysis

CDR Analysis analyses one processed CDR at a time.

### Analysis Controls

- Select a processed Data, Voice or Speech CDR.
- Choose one or more numeric KPIs.
- Apply adaptive categorical and date filters.
- Select comparison aggregations supported by the dataset.
- Use **Update Analysis** to calculate the requested view.
- Open the persisted dataset preview.

### Dataset Summary

- Shows the active dataset and filtered sample count.
- Presents headline KPI cards and percentile scorecards.
- Keeps the analytical context visible before export.

### Charts and Scorecards

- CDF curves show KPI distributions.
- Group benchmarks compare aggregation values.
- Metric cards summarise each selected KPI.

### Processed Metrics

- Shows the filtered and aggregated records behind the design.
- Supports Word and PowerPoint exports of the active analysis.

## Scoring & GAP Analysis

Scoring & GAP Analysis calculates NetCheck scores from the ready Data, Voice and Speech CDRs of one NR Mode, or of both side by side with **NSA vs SA**, grouped by Operator and optional Vendor, Region, City or Campaign, and compares every operator with a reference operator (the GAP). Results are saved with the workspace and offer eight tabs: Summary, Scoring Charts, Scoring Tables, Country Areas, Scoring Trends, GAP Analysis, Points Lost (where the points go, per KPI, area, Vendor and site) and Methodology Impact (two methodologies face to face), in the colour theme each user chooses, also in the CSV, PowerPoint and Word exports. Named scoring methodologies are managed in Workspace Config. See [Scoring & GAP Analysis](scoring-gap-analysis.md).

## Network Insights

Network Insights analyses the radio fields of the selected Data, Voice and Speech CDRs of one NR Mode:

- **Overview** cards per Operator with median RSRP/SINR, low-coverage and high-interference shares, observed eNodeBs and changes between the two latest campaigns.
- **RF Quality** CDFs and quality-class tables, grouped by Campaign, Region, City or CDR type.
- **Coverage & Interference Maps** with grid cells coloured by quality class and ranked weak areas.
- **Sites & Density**, **Spectrum** and **Network Deployment** from observed cells, Spectrum Holdings and the uploaded Vodafone/Three cell inventories.

See [Network Insights](network-insights.md).

## PPT Designer

PPT Designer is the main analysis module and the complete template-driven workflow behind DriveTest Analyzer. A saved Design binds a name and NR Mode to a workspace Report Template, filters, hidden fields, slide comments and an optional saved Dataset Universe. Scope, selected Data/Voice/Speech CDRs and dates can be applied temporarily or saved independently from filters.

The definition can be opened repeatedly, duplicated, exported or moved with its workspace without copying source rows into it.

### PPT Designs

- Create, open, rename, duplicate, export, import, close and delete workspace PPT definitions.
- Choose NSA or SA before selecting a compatible Report Template.
- Open the definition editor or enter the prepared viewer directly from the PPT library.
- Preserve the last open Design and page position within the browser session.

### PPT Scope & Filters

- Choose the **Campaign** (any campaigns, **Latest campaign**, **Latest 2 campaigns**, **Latest 3 campaigns**, **Latest 4 campaigns**, **Previous campaign** or **All available campaigns**): it chooses the Data, Voice and Speech CDRs of the Design's NR Mode that the combined CDR tables include, listed under **CDRs Used**; then compare operators or persisted vendor mappings.
- Use automatic date bounds and synchronized default filters for Campaign, Operator, Vendor, Market, Region, City, RAT, Session Type and Call Status, each listing the values of every CDR of the NR Mode that the other filters leave.
- Resolve Region, City, RAT and other known fields through ordered source-column aliases, with the supported priority visible in a tooltip.
- Add any selected-CDR column or applicable Auto-calculated Field as an extra filter.
- Apply, save, reload or clear the Scope, dates and filters together with the controls below the filter panels; Save Filters also applies them.

### Preparation and reuse

The module prepares a **Filtered Universe** once and reuses it across every template chart. Its selection metadata contains counts, facets and reproducible SQL predicates; chart queries read the columnar copies of its CDRs. Preview manifests and versioned Canvas models kept in memory avoid rebuilding unchanged work when a Design is opened again.

Preparation runs when a user opens, refreshes or exports a Design, and while the server is idle the warm-up prepares every Design and PPT Template. A Design prepared and the charts already drawn are kept in memory and in the cache folder of the workspace, so after a restart they open at once. Chart models are built when viewed or requested for export: DuckDB groups the rows of the aggregated charts on the columnar copies of the CDRs, and a per-CDR column cache in memory lets other CDRs, dates and filters reuse the same reads. One global gate permits only one explicitly requested PPT dataset-preparation phase at a time. Opening a workspace removes the PPT caches earlier versions wrote on disk.

Status cards distinguish data loading, queued data, chart rendering, queued charts, Ready, missing charts and failures. The status bar of the header shows the same work while users move between modules.

### View PPT

- Convert every template Slide into a navigable 16:9 screen and place charts using its stored Layout geometry.
- Navigate slides, expand a chart, zoom and pan its Canvas model, refresh it and move between charts without regenerating the complete Design.
- Open the exact chart-filtered rows with server-side pages, Excel-style column filters and CSV download.
- Edit slide comments, run timed Presentation mode and reopen synchronized filters from a floating panel.
- Open Auto-calculated Fields or the exact template row when the current role permits it.

### Generate PPT and review results

**Generate PPT** uses the exact applied definition and continues as a background job. Completed jobs retain their CDRs, dates, scope, filter snapshot, comments, PPTX, PNGs, tooltips and Canvas models under `output/reports/ppt-designs`. **PPT Generation Jobs** supports download, chart access, stop, retry, relaunch and deletion. **Charts Panel** filters completed jobs and reopens their charts in the same expanded viewer, including the historical chart dataset.

The operational guide is [PPT Designer](ppt-designer.md). Template creation, columns, structural slides, supported chart types, filters, aggregations, legends, layouts and colours are documented once in [PPT Designer → Report Template reference](ppt-designer.md#report-template-reference).

## Non-Qualified Calls

Non-Qualified Calls follows Network Insights in the main tabs. It lists every Voice and Speech call and every Data test whose result is not Completed (Failed, Dropped, Cutoff…) in the ready CDRs of the workspace, summarises them by service, result, status, team, failure classification and Operator with drill-down into the calls, shows the NQ rate of each campaign and operator, and is an NQ Analysis Center: the teams follow each call up through its General (activity), RCA, Failure Details, Analysis, Implementation and Planning sections, with a Root Category and Root Cause recommended from the DT Analyzer RCA, the NetCheck RCA, the RadioLogs RCA results and previous decisions, a status that follows the phases by customizable rules or is set by hand, a responsible team, an analyst, the workspace's own customizable fields and lists and a shared, traceable comment thread, while designs follow the lifecycle, the phases and the agreement of the root cause sources. Each call is identified by its `JOIN_ID`, so its analysis is shared by the Daily and Final CDRs that contain it. The follow-up exports to Excel and travels with workspace packages, transfers and backups. On a new deployment it is in the Non-Qualified Calls and All Modules profiles, and Super Admin → Modules Profiles chooses who sees it. See [Non-Qualified Calls](non-qualified-calls.md).

## E2E Analysis

E2E Analysis follows each Data test along its whole path: what the device measured, the radio of every second (Smart Orchestrator Logs) and the core network behind it (TMA Logs). Its Performance Dashboards compare operators, campaigns, NR modes and gateways, and lead from any chart to a single test. See [E2E Analysis](e2e-analysis.md).

## Reporting

**Reporting** keeps **reports**, each one PowerPoint and Word document with the chosen parts of Scoring & GAP Analysis, Network Insights, Non-Qualified Calls, PPT Designer and CDR Analysis, under common filters and with the Campaigns of each section. Its **Reports** tab lists them as cards: **Generate** builds a report now, and its schedule generates it on its own once or on a daily, weekly or monthly schedule and emails its files with a description of each one. Its **History** tab lists every report generated, with its files and its page-by-page preview. It is available to every user whose Modules Profile includes it (Super Admin → Modules Profiles). See [Reporting](reporting.md).

## Chart Builder

Chart Builder creates temporary, ad-hoc charts without generating a report.

- Choose the CDR Type first: Data, Voice or Speech.
- Select one or more processed datasets of that type.
- Configure Chart Title, Chart Type, KPI, Filters, Rows, Columns, Legend and Legend Position.
- Use searchable single-select and ordered multi-select controls.
- Inspect the parsed filter and aggregation expressions.
- Regenerate the preview automatically as the definition changes.

Example:

```text
CDR Type: Data
Datasets: 2026-Q1 and 2026-Q2
Chart Type: CDF Line
KPI: Mean_Data_Rate
Filters: Test_Result = Completed; Operator IN (VF, 3, EE)
Rows: Operator
Columns: Campaign
Legend: Campaign
```

## Query Builder

Query Builder runs read-only SQL against selected, processed Data, Voice and Speech CDRs in the active workspace. Open it from **Builders → Query Builder**.

- Use **Assistance Mode** to select sources, output fields, filters, sorting and a row limit; the SQL preview updates as you work.
- Use **SQL Mode** to write a custom statement against the selected CDR views. You can return to Assistance Mode when the SQL matches its supported controls.
- Run the query to inspect paginated results, filter result columns, copy the visible page or export all filtered rows as CSV.
- Save and reopen reusable queries. **Clear Query** resets the current editor and results without deleting saved queries.

For the full workflow and SQL rules, see [Query Builder](query-builder.md).

## AI Assistant

The AI Assistant answers questions about the active workspace asked in natural language, in any language, in a chat: the scoring of the operators with any split and filter (calculated as a Saved Scoring of the same selection), the saved Scoring results, the Non-Qualified Calls, the campaigns and methodologies of the workspace and how the tool works. It uses the AI engines enabled in Super Admin → AI Comment Writers (Kiro CLI or Claude) and only reads. Before anything is sent to the engine, every name of an operator, vendor, region, cluster, city, campaign, methodology or workspace is replaced by a code, and the real names are put back in the answer; every figure must come from a calculation of the tool, each answer shows how it was calculated and exactly what was sent, and a glossary of the workspace, fed by the suggestions of users and kept in Workspace Config, tells it what the data does not. See [AI Assistant](assistant.md).

## Ticket Center

Ticket Center collects the bugs, improvements and new features users ask for in the tool. Each ticket has a type (Bug, Improvement or New Feature), a title, the module it is about, a priority from P1 (Critical) to P5 (Trivial), a description and screenshots and files pasted, dropped or chosen, and keeps the version of the tool and the date it was opened with. Its page shows a timeline of comments and changes; its reporter edits it and changes its priority, and only super-admins attend it: its status (New, In Progress, Waiting for Info, Resolved, Closed or Rejected), who handles it and the version that fixes it. Its design counts the tickets by type and status, the open ones by priority and module, and those created and resolved each day, week, month, quarter or year. It opens without a workspace and is in every Modules Profile. See [Ticket Center](ticket-center.md).

## Root Cause Analysis

Every Non-Qualified call gets its root cause from several sources compared side by side: the DT Analyzer RCA, the NetCheck RCA of the CDR, the RadioLogs RCA and the analysts, translated onto one Root Cause Catalog per workspace, with a recommended root cause and the Root Cause Sources and Root Cause Analysis panels of Non-Qualified Calls. See [Root Cause Analysis](root-cause-analysis.md).

### DT Analyzer RCA

The DT Analyzer RCA finds the Root Category, Root Cause and root domain of every call from the data of its CDR, the network around it in the Network Inventory and its Layer3 Logs, by rules each workspace can change (the first that holds decides), with its evidence and confidence, and can learn from the decisions of the analysts. See [DT Analyzer RCA](dt-analyzer-rca.md).

### RadioLogs RCA

RadioLogs RCA finds the root cause of each failed or dropped call in the radio logs of the drive test. Its pipeline, set up per workspace in **Workspace Config → RadioLogs RCA** (on another machine or on this server, every night or as the logs arrive), downloads the logs of the failed calls day by day, measures the radio each side had before the failure, classifies the call and imports the results into Non-Qualified Calls, beside the DT Analyzer RCA and the NetCheck RCA, and its Layer3 Logs into a dataset per campaign. **RadioLogs RCA Logic** keeps the versions of its logic, compares their results on the days already processed and lets its editors publish new ones. See [RadioLogs RCA](radiologs-rca.md).

## App Logs

App Logs displays workspace events and live output from the running server. It separates the person associated with an event from the user or system that executed it. See [App Logs](app-logs.md) for filters and scope.

## Administrator Config

The **Admin** tab opens Administrator Config for `admin` and `super-admin` roles: Import / Export / Transfer (only super-admins import packages) and Datasets Management. See [Administrator Config](administrator-config.md).

## Super Admin

The **Super Admin** tab, for the `super-admin` role only, manages the users and their access (Users, Modules Profiles, Workspace Groups and Access Requests), Interface Settings, the Help Presentations, AI Comment Writers and Database Management, and resets the application. See [Super Admin](super-admin.md).

### User management

- Create, rename, enable, disable and delete users.
- Reset passwords.
- Assign roles and workspace access where permitted.
- Choose the main modules each user sees with **Modules Profiles** and the workspaces they open with **Workspace Groups**, for several users at once.

### Workspace Config

- Manage workspace Main Cities, Mappings & Reference Data and scoring methodologies on the dedicated Workspace Config page, and the PPT Templates in PPT Designer.
- Use the **Modules & Sections** tab at the edge of the window (left on large screens, right on smaller ones), the **Menu** on small screens or the floating section bar to reach the required configuration panel.
- Open a workspace to manage its templates and chart mappings.

See [Workspace Config](workspace-config.md) for panel operations and portability.

### PPT Templates Editor

- Edit cells in a scrollable grid.
- Validate filter syntax immediately.
- Use searchable assistance and the shared Filter Builder.
- Preview chart data or a generated chart.
- Apply temporary preview values back to the in-memory row with **Update Template**.
- Save atomically; saved cells then clear their change highlighting.

The complete authoring specification, examples and supported chart catalogue are in [PPT Designer → Report Template reference](ppt-designer.md#report-template-reference).

### Import / Export / Transfer

- Export the active workspace's Designs, PPT Templates, Operator/Vendor Mappings & Colors, Auto-calculated Fields, accessible workspaces or a Full Environment.
- After choosing Full Environment, press Export or Transfer to select which workspaces belong to that operation's package.
- Inspect an import before overwriting configuration or workspaces.
- Design, template, Operator Mapping and Auto-calculated Field packages select the source workspace automatically when a workspace with the same name exists; additional accessible workspaces can also be selected.
- Transfer authorised content directly to another server.
- Request content from another server, which creates the package for this server to download: for a server that cannot be reached from outside.
- Follow package creation, transmission, reception and import progress.
- Recover or delete complete, unimported transfer packages.

### Database Management

- Use **Backup Protection** for on-demand or scheduled ZIP backups. It offers independent Application database, Workspace Database, Designs, PPT Templates, Operator/Vendor Mappings & Colors, Auto-calculated Fields, Input and Output selections, then restores detected granular components after an overwrite confirmation.
- Use **Database Viewer** to browse grouped application-configuration, active-workspace and combined-CDR tables.
- Filter complete tables with Excel-style column menus.
- Edit or delete individual rows (the CDR rows kept in their columnar copies are read-only).
- Clean orphaned materialised dataset rows.

### Datasets Management

- Review stored dataset identity, type, ownership and processing state.
- Rename datasets without re-uploading their source files.

## Roles at a glance

| Role | Typical permissions |
| --- | --- |
| `user-viewer` | Explore the permitted workspace features, datasets and App Logs, and generate jobs (PPTs with any filters, Scoring calculations, Network Insights analyses and exports, queries and reports). Cannot change the workspace: no uploading, deleting, reprocessing, stopping, mapping or clearing datasets, editing NR Modes, recreating combined tables, saving, renaming or deleting Designs, saved queries or Scoring jobs, and no access to Application Config or Workspace Config. |
| `user-editor` | Use permitted workspace features and App Logs; edit Application Config and Workspace Config when a workspace is open; delete only the Designs, templates, Saved Scorings, methodologies, report configurations, reports and favourites they created (see [Deleting shared items](super-admin.md#deleting-shared-items)). |
| `admin` | Edit Application Config and Workspace Config, upload datasets, and in Admin export and transfer accessible workspaces and manage datasets (no import, no Super Admin). |
| `super-admin` | Everything an admin does, import packages, and in Super Admin the users and their access, Interface Settings, databases and backups; full-environment portability and incoming transfer approval. |

For the detailed Workspace/Data Ingestion workflow, continue with [Workspace Management](workspace-management.md). For storage rules, calculated fields, filter syntax, reporting semantics and migration behaviour, continue with [Technical considerations](technical-considerations.md).
