# RadioLogs RCA

**RadioLogs RCA** finds the root cause of each failed or dropped call in the **radio logs** of the drive test (the `.sqc` files of each side), as the DT Analyzer RCA does from the CDR. Its pipeline reads the logs of every failed call, measures the radio each side had right before the failure and classifies the call, and the tool imports what it finds into [Non-Qualified Calls](non-qualified-calls.md), where it is one of the [root cause sources](root-cause-analysis.md#the-rca-sources), beside the [DT Analyzer RCA](dt-analyzer-rca.md) and the NetCheck RCA.

- **Each workspace** sets up its own pipeline in **Workspace Config → RadioLogs RCA**: where it runs (another machine or this server), the server of its logs, its schedule, its campaigns and its RCA rules.
- **Each day** of logs is downloaded, processed and imported on its own, and the panel shows the state of every day.
- **The RCA logic** (the scripts of the pipeline) has versions: **RadioLogs RCA Logic** shows them, compares their results on the days already processed and lets its editors make new ones, without changing those before.

> [!NOTE]
> **Who sees it.** The admins and super-admins set it up; other roles do not see the panel. The users given access to the RCA logic (see [Access To RCA Logic](#access-to-rca-logic)) find **RadioLogs RCA Logic** in their Config menu, whatever their role, and see the days of the panel. The RadioLogs RCA results show to every user of [Non-Qualified Calls](non-qualified-calls.md).

## Presentation & Guide

```presentations
radiologs-rca
guide:radiologs-rca.md
```

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Know what the pipeline does with the logs | [How it works](#how-it-works) |
| Find its results in the calls | [Where the results show](#where-the-results-show) |
| Follow the days processed and imported | [The RadioLogs RCA panel](#the-radiologs-rca-panel) · [Days](#days) |
| Set up the pipeline of a workspace | [Settings](#settings) |
| <span class="guide-sub">↳ Change the thresholds of its rules</span> | <span class="guide-sub">↳ [RCA Rules](#rca-rules)</span> |
| See, compare and edit the versions of the logic | [RCA Logic](#rca-logic) |
| <span class="guide-sub">↳ Make a new version</span> | <span class="guide-sub">↳ [Edit](#edit)</span> |
| <span class="guide-sub">↳ Compare two versions</span> | <span class="guide-sub">↳ [Compare Two Versions](#compare-two-versions)</span> |
| <span class="guide-sub">↳ Choose who sees and edits it</span> | <span class="guide-sub">↳ [Access To RCA Logic](#access-to-rca-logic)</span> |
| Import results by hand | [Import results by hand](#import-results-by-hand) |
| Keep the settings in exports and backups | [Storage and portability](#storage-and-portability) |
| Know what it records and fix problems | [App Events](#app-events) · [Troubleshooting](#troubleshooting) |

## How it works

The pipeline works one day of drive tests at a time:

| Step | What it does |
| --- | --- |
| **CDRs** | Before each run, the tool exports the failed and dropped calls (and the failed and cut-off data sessions) of the CDRs of the workspace, of its chosen campaigns; a Final CDR replaces the Daily and Weekly ones of its days. |
| **Download** | The logs of the day are downloaded from the server of the workspace (by FTP, and by SFTP when FTP fails), only the `.sqc` files holding its failed calls by default. |
| **Stage 1** | Reads the logs: the events, cells and radio of each side of each failed call, into the **Consolidated_Dataset** of the day. |
| **Stage 2** | Classifies each side of each call with the RCA rules: its radio in a window before the failure (RSRP, SINR, transmit power, neighbours, handovers, re-establishments), its category and subcategory (*Poor Coverage LTE*, *DL Interference LTE*, *Mobility Issue NR*…) and its evidence, into the **RCA_Summary** of the day. |
| **Merge and import** | The days are merged into a run, and the tool imports it: the **RCA_Summary** into Non-Qualified Calls (by `JOIN_ID`) and the **Consolidated_Dataset** into the **Layer3 Logs**. The downloaded logs are deleted (by default). |

The second version of the logic, **V1.2**, also says why a call has no radio root cause, as its subcategory: *No logfile matched*, *No radio measurements*, *RSRP not available*, *No radio rule matched* or *GSM not analysed*.

## Where the results show

| Where | What it shows |
| --- | --- |
| **Non-Qualified Calls → RCA of a call** | The card of the **RadioLogs RCA** (category → cause) beside those of the DT Analyzer RCA and the NetCheck RCA, with **Use as Final Decision**, and its values in the **RadioLogs RCA** subpanel: Category and Subcategory of each side, the Initial and Suggested ones and its evidence, with the radio of each side before the failure (*UE A*, *UE B*, the failed side marked). See [The RCA of a call](root-cause-analysis.md#the-rca-of-a-call). |
| **Root cause recommendation** | The Suggested Category and Cause of the RadioLogs RCA weigh 2 in the [recommendation](root-cause-analysis.md#root-cause-recommendation), matched on the Root Cause Catalog by name or keywords. |
| **DT Analyzer RCA** | Its rules read the radio the RadioLogs RCA measured before the failure when the call has no Layer3 Log at the failure, and name it in their evidence (*Radio (RadioLogs RCA, before the failure)*). Importing or deleting results calculates their calls again. |
| **Filters and panels** | The **RadioLogs RCA** filters (its categories and subcategories), the [Root Cause Sources](root-cause-analysis.md#root-cause-sources) (how many calls it explains and how often it agrees with the other sources) and the [Root Cause Analysis panel](root-cause-analysis.md#root-cause-analysis-panel) with RadioLogs RCA as its source. |
| **Layer3 Logs** | The **Layer3 Logs** dataset of each campaign: the map of a call and the NQ Maps show its events and radio (see [Layer3 Logs on the map](non-qualified-calls.md#layer3-logs-on-the-map)). |

## The RadioLogs RCA panel

**Workspace Config → RadioLogs RCA** shows, from the top: the **RCA Logic** card (the version the workspace runs and **Open RCA Logic Editor**), the **days** of the pipeline, **Technical Details**, **Runs Of The Source**, **Runs Imported** and the **Settings**. Its header says where the runs come from (**Off**, **Remote server** or **In this server**) and when they were last checked; the **i** beside its title unfolds what the panel does.

### Days

The days of the pipeline at a glance, refreshed every few seconds:

- **Tiles:** how many days are **Imported**, **Processed** (done, imported at the next check), **In progress**, **Failed** (tried again once a day), **Waiting** and **Deleted**.
- **Strip:** one chip per day, in the colour of its state; a click chooses the day in the table.
- **Table:** for each day its result, the **NQ Calls** of its CDRs, those **Found In Logs**, the **RadioLogs RCA Results** and **Layer3 Rows** imported, the **Version** of the logic that processed it and a note (why it waits or failed, when it was imported).
- **Process & Import Again** (admins and super-admins): a day with a result of the pipeline is imported again at once; a day without one is downloaded, processed and imported again.
- **Delete Imported Data:** takes the RadioLogs RCA results and Layer3 Logs of the chosen days out of the workspace; they are not imported again until **Process & Import Again**.

**Runs Of The Source** lists the complete runs the pipeline left (their days, campaigns and rows) and **Runs Imported** those the workspace imported, with their days, results, matching NQ calls and Layer3 rows.

### Settings

- **Mode:**
  - **Off:** nothing is imported.
  - **Remote server:** the pipeline runs on another machine (for example the Smart Orchestrator server of the country, with the RadioLogs RCA package of `src/modules/radiologs_rca`, which has its own settings window) and writes each run to a SQL Server database (`DT_RCA`, user `dt-analyzer` by default). Give its host, port, database, user and password; **Test Connection** reads its runs.
  - **In this server:** the tool runs the package for this workspace with its own Python. It downloads from the server of the workspace the day folders of the logs: with **Remote Base Folder** `/` it finds the campaigns of the server by itself (`/2026 Q4/Logs/2026-11-19/`, whatever the name of their folder of logs) and keeps each day under `LOGFILES/<campaign>/<day>`. It goes through the days with failed or dropped calls in the CDRs of the last **Days Back To Process** days (60 by default) that are not processed yet, the oldest first (the CDRs of the latest days may not be complete yet), downloading only the `.sqc` holding their failed calls (**Download only the logfiles of the failed calls**, on by default; a whole day is 30 to 40 GB), processing the day, importing its run and deleting its downloaded logs (on by default). The pipelines of all the workspaces run one at a time, one day each in turn, so a workspace with many days does not hold back the others. **Check** runs the checks of the pipeline, **Run Now** runs it at once.
- **Check For New Runs Every (minutes):** how often the new runs are imported and, with the **Watch** schedule, how often the pipeline of this server looks for new logs and CDRs. Counted from midnight: 360 (by default) checks at 00:00, 06:00, 12:00 and 18:00. A check missed while the server was stopped is made when it starts. **Import New Runs Now** imports them at once.
- **Schedule** (in this server): **Watch** looks for new logs and CDRs at every check, **Nightly** once a day at its time, **Manual** only with **Run Now**. A day that failed is tried again once a day; with **Process a day again** on, a day is processed again when its CDR rows or the RCA rules change.
- **Campaigns:** the Campaign values the workspace takes (and, in this server, whose failed calls it analyses), separated by commas; empty takes every campaign.
- **RadioLogs RCA results:** the `RCA_Summary` of each run goes to the root cause source **RadioLogs RCA** of [Non-Qualified Calls](non-qualified-calls.md), by `JOIN_ID`: a call takes the result of its latest run, and the DT Analyzer RCA reads it again.
- **Layer3 Logs:** the `Consolidated_Dataset` of each run joins the delivery `RadioLogs RCA - Layer3 Logs.csv` of the workspace, replacing the rows it had of the same campaign and day, and is processed again as the **Layer3 Logs** dataset of each campaign (the same datasets every time).
- **RCA Logic Version** (in this server): the version of the RCA logic the pipeline of the workspace runs for the days processed from then on: **Latest** (the highest version, by default) or one of them. The days already processed keep theirs until processed again (**Process & Import Again**); the table of the days shows the version of each.
- **Folders:** each workspace has its own folder, `radiologs-rca/<workspace id>/{CDR, LOGFILES, work, OUTPUT}` in the data folder of the server; only the logs of the day being processed are on the disk.
- **Passwords:** each workspace keeps its own passwords (the download server and the database), stored encrypted with the key of this server, never shown; an empty field keeps the saved one, and a workspace without one does not sign in. A workspace using the download server of the RadioLogs RCA package got the password of the package saved in it once.

### RCA Rules

**RCA Rules** (in this server) are the thresholds of `radiologs_rca_config.json` for this workspace: the windows before the failure, and the RSRP, SINR and transmit power of each category, each with its unit and description. A new workspace starts from the rules of the package. A change of the rules processes the days again when **Process a day again** is on, and the comparisons of versions use the rules of the workspace.

## RCA Logic

**Config → RadioLogs RCA Logic** (also **Open RCA Logic Editor** in the panel) keeps every version of the RCA logic, the scripts of the pipeline (stage 1 reads the logs, stage 2 classifies), one folder per version (`src/modules/radiologs_rca/radiologs_rca/V1.1`, `V1.2`…). Its panels are **Versions**, **Edit**, **Compare Two Versions** and **Access To RCA Logic**. Versions are never changed: an edit is a new version.

### Versions

Each version with where it is (**Package**: every deployment and new server has it; **This server**: published or imported here), the version it was made from, its author, when it was published, its note and the workspaces that run it; the highest is marked **Latest**. **Browse** shows its files in the editor below, read only, **Changes From …** its differences with the version before, and **Download** gives it as a ZIP.

- **Where the versions are kept:** those of the package (every deployment has them) and those published or imported on the server, in its data (with its backups). **Import A Version** adds a ZIP downloaded from this or another server (its `VERSION` file gives its name). `tools/sync_radiologs_rca_versions.sh` (run by the developers) brings the versions of the server into the repository, so the next deployments have them in the package. The server never writes to GitHub.

### Edit

For the super-admins and the users given **Edit** in [Access To RCA Logic](#access-to-rca-logic):

1. **Create New Version** gives its number (the next one by default, changed at any time in its card) and the version it is made from: a copy of it to edit here.
2. Its files are edited in the browser, with line numbers, Python colours, Tab and **Ctrl+S** to save; the files changed are marked.
3. **Validate** checks that every script compiles, every name they use is defined and the pipeline starts.
4. **Dry Run On These Days** runs stage 2 of the new version and of the one it is made from on days this workspace already processed and compares them, as [Compare Two Versions](#compare-two-versions) does; nothing is imported.
5. **Show Changes** compares it with the version it is made from, file by file.
6. **Publish** (with a note of what changed) makes it a version that runs at once for the workspaces on **Latest**; **Discard This Version** drops it.

### Compare Two Versions

Choose **From** and **To**:

- **Code:** what changed in the scripts, file by file (green added, red removed).
- **Results On Days:** runs stage 2 (the classification) of both versions again on days this workspace already processed (on what stage 1 kept of each day, with the RCA rules of the workspace) and shows how many calls each version classifies differently, from what to what, and the calls one by one with their evidence. A change of stage 1 (how the logs are read) needs the days processed again.

### Access To RCA Logic

Admins and super-admins, each only for the users of a lower role than theirs (an admin for the user-editors and user-viewers, a super-admin also for the admins; nobody for the super-admins, who always edit), see each user with access and theirs, changed or taken away in place:

- **Edit:** create, validate, dry-run and publish versions.
- **View:** see the versions and compare them.
- **Add A User** gives it to another user, whatever their role; they find **RadioLogs RCA Logic** in their Config menu. The admins view unless given another access.

> [!WARNING]
> **Editing the logic runs its code on the server.** Give **Edit** only to people trusted with it.

## Import results by hand

**Import RadioLogs RCA Results** (admins and super-admins) imports the results of the RadioLogs RCA: a CSV (comma, semicolon or tab separated) or Excel file with one row per call:

| Column | Content |
| --- | --- |
| `JOIN_ID` | The NetCheck identity of the call (required; any case). |
| `Auto_RCA_Category_A`, `Auto_RCA_Subcategory_A` | Root cause category and subcategory of the A side. |
| `Auto_RCA_Category_B`, `Auto_RCA_Subcategory_B` | The same for the B side. |
| `RCA_Category`, `RCA_Subcategory` | The first category and subcategory, before its final checks (**RadioLogs RCA Initial Category** and **Initial Subcategory**). |
| `RCA_Suggested_Category`, `RCA_Suggested_Cause` | The root category and cause it suggests. |
| `RCA_Evidence` | Why it chose them (**RadioLogs RCA Evidence**). |

- **Columns** are matched ignoring case, spaces and underscores, with the separator of the header row; at least one RCA column is needed, and any other column (a confidence, the cell measurements…, up to 80) is kept and shown with the call.
- **`RCA_Summary.csv`** of the Auto RCA output is read as it is: `JoinID` identifies the call, `Final_RCA_Category` and `Final_RCA_Subcategory` are the suggested category and cause, `RCA_Category` and `RCA_Subcategory` the Initial ones (and suggest when a row has no final values), `RCA_Evidence` the evidence, and `UE` puts the rows of the A and B sides in the fields of each side.
- **Several rows of one `JOIN_ID`** are combined: a row without a result (no category, or *UNKNOWN* without measurements of the session) is left out when its side has another; the suggestion is the first that names a cause (the A side first; *Other …* or *UNKNOWN* only when none does); the evidence and other columns keep each row's value, labelled with its side (or its number and category).

### Import the results

1. Open **NQ Analysis Configuration → Import RadioLogs RCA Results**. **Download Template** gives an empty file with these columns and an example row.
2. **Choose File**. The preview tells how many results match a call, the columns found, the rows without a `JOIN_ID`, the `JOIN_IDs` with several rows and the categories and causes no Root Category or Root Cause of the [Root Cause Catalog](root-cause-analysis.md#root-cause-catalog) matches by name or keywords, with the domain proposed (*Other* results of a technology in RAN, *UNKNOWN* without a domain).
3. Keep **Add them to the Root Cause Catalog with the results** (on by default) so the recommendation can use them.
4. Press **Import**. A new file adds its results and replaces those of the same `JOIN_ID`; results whose `JOIN_ID` is not indexed yet apply as soon as it is.

The dialog lists the imported files with their results, date and user.

> [!WARNING]
> **Replace the previous results** forgets every result imported before, and **Delete every result** removes them all: the calls lose their RadioLogs RCA values and recommendations, and keep their selected root cause.

## Storage and portability

The settings and RCA rules are kept in the workspace, so they travel with its Full Workspace exports, transfers and backups; its passwords must be given again on another server. The results imported stay in Non-Qualified Calls (NQ Call Tracking) and the Layer3 Logs in the datasets of the workspace. The versions of the logic published on a server are kept in its data and its backups, and travel to another server as a ZIP (**Download** and **Import A Version**).

The first start of v0.12.9 with these settings gave the RadioLogs RCA settings of the whole server to the workspaces that imported its runs (60 days back instead of 30), and the folders of its pipeline to the first of them.

## App Events

[App Logs](app-logs.md) records, with their details: the settings and rules saved (`save_workspace_radiologs_rca`, `save_radiologs_rca_rules`), **Run Now** (`radiologs_rca_requested`), the days processed again or deleted (`radiologs_rca_days_again`, `radiologs_rca_days_delete`, `radiologs_rca_days_failed`), each run imported or failed (`radiologs_rca_import`, `radiologs_rca_import_failed`, `radiologs_rca_import_now`, `radiologs_rca_failed`), and on the RCA Logic page the versions created, discarded, published, imported and downloaded (`radiologs_rca_logic_draft`, `radiologs_rca_logic_draft_discarded`, `radiologs_rca_logic_published`, `radiologs_rca_logic_imported`, `radiologs_rca_logic_download`), the comparisons and dry runs (`radiologs_rca_logic_compare`, `radiologs_rca_logic_dry_run`) and the access given (`radiologs_rca_logic_access`).

## Troubleshooting

| What you see | What to do |
| --- | --- |
| A day **Waiting** with *Its logs are not on the download server yet* | Nothing: it is processed when its logs arrive. |
| A day **Waiting** with *No failed call of this day in the CDRs yet* | Upload the CDR of the day; the latest days may not be complete yet. |
| A day **Failed** | Its note says which stage failed; it is tried again once a day. **Process & Import Again** tries at once; an earlier result of the day stays imported. |
| **Last problem** at the top of the panel | **Check** (in this server) or **Test Connection** (remote server) says which setting fails: the host, the user, the password or the folder. |
| No **Results On Days** to compare | The pipeline must run on this server and process days first: only then is what stage 1 kept of each day there. |
| Calls without RadioLogs RCA values | Their logs were not found (**Found In Logs**), or their `JOIN_ID` is not indexed yet: results apply as soon as it is. |
