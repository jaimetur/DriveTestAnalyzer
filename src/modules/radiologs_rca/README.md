# RadioLogs RCA V1.1: deployment package

RadioLogs RCA downloads the drive test logs, runs the RCA pipeline day by day, merges the results and leaves them in a
folder and, optionally, in a SQL Server database that DT-Analyzer reads. It produces the two inputs that DT-Analyzer
used to receive by hand: the **RadioLogs RCA** results (`RCA_Summary.csv`) and the **Layer3 Logs** (`Consolidated_Dataset.csv`).

## What is where

| Folder / file | What it is | Maintained by |
|---|---|---|
| `radiologs_rca/<version>/` | The RCA logic, one folder per version (`V1.1`: Yuri's version as he sent it; `V1.2`: the generic categories say why, as their subcategory; the settings run `pipeline.version`, `latest` by default = the highest): stage 1 (`radiologs_rca_cdr_pipeline.py`), stage 2 (`radiologs_rca_aggregation.py`, rules in `radiologs_rca_engine.py`), L3 decoder, KMZ, merge (`radiologs_rca_merge_outputs.py`, `radiologs_rca_merged_to_kmz.py`), RCA rules (`radiologs_rca_config.json`) | Yuri |
| `radiologs_rca_download/` | The download of the logs by FTP or SFTP, one folder per day (based on the team's `sftp_download_simplev2.py`; see its README) | DT-Analyzer, with the team |
| `radiologs_rca_runner/` | The runner (schedule, state of the days, merge, database output), the settings window and the executable's entry point | DT-Analyzer |
| `radiologs_rca_settings.json` | Folders, download (server, user and password, in plain text), outputs, database and schedule. The copy of the repository holds no password: give it on the machine where the package runs | Settings window or by hand |
| `deploy/` | Building the executable and installing the background service on Windows, Linux and macOS | DT-Analyzer |
| `data/` | Default folders: `CDR/`, `LOGFILES/`, `work/` (state, staging, logs), `OUTPUT/` (results) | Created on first run |

The runner never changes the scripts of `radiologs_rca/`: it calls those of the version it runs by their command line. A new version is a new folder (the versions before stay as they are); in DT-Analyzer, RadioLogs RCA → RCA Logic compares versions and lets its editors make a new one, opened as a pull request on GitHub. Yuri can change the rules,
the parsing or the merge in place; the next run uses them.

## Install

### With the executable (no Python on the server)

`RadioLogsRCA` (Linux, macOS) or `RadioLogsRCA.exe` + `RadioLogsRCA_cli.exe` (Windows) hold Python 3.15 and every package. They read
`radiologs_rca/`, `radiologs_rca_runner/` and `radiologs_rca_download/` from the folder they sit in, so the scripts can be changed without
building again; only a script needing a new package calls for a new build.

1. Copy the whole package folder to the server (for example `D:\RadioLogsRCA` or `/opt/radiologs-rca`).
2. Put the executable of the system next to `radiologs_rca/` (build it with `python deploy/build_exe.py` on that system,
   with Python 3.15, or with the GitHub workflow `.github/workflows/build_radiologs_rca.yml` of DT-Analyzer, which builds them all and uploads a ready zip per system).
3. Open the settings window: double-click `RadioLogsRCA.exe` (Windows) or run `./RadioLogsRCA` (Linux/macOS with a desktop).
   On a server without a desktop, edit `radiologs_rca_settings.json` (`download.password`, `database.password`). The
   environment variables `RADIOLOGS_RCA_DOWNLOAD_PASSWORD` and `RADIOLOGS_RCA_DB_PASSWORD`, when set, take precedence.
4. Check: **Runs → Check** in the window, or `RadioLogsRCA_cli.exe run --check` / `./RadioLogsRCA run --check`.
5. Install the background service: Windows `deploy\windows\install_task.ps1` (as administrator; also from the
   Schedule tab), Linux `sudo sh deploy/linux/install_service.sh`, macOS `sh deploy/macos/install_service.sh`.

### From source

`deploy/from_source/install.ps1` (Windows) or `deploy/from_source/install.sh` (Linux/macOS) create `.venv` with
Python 3.15 (the version of DT-Analyzer) and the packages. Then `python radiologs_rca_runner/radiologs_rca_app.py` opens the
window and `python radiologs_rca_runner/radiologs_rca_run.py --once` runs a cycle. The service scripts use `.venv` when no
executable is present.

## Commands

```
RadioLogsRCA run --once                  one cycle: download, process the days that are ready, merge, publish
RadioLogsRCA run --watch                 keep running with the schedule of the settings
RadioLogsRCA run --once --days 2026-11-18,2026-11-19 --force --no-fetch
RadioLogsRCA run --check                 check settings, packages, the download server and the database
RadioLogsRCA run --status                days and runs known so far
RadioLogsRCA run --publish RUN_ID        write a finished run to the database again
RadioLogsRCA script <file.py> [args]     run any script of the package with the Python inside the executable
```

From source, replace `RadioLogsRCA run` with `python radiologs_rca_runner/radiologs_rca_run.py`.

## How a cycle works

1. **Days to process**: a day is the date in the name of its `.sqc` files (and of the log files of its calls in the
   CDR). A day with failed calls in the CDR files, of the last `max_days_back` days (30; 0: every day), is processed
   when it never was, and again when its logfiles, its CDR rows (a FINAL CDR replacing a DAILY one) or the RCA rules
   change. When several CDR files of the same kind (Voice, or Data: "Data" in the name) hold a day, the most recently
   changed one is used for it.
2. **Download** (if on), one day at a time, the oldest first: only the `.sqc` logfiles holding its failed calls
   (`only_failed_call_logs`: for each log file of the CDR, the `.sqc` of the same box started last before it) are
   downloaded by FTP or SFTP, the day is processed in a run of its own and its logs are deleted before the next day.
   Without the download, a day is ready when its logfiles have not changed for `settle_minutes`.
3. **Stage 1 and stage 2** for each ready day, with its logfiles alone in `work/stage/<day>`, into
   `OUTPUT/runs/<run>/days/<day>/`.
4. **Merge** of the days of the run into `OUTPUT/runs/<run>/merged/` (with `Log_Day` and `Run_Folder`); the KMZ files
   are built again from the merged data when the pipeline left none.
5. `OUTPUT/days/<day>/` keeps the latest result of each day, and `OUTPUT/_MERGED/` all the days processed so far.
6. **Database** (if on): every merged file goes to SQL Server; a run failing to publish is retried by the next cycle.
7. `OUTPUT/runs/<run>/run.json` is written last: status (`complete`, `partial`, `failed`), days, campaigns, rows per
   file, warnings, package version and the hash of the RCA rules.

Modes (Schedule): **watch** (every `poll_minutes`, recommended), **nightly** (once a day at `nightly_at`) or
**manual**. Both automatic modes retry failed days at the nightly time.

## Database

SQL Server, database `DT_RCA` by default, user `dt-analyzer`. The user needs `db_ddladmin`, `db_datareader` and
`db_datawriter` on that database (it creates its tables). With a password as simple as `dt-analyzer` the login must
be created with `CHECK_POLICY = OFF`:

```sql
CREATE DATABASE DT_RCA;
CREATE LOGIN [dt-analyzer] WITH PASSWORD = 'dt-analyzer', CHECK_POLICY = OFF;
USE DT_RCA;
CREATE USER [dt-analyzer] FOR LOGIN [dt-analyzer];
ALTER ROLE db_ddladmin ADD MEMBER [dt-analyzer];
ALTER ROLE db_datareader ADD MEMBER [dt-analyzer];
ALTER ROLE db_datawriter ADD MEMBER [dt-analyzer];
```

Tables: `radiologs_rca_runs` (one row per run; `status = 'complete'` once all its rows are in, which is what DT-Analyzer
reads) and one table per merged file, with `run_id` and the CSV columns as text: `radiologs_rca_summary`,
`radiologs_rca_consolidated_dataset`, `radiologs_rca_aggr_metrics_pcell`, ... A new CSV column adds a column to its table.

## Python version

The pipeline runs on the Python of DT-Analyzer (3.15, pandas 3, numpy 2). On the Q4 2026 sample, stage 2, the RCA
engine and the merge gave the same results as V1.1 on Python 3.11 / pandas 2.2 (equal to 9 significant digits), and
the L3 decoder the same decoded text as `L3_Messages_Detail.xlsx` of the Q3 output.
