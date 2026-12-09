# RCA output merge tools

This package has two scripts. Run them in this order:

1. `radiologs_rca_merge_outputs.py` (version 1.0) merges the per-run output folders of the RCA pipeline into
   one `_MERGED` folder: one `RCA_Summary.csv` instead of one per run folder, one
   `Consolidated_Dataset.csv` (or a numbered set when it is very large), and so on for every
   output file.
2. `radiologs_rca_merged_to_kmz.py` (version 1.0) builds the Google Earth KMZ files from the merged
   `Consolidated_Dataset.csv`. See the section "Building the KMZ files" below.

Run `radiologs_rca_merge_outputs.py` first. It rebuilds `_MERGED` from scratch, which removes everything in it,
including KMZ files made earlier by `radiologs_rca_merged_to_kmz.py`.

## Requirements

* `radiologs_rca_merge_outputs.py`: Python 3.8 or newer (tested with 3.11.6 on Windows). No third party
  packages, only the Python standard library. Free disk space about equal to the size of the
  run folders being merged (the result is built in a temporary folder first).
* `radiologs_rca_merged_to_kmz.py`: the same Python and the packages of the pipeline (`pandas`, `numpy`,
  `Pillow`; see `requirements.txt` of the pipeline), plus the pipeline folder itself
  (`radiologs_rca_kmz_export.py`, `radiologs_rca_aggregation.py`, `radiologs_rca_config.json`).

## What the script expects

An input folder with one sub folder per pipeline run, for example:

```
OUTPUT_2026Q4_261111-261215\
    row_00023_2026-11-11\   Consolidated_Dataset.csv, RCA_Summary.csv, stage1.log, KMZ_EXPORT\, ...
    row_00039_2026-11-11\
    ...
```

A sub folder counts as a run folder when it directly contains `RCA_Summary.csv` or
`Consolidated_Dataset.csv`. Day folders (`2026-09-24`) and per-call folders
(`row_00023_2026-11-11`) both work. The date used for `Log_Day` is the last `YYYY-MM-DD` in the
folder name. Folders whose name starts with `_` or `.` are ignored.

## How to run

```
python radiologs_rca_merge_outputs.py --input "D:\RCAAutomation\OUTPUT_2026Q4_261111-261215"
```

| Option | Meaning |
|---|---|
| `--input`, `-i` | Folder that contains the run folders. Required. |
| `--output`, `-o` | Output folder. Default: `<input>\_MERGED`. |
| `--max-rows` | Maximum data rows per `Consolidated_Dataset` file. Default 900000. |
| `--help` | Show help. |
| `--version` | Show the script version. |

Close any `_MERGED` file that is open in Excel before running. Running the script again is safe:
`_MERGED` is rebuilt from scratch every time, so run it again whenever new run folders arrive.

## What is produced in `_MERGED`

