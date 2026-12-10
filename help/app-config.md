# Application Config

Application Config stores application-wide runtime overrides. It is separate from Workspace Config, which groups the Main Cities, Mappings & Reference Data and scoring methodology panels for the active workspace.

> [!IMPORTANT]
> **Application-wide settings.** Saved values affect every workspace and take precedence over the corresponding environment defaults.

> [!TIP]
> **Choose the right configuration page.** Use Workspace Config for Main Cities, chart mappings and scoring methodologies; the PPT Templates are managed in [PPT Designer](ppt-designer.md#ppt-templates).

## Presentation & Guide

```presentations
administration
guide:app-config.md
```

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Open Application Config | [Access and location](#access-and-location) |
| Change the runtime settings | [Runtime settings](#runtime-settings) |
| Set up the emails | [Administrator Config](administrator-config.md#email-delivery) |

## Access and location

Open **Config → Application Config** (`/application-config`).

- **Who:** `user-editor`, `admin` and `super-admin`; `user-viewer` accounts have no access.
- **In Admin:** **Email Delivery** moved to [Administrator Config](administrator-config.md#email-delivery) (admins and super-admins only); the **Smart Orchestrator** connections and the RadioLogs RCA of each workspace are in [Workspace Config](workspace-config.md) (admins and super-admins only).
- **Admins and super-admins only:** **Chromium Executable** and **Public address of the server** (shown, not editable, to a `user-editor`), because they decide what the server runs and where its emails lead.
- **Scope:** values are stored in the application database, apply to every workspace and take precedence over environment and Docker settings until changed. They do not change workspace-owned templates or mapping groups, nor replace the deployment paths and secrets of the environment variables (see [Deployment Configuration](configuration.md)).

## Runtime settings

- **IANA Timezone:** displayed timestamps and newly stored local timestamps, for example `Europe/Madrid`. Without it, or the `TZ` environment variable, the server's own timezone is used (UTC when the server has none).
- **Report Chart Renderer:** `canvas` or the legacy `pil` renderer.
- **Chromium Executable:** optional absolute path of the browser for Canvas rendering. Empty uses the deployment setting or automatic detection.
- **Ignore event time filtering:** ignores the Design, CDR Analysis, date and template conditions based on `Event_Start_Time` or `Event_End_Time`. Use it when source timestamps are incomplete and must not exclude valid rows.
- **Maximum simultaneous tasks:** the background task limit, 1 to 32.
  - **Changes to the CDRs** (processing, combined tables, Auto-calculated Fields, TMA, Smart Orchestrator and CA fields, Map Areas): one at a time per workspace, except the datasets of an upload, processed in parallel up to this limit (the mappings first, which its CDRs wait for).
  - **Calculations** (Saved Scorings, Points Lost Maps, GAP by Core Node, Route Comparison, Methodology Impact): never wait for the changes to the CDRs nor for each other, only for a free task. A calculation whose CDRs change meanwhile is calculated again with them.
  - **What a user waits for** (a Saved Scoring opened or calculated, a Route Comparison, a Methodology Impact, a GAP by Core Node asked for): starts at once, on tasks kept for the users beside this limit (2 to 4, the CPUs left).
  - **No endless waits:** a calculation waiting for 5 minutes goes before newer ones, and a change to the CDRs always gets one of these tasks.
  - **Worker processes:** the heavy work (Saved Scorings and their results as served, GAP by Core Node, Route Comparison, Methodology Impact, Scoring History indexing, Auto-calculated Fields, TMA, Smart Orchestrator, CA and Map Area fields, Reporting runs) runs in worker processes of their own, so the pages answer at once while it runs. Each worker takes about 250 MB; one stays ready and the others end after 15 minutes without work.
  - **Restarts:** the Saved Scoring calculations a restart interrupted are calculated again in the background when the workspace opens. With PostgreSQL, the Route Comparisons, Methodology Impacts and GAP by Core Node a restart interrupted are queued again too, up to 3 restarts; App Events lists them as Background jobs resumed.
  - The effective limit reserves one logical CPU for interactive requests (with 8 CPUs, up to 7 tasks).
- **Public address of the server** (`https://name[:port]`, without a path): the address of the links that **Copy link** gives for the presentations and of their previews (see [Product Presentations](presentations.md)), and of the links of the emails of the tool, whatever address each user opened the application with.
  - Give the name of the server rather than its IP: WhatsApp on Android opens no link with an IP.
  - Empty, presentation links use the address each user opened the application with. Email links (a ticket, the sign-in page, a password reset, a file of a report) use the address the request came with only when a super-admin has signed in at that address, otherwise the latest address a super-admin signed in at, so a password reset asked for with a made-up address cannot lead its reader to another server. Set it on a server reached through several names.
  - Empty, the emails of the reports generated on their schedule, which no user opens, have no download links.

Select **Save Configuration** to persist the values. Saving restarts the shared Canvas renderer so later charts use the selected renderer and browser.
