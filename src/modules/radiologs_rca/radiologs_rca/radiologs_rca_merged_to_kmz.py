#!/usr/bin/env python3
"""
radiologs_rca_merged_to_kmz.py - build the Google Earth KMZ files from a merged Consolidated Dataset.

It reads the Consolidated_Dataset.csv written by radiologs_rca_merge_outputs.py (or any Consolidated
Dataset of the RCA pipeline) and writes one KMZ per (JoinID, UE) into <output-dir>\\KMZ_EXPORT,
exactly as the pipeline does: same layers, same colours, same file names
(for example UK_Q4_NSA_2026_Voice_3_CALL_20261111-13_0x22F3..._A.kmz).

The KMZ drawing code is NOT duplicated here. The script imports radiologs_rca_kmz_export.py and
radiologs_rca_aggregation.py (for the config loader) from the pipeline folder, so the KMZ files always
look like the pipeline ones. Use the same pipeline version that produced the data.

Because the colours of cells, PCI and EARFCN values are assigned over the whole file,
all calls in one merged file share one colour scheme (a per-run KMZ only knows its own call).

Missing columns that old pipeline builds do not write are rebuilt the same way the
pipeline builds them:
  File_Name        = Source_File_Name (the .mf log file name; gives the date and hour in the KMZ name)
  RANConfiguration = first non-empty value of the *_RANConfiguration columns

Typical use (after radiologs_rca_merge_outputs.py):
  python radiologs_rca_merged_to_kmz.py --input "D:\\RCAAutomation\\OUTPUT_2026Q4_261111-261215\\_MERGED" ^
         --pipeline-dir "D:\\RCAAutomation\\Production_V1.1"

Exit codes: 0 success, 1 input or setup error, 2 a KMZ file could not be written (locked),
            3 some KMZ failed to build or verification failed, 4 unexpected error.
"""
import argparse
import datetime
import glob
import hashlib
import os
import platform
import re
import sys
import traceback
import zipfile

VERSION = "1.0"
CONSOLIDATED = "Consolidated_Dataset.csv"
REQUIRED_COLUMNS = ("JoinID", "UE", "Latitude", "Longitude", "EventFullDate")


class KmzToolError(Exception):
    def __init__(self, message, code=4):
        Exception.__init__(self, message)
        self.code = code


def log(msg):
    print(msg)
    sys.stdout.flush()


def sha256_prefix(path, n=16):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:n]


