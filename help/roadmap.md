# Product roadmap

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Watch the roadmap presentation | [Roadmap presentation](#roadmap-presentation) |
| See what is available now | [Available now](#available-now) |
| See what is planned | [Planned product work](#planned-product-work) |
| Read the architecture considerations | [Architecture considerations](#architecture-considerations) |

## Roadmap presentation

The roadmap is also a slide of its own, in the Overview deck (before the one-slider) and alone, in [Product Presentations](presentations.md): select it to open it in the slide viewer or download its PowerPoint.

```presentations
roadmap
```

## Available now

> [!NOTE]
> **Available versus planned.** The first section describes existing capabilities. Planned items are future work, not features available in the current release.

- Named, access-controlled workspaces.
- CDR ingestion, profiling, preview
- Vendor mapping datasets support.
- Region mapping polygon shapes support.
- CDR Analysis analysis and exports.
- Ad-hoc Chart Builder.
- Ad-hoc Query Builder.
- Template-driven NSA/SA Designs and PPT Reports.
- NetCheck City/Road Scoring & GAP Analysis with persistent jobs, aggregation controls and CSV/PPT exports.
- Shared Interactive Preview and filtered-data viewer.
- Report Template management and validation.
- Unified background jobs.
- App Logs with user/system execution identity.
- Portable and server-to-server environment transfer.
- Responsive layouts for compact mobile screens.
- Scoring Analysis (Scoring & GAP Analysis: the scores and GAP of each operator by city and road), Network Insights, Non-Qualified Calls (in production for every team) and the Ticket Center.
- Reporting: reports with their own schedule, in PowerPoint and Word, emailed to their recipients, with a History of every run.
- Automatic emails through Email Delivery: reports, password resets, access requests, Ticket Center updates and server alarms.
- Request content from another server, for a server that cannot be reached from outside.
- Users, Modules Profiles, Workspace Groups and scheduled backups.
- The DT Analyzer RCA of Non-Qualified Calls, in every workspace, with rules each workspace can change.
- The CDR Field Dictionary of Workspace Config, and the Umlaut reader and field profile (Umlaut CDR stays coming soon until a multi-operator export validates it).
- The Parquet columnar store of the CDRs: Parquet copies read with the DuckDB engine by every module, with durable analytical caches (Network Insights 79 times faster, the Points Lost Map more than 300 times, a workspace database 10 times lighter).
- Tableau connected to the data of the workspace, through PostgreSQL with pg_duckdb.
- The architecture for many users at once: the control state and every workspace migrated to PostgreSQL (SQLite still supported, with packages that move between both), the Redis cache shared by every process, several web processes and job workers.
- Health monitoring and server alarms: the CPU, memory, disk and services of the server in the status panel, with their last hour, and alarms checked every minute and emailed to the super-admins (see [Super Admin](super-admin.md)).
- PPT Designer, whose charts are built as in Tableau, and slide comments written by rules or by GenAI (Kiro or Claude).
- The Radio Logs (Layer3 Logs): the parsed drive test logs of each campaign, whose layers and signalling the maps of the Non-Qualified Calls and NQ Maps draw and the DT Analyzer RCA reads, and the RadioLogs RCA, which finds root causes in them.
- The Smart Orchestrator logs (the radio of every second of the capacity tests) and the Core Logs of TMA (PCG reports, mobility and session events), matched with the CDR tests and shown in the E2E Analysis module (see [E2E Analysis](e2e-analysis.md)).
- The platform of the Ericsson Active Test Suite: DT Analyzer as the sign-in and hand-off hub of the active testing tools (see [Integration with Ericsson Active Test Suite](integration-api.md)).
- The AI Assistant: questions on the workspace asked in natural language and answered with the calculations of the tool by the AI engines of the tool (Kiro CLI or Claude), with the names of operators, vendors, areas and campaigns sent as codes (see [AI Assistant](assistant.md)).

## Planned product work

**Next:**

- E2E Analysis: its views still to come, the ETNA KPIs of the core network and TWAMP for the transport, next to the radio and core it shows today.
- ETNA KPIs: the core network KPIs of each test (TCP RTT, losses, retransmissions, jitter, DNS and handshake times).
- GenVox: its integration, with its voice tests in the tool, and the GenVox RCA, its GenAI Root Cause Analysis.
- E2E RCA: the root causes of the tests across the whole path, radio, core and transport.
- Umlaut CDRs: workspaces that keep its field names and values, with its own Scoring methodologies, PPT templates and Non-Qualified Calls rules. [Benchmarking Providers](benchmarking-providers.md) describes the status and time plan of each phase.

**Later:**

- P3 CDRs and RootMetrics CDRs, brought in with the same model as Umlaut.
- VF-Germany deployment: the tool for the German team.
- Active Tests community integration: build with the tool the KPI and Scoring reports it generates today.
- Active Testing Tools suite integration: every tool of the suite linked to DT Analyzer.
- TEMS logs, with their reports.

## Architecture considerations

Potential future scaling work:

- automated end-to-end deployment verification;
- more nodes and per-user limits for the architecture of many users at once.

Roadmap items are intentions, not commitments for a specific release. Refer to the Changelog for delivered behaviour.
