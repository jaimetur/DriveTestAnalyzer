# Log download (radiologs_rca_download)

`radiologs_rca_download.py` downloads the drive test logs for the runner. It follows `sftp_download_simplev2.py` of the
team: every file below the folder of a day is downloaded, and **FTP is tried first, SFTP when FTP fails**.

The server keeps a folder per campaign with a folder per day (`/2026 Q4/Logs/2026-11-18/...`,
`/2026 Q3/Log Files Q3 26/...`). With the base folder `/` the campaigns are found by themselves: each campaign folder,
its folder of logs whatever its name, and its day folders. Each day is downloaded from the campaign that has it (from
each, when several have it) into `<logfiles>/<campaign>/<day>/`. A base folder that holds the day folders directly is
read as the folder of logs of one campaign.

The runner decides which days to download: those with failed or dropped calls in the CDR (the day is the date in
`File_Name_A`/`File_Name_B`, as on the server) that are not processed yet, or that must be processed again. Once a day
is processed its downloaded folder is deleted (**Delete the downloaded logs of a day once it is processed**, on by
default); a day processed again later is downloaded again.

With `wanted` (the log file names of the failed calls of each day, **only_failed_call_logs**, on by default), only the
`.sqc` holding them are downloaded: the name of a `.sqc` (`BM06-2026-11-19-09-01-04-0000-0006-0000-0000.sqc`) carries
its box (`0000-0006`) and start time, as does the log file of a call (`2026-11-19-09-01-14-0000-0006-0595-9511-A.mf`);
for each log file the `.sqc` of the same box started last before it is taken. A `.sqc` whose name cannot be read is
always downloaded, and so is the whole day when no wanted name can be read.

## Contract

| | |
|---|---|
| Call | `radiologs_rca_download.py --job <file>` (the **Download command** of the settings, placeholders `{python}`, `{package}`, `{job_file}`) |
| Job file | `protocol` (`ftp_then_sftp`, `sftp`, `ftp`), `host`, `ftp_port`, `sftp_port`, `username`, `password_env`, `key_file`, `remote_base`, `days`, `wanted` (optional), `local_dir`, `cdr` (`remote_dir`, `pattern`, `local_dir`, optional), `result_file` |
| Password | In the environment variable named by `password_env` (`RADIOLOGS_RCA_DOWNLOAD_PASSWORD`), never in the file or on the command line |
| Output | Each day in `<local_dir>/<day>/` (sub folders kept). Files are written as `.part` and renamed when complete and of the right size; files already there with the same size are skipped |
| Result file | For each day: `downloaded` (protocol, files, bytes), `missing` (no folder on the server yet: tried again next cycle) or `failed` (error) |
| Exit code | 0 all days downloaded or missing, 1 job problem, 2 no connection by any protocol, 3 some days failed |

Differences with `sftp_download_simplev2.py`: the configuration comes from the settings (no values in the code), the
password from the environment, the files are written safely (`.part`), a day is downloaded once for all its calls
(not once per call), and the pipeline itself is run by the runner, not by this script.