# ---------------------------------------------------------------- setup
def locate_pipeline(arg):
    """Folder that holds radiologs_rca_kmz_export.py, radiologs_rca_aggregation.py and radiologs_rca_config.json."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [arg] if arg else [
        os.environ.get("RADIOLOGS_RCA_PIPELINE_DIR"),
        here,
        os.path.join(here, "..", "Production_V1.1"),
    ]
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "radiologs_rca_kmz_export.py")) and os.path.isfile(os.path.join(c, "radiologs_rca_aggregation.py")):
            return os.path.abspath(c)
    raise KmzToolError("Pipeline folder not found. Pass --pipeline-dir <folder with radiologs_rca_kmz_export.py and radiologs_rca_aggregation.py> "
                       "(or set the RADIOLOGS_RCA_PIPELINE_DIR environment variable).", 1)


def natural_key(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", os.path.basename(path))]


def find_inputs(arg):
    """A Consolidated CSV file, or a folder holding Consolidated_Dataset.csv / Consolidated_Dataset_<n>.csv."""
    p = os.path.abspath(arg)
    if os.path.isfile(p):
        return [p], os.path.dirname(p)
    if not os.path.isdir(p):
        raise KmzToolError("Input not found: %s" % p, 1)
    files = []
    if os.path.isfile(os.path.join(p, CONSOLIDATED)):
        files = [os.path.join(p, CONSOLIDATED)]
    else:
        files = sorted(glob.glob(os.path.join(p, "Consolidated_Dataset_*.csv")), key=natural_key)
    if not files:
        raise KmzToolError("No Consolidated_Dataset.csv or Consolidated_Dataset_<n>.csv in %s" % p, 1)
    return files, p


def ensure_columns(df, notes):
    """Rebuild File_Name and RANConfiguration when the pipeline build did not write them."""
    if "File_Name" not in df.columns:
        if "Source_File_Name" in df.columns:
            df["File_Name"] = df["Source_File_Name"]
            notes.append("File_Name was missing and was rebuilt from Source_File_Name")
        else:
            df["File_Name"] = None
            notes.append("File_Name and Source_File_Name are missing: the date and hour in the KMZ names will be NA")
    if "RANConfiguration" not in df.columns:
        ran_cols = [c for c in df.columns if c.endswith("_RANConfiguration")]
        if ran_cols:
            df["RANConfiguration"] = df[ran_cols].bfill(axis=1).iloc[:, 0]
            notes.append("RANConfiguration was missing and was rebuilt from %d *_RANConfiguration columns" % len(ran_cols))
        else:
            df["RANConfiguration"] = None
            notes.append("RANConfiguration and *_RANConfiguration columns are missing: the RAN_Configuration layer will be empty")
    return df


def verify_kmz(path):
    """Return (ok, placemarks, message)."""
    try:
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                return False, 0, "corrupt zip member"
            if "doc.kml" not in z.namelist():
                return False, 0, "doc.kml missing"
            kml = z.read("doc.kml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, OSError) as exc:
        return False, 0, str(exc)
    n = kml.count("<Placemark>")
    if not kml.rstrip().endswith("</kml>"):
        return False, n, "doc.kml is not closed"
    if n == 0:
        # a valid file; the call has no measurements, events or L3 messages for this UE
        return True, 0, "no placemarks (no measurements for this UE in the data)"
    return True, n, ""


# ---------------------------------------------------------------- main work
def run(args):
    pipe = locate_pipeline(args.pipeline_dir)
    config_path = os.path.abspath(args.config) if args.config else os.path.join(pipe, "radiologs_rca_config.json")
    if not os.path.isfile(config_path):
        raise KmzToolError("Config file not found: %s (use --config)" % config_path, 1)
    inputs, in_dir = find_inputs(args.input)
    out_root = os.path.abspath(args.output_dir) if args.output_dir else in_dir
    kmz_dir = os.path.join(out_root, "KMZ_EXPORT")

    sys.path.insert(0, pipe)
    try:
        import pandas as pd
        import radiologs_rca_kmz_export as K
        from radiologs_rca_aggregation import load_config
    except ImportError as exc:
        raise KmzToolError("Cannot import the pipeline modules or their packages (%s). Install the pipeline requirements "
                           "(pandas, numpy, Pillow) and check --pipeline-dir." % exc, 1)
    if not getattr(K, "_PIL_OK", False):
        raise KmzToolError("Pillow is not installed; it is needed to draw the KMZ icons (pip install Pillow).", 1)

    cfg = load_config(config_path)
    rsrp_low_lte = cfg["LTE"]["RSRP_Low_dBm"]
    rsrp_low_nr = cfg["NR"]["RSRP_Low_dBm"]

    os.makedirs(kmz_dir, exist_ok=True)
    if args.clean:
        for old in glob.glob(os.path.join(kmz_dir, "*.kmz")):
            try:
                os.remove(old)
            except OSError as exc:
                raise KmzToolError("Cannot delete %s (%s). Close Google Earth or any program that has it open." % (old, exc), 2)

    notes, written, skipped, failed, locked = [], [], [], [], []
    seen_names = {}
    total_rows = 0
    limit = args.limit or 0
    done_groups = 0

    for path in inputs:
        log("Reading %s" % path)
        df = pd.read_csv(path, low_memory=False)
        log("  %d rows, %d columns" % df.shape)
        missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
        if missing:
            raise KmzToolError("%s lacks required columns: %s" % (path, ", ".join(missing)), 1)
        total_rows += len(df)
        df = ensure_columns(df, notes)
        exp = K.KmzExporter(df, rsrp_low_lte, rsrp_low_nr)

        for (join_id, ue), g in df.groupby(["JoinID", "UE"]):
            if limit and done_groups >= limit:
                break
            done_groups += 1
            gc = g[g["Latitude"].notna() & g["Longitude"].notna()]
            if gc.empty:
                skipped.append("%s %s" % (join_id, ue))
                continue
            campaign = K._nosep(g["Campaign"].dropna().iloc[0]) if "Campaign" in g and g["Campaign"].notna().any() else "NA"
            operator = K._nosep(g["Operator"].dropna().iloc[0]) if "Operator" in g and g["Operator"].notna().any() else "NA"
            stype = K._nosep(g["Session_Type"].dropna().iloc[0]) if "Session_Type" in g and g["Session_Type"].notna().any() else "NA"
            dh = "NA"
            fn = g["File_Name"].dropna()
            if not fn.empty:
                s = str(fn.iloc[0])
                if re.match(r"\d{4}-\d{2}-\d{2}-\d{2}", s):
                    dh = "%s%s%s-%s" % (s[0:4], s[5:7], s[8:10], s[11:13])
            if str(ue) == "Data":
                name = "%s_Data_%s_%s_%s_%s_D" % (campaign, operator, stype, dh, join_id)
            else:
                name = "%s_Voice_%s_%s_%s_%s_%s" % (campaign, operator, stype, dh, join_id, ue)
            if name in seen_names:
                notes.append("Duplicate KMZ name %s (the same JoinID and UE in more than one input file); the later one overwrites" % name)
            seen_names[name] = path
            target = os.path.join(kmz_dir, name + ".kmz")
            tmp = target + ".tmp"
            try:
                kml = exp.build_kml(g, name)
                exp.write_kmz(kml, tmp)
                os.replace(tmp, target)
            except PermissionError as exc:
                locked.append("%s (%s)" % (name + ".kmz", exc))
                if os.path.exists(tmp):
                    os.remove(tmp)
                continue
            except Exception as exc:
                failed.append("%s: %s" % (name, exc))
                if os.path.exists(tmp):
                    os.remove(tmp)
                continue
            written.append(target)
            if len(written) % 10 == 0:
                log("  %d KMZ written" % len(written))
        if limit and done_groups >= limit:
            break

    # verify every KMZ that was written
    problems, report_rows, empty = [], [], []
    for p in written:
        ok, n, msg = verify_kmz(p)
        status = "OK" if (ok and not msg) else ("WARN: " + msg if ok else "BAD: " + msg)
        report_rows.append((os.path.basename(p), os.path.getsize(p), n, status))
        if not ok:
            problems.append("%s: %s" % (os.path.basename(p), msg))
        elif msg:
            empty.append(os.path.basename(p))
    if empty:
        notes.append("%d KMZ contain no placemarks (the UE has no measurements in the data): %s" % (len(empty), ", ".join(empty)))

    write_report(out_root, args, pipe, config_path, inputs, total_rows, report_rows, skipped, failed, locked, problems, notes, kmz_dir)

    log("")
    log("KMZ written: %d  | skipped (no coordinates): %d | failed: %d | locked: %d | verification problems: %d"
        % (len(written), len(skipped), len(failed), len(locked), len(problems)))
    log("Output folder: %s" % kmz_dir)
    for n in sorted(set(notes)):
        log("NOTE: " + n)
    for item in (locked + failed + problems)[:10]:
        log("PROBLEM: " + item)
    if locked:
        raise KmzToolError("%d KMZ file(s) could not be written because they are locked. Close Google Earth or any program that has them open and run again." % len(locked), 2)
    if failed or problems:
        raise KmzToolError("%d KMZ file(s) failed to build or verify. See KMZ_Report.txt." % (len(failed) + len(problems)), 3)
    if not written:
        raise KmzToolError("No KMZ file was written (no rows with coordinates?).", 3)
    return 0


def write_report(out_root, args, pipe, config_path, inputs, total_rows, rows, skipped, failed, locked, problems, notes, kmz_dir):
    L = ["KMZ build report", "================",
         "Script version : %s" % VERSION,
         "Created        : %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
         "Python         : %s on %s" % (platform.python_version(), platform.system()),
         "Pipeline folder: %s" % pipe,
         "  radiologs_rca_kmz_export.py sha256 (first 16): %s" % sha256_prefix(os.path.join(pipe, "radiologs_rca_kmz_export.py")),
         "Config         : %s" % config_path,
         "Output folder  : %s" % kmz_dir,
         "Input files    : %d, %d rows in total" % (len(inputs), total_rows)]
    L += ["  " + p for p in inputs]
    L += ["", "KMZ files written: %d" % len(rows), "skipped (no coordinates): %d" % len(skipped), ""]
    L.append("%-90s %10s %11s  %s" % ("File", "Bytes", "Placemarks", "Check"))
    for name, size, n, st in sorted(rows):
        L.append("%-90s %10d %11d  %s" % (name, size, n, st))
    if skipped:
        L += ["", "Groups skipped (no coordinates): " + ", ".join(skipped)]
    for title, items in (("Locked", locked), ("Failed to build", failed), ("Verification problems", problems)):
        if items:
            L += ["", "%s (%d)" % (title, len(items))] + ["  - " + i for i in items]
    if notes:
        L += ["", "Notes"] + ["  - " + n for n in sorted(set(notes))]
    with open(os.path.join(out_root, "KMZ_Report.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")


def parse_args(argv):
    p = argparse.ArgumentParser(description="Build KMZ files (one per JoinID and UE) from a merged Consolidated Dataset.")
    p.add_argument("--input", "-i", required=True,
                   help="the _MERGED folder (or a Consolidated_Dataset CSV file)")
    p.add_argument("--output-dir", "-d", default=None,
                   help="folder in which KMZ_EXPORT is created (default: the input folder)")
    p.add_argument("--pipeline-dir", default=None,
                   help="folder with radiologs_rca_kmz_export.py, radiologs_rca_aggregation.py, radiologs_rca_config.json "
                        "(default: RADIOLOGS_RCA_PIPELINE_DIR, this script's folder, or ..\\Production_V1.1)")
    p.add_argument("--config", default=None, help="radiologs_rca_config.json (default: the one in the pipeline folder)")
    p.add_argument("--clean", action="store_true", help="delete the existing *.kmz in KMZ_EXPORT before writing")
    p.add_argument("--limit", type=int, default=0, help="build only the first N (JoinID, UE) groups (for a quick test)")
    p.add_argument("--version", action="version", version="merged_to_kmz " + VERSION)
    return p.parse_args(argv)


def main(argv=None):
    try:
        return run(parse_args(argv))
    except KmzToolError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return exc.code
    except Exception:
        traceback.print_exc()
        return 4


if __name__ == "__main__":
    sys.exit(main())