| Item | Content |
|---|---|
| `<name>.csv` for every CSV name found | All run folders concatenated. Two columns are added at the front: `Log_Day` (date from the folder name) and `Run_Folder` (folder name). The original columns follow unchanged. |
| `Consolidated_Dataset.csv` | Same as above. If the total exceeds `--max-rows`, it is written as `Consolidated_Dataset_1.csv`, `_2.csv`, ... Whole days are never split between two files (all run folders of one day stay together). A single day larger than `--max-rows` is kept whole in its own file and a warning is written. |
| `stage1.log`, `stage2.log` (any `*.log`) | One file per log name. Each run folder starts with a line `===== <run folder> =====`. |
| `KMZ_Legends\` (any `*.pptx`) | The legend deck of every run folder, named `<run folder>__KMZ_Legends.pptx`. Slides are not combined. |
| `KMZ_EXPORT\` | Every `.kmz` found in every run folder's `KMZ_EXPORT` (sub folders included). A file with the same name and the same content is copied once. A file with the same name and different content is renamed `<name>__<run folder>.kmz`. The folder is created even if no KMZ exists. |
| `Merge_Report.txt` | Run folders merged, rows per file and per day, nested folders found, skipped folders, file types not merged, and all warnings. |

Behaviour worth knowing:

* If the CSV headers of one file name differ between run folders, the union of the columns is
  used, missing values stay empty, and a warning is written. Normally headers are identical.
* Empty files and files with only a header are accepted (they add zero rows).
* CSV files are read as UTF-8 (BOM allowed); if that fails, as Windows-1252. Output is UTF-8.
* Memory use is low: rows are streamed, nothing is loaded into memory as a whole.
* Run folders that were copied inside another run folder (for example
  `row_01442_2026-11-16\row_00023_2026-11-11`) are NOT merged, so the same call is never counted
  twice. The script compares them with the top level folder of the same name by SHA-256 and
  reports whether they are identical or different. A nested folder with no top level twin is
  reported, and must be moved up if it should be included.
* `.xlsx` files and other types in run folders are not merged. They are listed in the report.
  The merged CSV contains the same data.
* After writing, every merged CSV is read back and its row count is compared with the sum of
  the source files. The result replaces the old `_MERGED` only if all checks pass.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success. |
| 1 | Input problem: folder missing, no run folders found, or invalid option. |
| 2 | The existing output folder is locked. Close files open from it (for example in Excel) and run again. The old `_MERGED` is left unchanged. |
| 3 | Verification failed (row counts do not match). The old `_MERGED` is left unchanged. |
| 4 | Unexpected error. The traceback is printed. |

## Building the KMZ files (radiologs_rca_merged_to_kmz.py)

The pipeline writes a KMZ per call into the `KMZ_EXPORT` folder of each run folder. When those
folders are empty (the KMZ step failed or was skipped), or when you want one consistent colour
scheme over the whole data set, build the KMZ files from the merged Consolidated Dataset:

```
python radiologs_rca_merged_to_kmz.py --input "D:\RCAAutomation\OUTPUT_2026Q4_261111-261215\_MERGED" --pipeline-dir "D:\RCAAutomation\Production_V1.1"
```

| Option | Meaning |
|---|---|
| `--input`, `-i` | The `_MERGED` folder (it uses `Consolidated_Dataset.csv`, or `Consolidated_Dataset_1.csv`, `_2.csv`, ... in numeric order), or one Consolidated CSV file. Required. |
| `--output-dir`, `-d` | Folder in which `KMZ_EXPORT` is created. Default: the input folder. |
| `--pipeline-dir` | Folder with `radiologs_rca_kmz_export.py`, `radiologs_rca_aggregation.py` and `radiologs_rca_config.json`. Default: the `RADIOLOGS_RCA_PIPELINE_DIR` environment variable, then the folder of the script, then `..\Production_V1.1`. |
| `--config` | Another `radiologs_rca_config.json`. Default: the one in the pipeline folder. |
| `--clean` | Delete the existing `*.kmz` in `KMZ_EXPORT` before writing. Without it, files with the same name are overwritten and other files are left alone. |
| `--limit N` | Build only the first N (JoinID, UE) groups. For a quick test. |

What it does:

* One KMZ per (JoinID, UE), as the pipeline does: voice calls give `_A` and `_B`, data sessions
  give `_D`. Names look like `UKQ4NSA2026_Voice_3_CALL_20261111-13_0x22F3B1B36DD2AF550BFF0D5F37805251_A.kmz`.
  Each KMZ has the same 38 layers and the same popups as the KMZ files of the pipeline, because
  the drawing code of the pipeline (`radiologs_rca_kmz_export.py`) is used, not a copy of it.
* Colours of cell, PCI and EARFCN values are assigned over the whole input file, so all calls of
  one merged file share one colour scheme. If the Consolidated Dataset was split into several
  files, the colour scheme is per file.
* Two columns that older pipeline builds do not write are rebuilt, the same way the pipeline
  builds them: `File_Name` from `Source_File_Name` (it gives the date and hour in the KMZ name),
  and `RANConfiguration` from the first non-empty `*_RANConfiguration` column. The script prints
  a NOTE when it does this.
* Every file is written under a temporary name and renamed when complete. After writing, each
  KMZ is opened and checked (valid zip, closed `doc.kml`, placemark count).
* A KMZ without placemarks is valid but empty: the call has no measurements for that UE in the
  data. This is reported as a note, not as an error.
* `KMZ_Report.txt` is written next to `KMZ_EXPORT`: input files, pipeline folder and a short
  SHA-256 of `radiologs_rca_kmz_export.py`, every KMZ with size and placemark count, and all notes.
* Speed: about 7 to 9 minutes for 66 KMZ files from 43166 rows (measured on the Q4 2026 data).

Exit codes of `radiologs_rca_merged_to_kmz.py`: 0 success; 1 input or setup problem (input not found,
pipeline folder not found, a required column missing, Pillow not installed); 2 a KMZ could not
be written because it is open in Google Earth or another program; 3 a KMZ failed to build or
failed the check; 4 unexpected error.

Use the same version of the pipeline files that produced the data. If a run reports that
`File_Name` or `RANConfiguration` had to be rebuilt, the data came from a pipeline build that
differs from `Production_V1.1`; compare the pipeline files with the package version.

## Check of the Q4 2026 run (OUTPUT_2026Q4_261111-261215)

33 run folders, 7 days (2026-11-11 to 2026-11-19), three nested duplicate folders skipped.

| File | Rows |
|---|---|
| `Consolidated_Dataset.csv` | 43166 |
| `RCA_Summary.csv` | 66 (33 calls, UE A and UE B) |
| `Aggregate.csv` | 66 |
| `Matched_Calls_Summary.csv` | 33 |
| `row_voice_cdr.csv` | 33 |
| `RCA_Aggr_Metrics_PCell.csv` | 66 |
| `RCA_Aggr_Metrics_LTE_NCell.csv` | 464 |
| `RCA_Aggr_Metrics_LTE_SCell.csv` | 16 |
| `RCA_Aggr_Metrics_NR_LNCell.csv` | 139 |
| `RCA_Aggr_Metrics_NR_NCell.csv` | 41 |
| `RCA_Aggr_Metrics_NR_SCell.csv` | 3 |

The `KMZ_EXPORT` folders of all 33 run folders were empty (the KMZ step of the pipeline reported
`KMZ export auto-run failed: 'File_Name'` in `stage2.log`), so the merge copied no KMZ files.
`radiologs_rca_merged_to_kmz.py` then built 66 KMZ files (33 calls, UE A and UE B) from the merged
`Consolidated_Dataset.csv`: every `RCA_Summary.csv` (JoinID, UE) pair has its KMZ, and one KMZ
(UE A of call `0x707D83413CCE55E34EF1283CF3038C2F`, 3 rows without measurements) is empty.

## Files in this package

* `radiologs_rca_merge_outputs.py` - merges the run folders into `_MERGED`
* `radiologs_rca_merged_to_kmz.py` - builds the KMZ files from the merged Consolidated Dataset
* `README.md` - this file

## Changelog

* 1.1 - added `radiologs_rca_merged_to_kmz.py`.
* 1.0 - first release (`radiologs_rca_merge_outputs.py`).
