RadioLogs RCA V1.2 (2026-12-09)
-------------------------------
Changes from V1.1 (Yuri's version, kept as it was in ../V1.1):
- The generic categories say why, as their RCA_Subcategory (and the Final_RCA_Subcategory of the call takes the
  subcategory of the side its category comes from), so they map to the Root Cause Catalog of DT-Analyzer:
    UNKNOWN     -> "No logfile matched" (no logfile of the drive test for the call) or "No radio measurements"
    Other LTE   -> "RSRP not available" (no PCell RSRP in the window) or "No radio rule matched"
    Other NR    -> "RSRP not available" or "No radio rule matched"
    Other GSM   -> "GSM not analysed";  Other UMTS -> "UMTS not analysed"
- Nothing else changed (same rules, same thresholds, same outputs and columns).

RadioLogs RCA package note (2026-12-04)
----------------------------------
- Files renamed from rca_* to radiologs_rca_* (rca_config.json -> radiologs_rca_config.json); the imports between the
  modules follow the new names. Nothing else changed in the logic.
- radiologs_rca_cdr_pipeline.py (stage 1) takes --config like stage 2 (before, it always read the config next to it).
- radiologs_rca_merge_outputs.py and radiologs_rca_merged_to_kmz.py are the merge tools (Merge_Outputs V1.0, README_merge.md).
- requirements.txt: the versions verified with Python 3.15, pandas 3 and numpy 2 (the Python of DT-Analyzer).
- The runner of the package (../radiologs_rca_runner, see ../README.md) runs these scripts day by day on a schedule.

RCA Automation Pipeline - Production Package V1.1
==================================================

This folder contains everything needed to build and run the Automated
Rule-Based RCA pipeline. For full details, read RCA_Pipeline_Operating_Guide_4.3.docx.

------------------------------------------------------------------
START HERE
------------------------------------------------------------------

1. INSTALL (Python 3.11.6, on PATH)

   cd <this folder>
   python -m venv .venv
   .venv\Scripts\activate            (Windows)   or   source .venv/bin/activate (Linux)
   pip install -r requirements.txt

   For an exact, reproducible environment instead, use the pinned set:
   pip install -r requirements.lock

   Optional: to decrypt security-protected NAS messages, also install CryptoMobile
   (pip install CryptoMobile). Not required for the RCA result. See guide section 23.

2. PUT YOUR INPUT DATA IN PLACE

   CDR\        - put the Voice and Data CDR .csv files here
                 (a file whose name contains the word "Data" is read as data sessions)
   LOGFILES\   - put the SQC logfiles here (the folder passed must directly contain the .sqc files)
   OUTPUT\     - results are written here

   Note: paths are NOT hard-coded. You may use any folders and pass them on the
   command line (see below). These three folders are provided only as a convention.

3. RUN (two stages)

   Stage 1 - build the Consolidated Dataset:
     python radiologs_rca_cdr_pipeline.py --cdr-path "CDR\<your_cdr>.csv" --logfiles-dir "LOGFILES" --output-dir "OUTPUT"

   Stage 2 - aggregate, classify (RCA) and export maps (runs engine + KMZ automatically):
     python radiologs_rca_aggregation.py --input "OUTPUT\Consolidated_Dataset.csv" --output-dir "OUTPUT"

   Quote every path that contains spaces. Pass multiple CDR files after --cdr-path, each quoted.

4. VERIFY THE RUN

   - Consolidated_Dataset.csv exists and is non-empty after stage 1.
   - RCA_Summary.csv exists with the root-cause columns filled after stage 2.
   - The stage-1 summary line "Items skipped on error" is zero in a clean run.
     A non-zero value means one or more corrupt/unreadable logfile parts were
     skipped so the run could finish (see CHANGELOG V1.1). The run is still valid;
     only the skipped parts are missing. Each skipped part is named in a
     "Skipping corrupt .sqz" warning line in the stage-1 log.
   - Do not rely on the exit code alone (pandas warnings can make it non-zero on a
     successful run). See guide section 24.

------------------------------------------------------------------
FILES IN THIS PACKAGE
------------------------------------------------------------------
  radiologs_rca_cdr_pipeline.py   Stage 1 - you run this.
  radiologs_rca_aggregation.py    Stage 2 - you run this (calls engine, KMZ export, legends).
  radiologs_rca_parser.py         Called for you - reads SQC logs, builds measurement tables.
  radiologs_rca_l3_decoder.py     Called for you - decodes RRC/NAS/SIP signalling (pycrate).
  radiologs_rca_engine.py         Called for you - applies the rules, decides the root cause.
  radiologs_rca_kmz_export.py     Called for you - draws the Google Earth map files.
  radiologs_rca_kmz_legends.py    Called for you - builds the map legend slide deck.
  radiologs_rca_config.json       Thresholds and switches (no file paths). See guide section 11.
  requirements.txt      Python dependencies.
  requirements.lock     Exact pinned versions (pip freeze) for reproducible builds.
  RCA_Pipeline_Operating_Guide_4.3.docx   The full deployment / operating / production guide.
  CDR\ LOGFILES\ OUTPUT\               Input/output placeholders (see step 2).

You run only two files (radiologs_rca_cdr_pipeline.py, then radiologs_rca_aggregation.py); the other
five Python modules are imported automatically.

------------------------------------------------------------------
CHANGELOG
------------------------------------------------------------------
V1.1
  - Robustness: stage 1 (radiologs_rca_cdr_pipeline.py) no longer aborts when an individual
    logfile part (.sqz inside an .sqc) is corrupt or only partially available.
    The affected part is skipped with a "Skipping corrupt .sqz" warning, counted
    in "Items skipped on error", and the rest of the day is processed normally.
    This lets a software engineer run the pipeline by hand on real cloud data
    (where an occasional source file can be damaged) without the whole run failing.
  - Robustness: the RCA engine (radiologs_rca_engine.py) no longer fails with a 'JoinID'
    error on days whose LTE SCell aggregation table is empty (for example, days
    that contain only data sessions). Empty aggregation tables keep their columns,
    so per-UE classification runs and RCA_Summary is produced as expected.
  - No changes to inputs, outputs, file formats, configuration keys or the command
    line. V1.1 is a drop-in replacement for V1.0.
  - Operating Guide updated to version 4.3 (documents the per-part skip of a
    corrupt .sqz inside a valid .sqc).

V1.0
  - Initial production release.

Package version: V1.1
