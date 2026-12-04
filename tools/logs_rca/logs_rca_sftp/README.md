# SFTP download (logs_rca_sftp)

The runner calls the download script before each cycle with **one job file**. The script reads the connection and the
folders from it, downloads the new files and leaves them in the local folders. The runner then finds the `.sqc`
logfiles in the logfiles folder (sub folders included) and the CDR `.csv` files in the CDR folder.

`logs_rca_sftp_fetch.py` here is a **reference implementation** (paramiko) that follows this contract, so the package
works today. When the team's download script arrives, either:

* put it here as `logs_rca_sftp_fetch.py` if it accepts `--job <file>`, or
* keep its own name and arguments and set the **Download command** in the settings window (SFTP tab), for example
  `["{python}", "{package}/logs_rca_sftp/download_logs.py", "--config", "{job_file}"]`.

## Contract

| | |
|---|---|
| Input | `--job <file>`: JSON with `host`, `port`, `username`, `password_env`, `key_file`, `jobs` (list of `kind`, `remote_dir`, `pattern`, `local_dir`), `delete_after_download`, `state_file`. |
| Password | In the environment variable named by `password_env` (`LOGS_RCA_SFTP_PASSWORD`), never in the file or on the command line. |
| Output | The files in each `local_dir`. Write each file under a temporary name and rename it once complete (the runner reads only `*.sqc` and `*.csv`, and processes a day only after its files stop changing for the settle time). |
| Exit code | 0 when everything was downloaded; anything else is reported as a failed download (the cycle stops before processing). |
| Placeholders of the command | `{python}` (Python of the pipeline), `{package}` (package folder), `{job_file}`. |
