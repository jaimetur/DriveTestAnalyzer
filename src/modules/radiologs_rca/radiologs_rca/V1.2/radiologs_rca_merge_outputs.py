#!/usr/bin/env python3
"""
radiologs_rca_merge_outputs.py - merge the per-run output folders of the RCA pipeline into one _MERGED folder.

The RCA pipeline writes one output folder per run (a day folder such as 2026-09-24, or a
per-call folder such as row_00023_2026-11-11). This script scans the direct sub folders of
an input folder and merges the files with the same name into single files:

  * every *.csv           -> one CSV per file name, two columns added at the front:
                             Log_Day (date taken from the folder name) and Run_Folder
  * Consolidated_Dataset  -> split into Consolidated_Dataset_1.csv, _2.csv, ... when it would
                             exceed --max-rows rows; a day is never split between two files
  * every *.log           -> one log per file name, with a "===== <folder> =====" header per run
  * every *.pptx          -> copied to _MERGED/<file stem>/<folder>__<file name>
  * KMZ_EXPORT/*.kmz      -> copied to _MERGED/KMZ_EXPORT (name collisions are renamed)

The result is built in a temporary folder and put in place only when all checks pass, so a
failed run never leaves a half written _MERGED. Re-running rebuilds _MERGED from scratch.
Only the Python standard library is used (Python 3.8 or newer).

Exit codes: 0 success, 1 input error, 2 output folder locked (close open files),
            3 verification failed, 4 unexpected error.
"""
import argparse
import csv
import datetime
import hashlib
import os
import platform
import re
import shutil
import sys
import traceback
from collections import OrderedDict, defaultdict

VERSION = "1.0"
DEFAULT_MAX_ROWS = 900000
EXCEL_MAX_ROWS = 1048575
CONSOLIDATED = "Consolidated_Dataset.csv"
MARKER_FILES = ("RCA_Summary.csv", CONSOLIDATED)
OUTPUT_NAME = "_MERGED"
PREFIX_COLUMNS = ("Log_Day", "Run_Folder")
DAY_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class MergeError(Exception):
    """An error with a user readable message and a process exit code."""

    def __init__(self, message, code=4):
        Exception.__init__(self, message)
        self.code = code


def raise_csv_field_limit():
    """Allow very long CSV fields (decoded L3 text can be large)."""
    limit = sys.maxsize
    while True:
        try:
            csv.field_size_limit(limit)
            return
        except OverflowError:
            limit = int(limit / 10)


# ---------------------------------------------------------------- helpers
def log(msg):
    print(msg)
    sys.stdout.flush()


def sha256_of(path, block=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(block)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def day_from_name(name):
    """Last valid YYYY-MM-DD found in a folder name, or an empty string."""
    found = ""
    for m in DAY_RE.finditer(name):
        try:
            datetime.datetime.strptime(m.group(1), "%Y-%m-%d")
            found = m.group(1)
        except ValueError:
            pass
    return found


def day_sort_key(day):
    return (day == "", day)


# ---------------------------------------------------------------- discovery
class Run(object):
    """One run folder (a direct sub folder of the input folder)."""

    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.day = day_from_name(name)
        self.files = sorted(f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f)))


def discover_runs(input_dir, output_dir):
    """Direct sub folders that contain at least one marker output file."""
    runs, skipped = [], []
    out_abs = os.path.abspath(output_dir)
    for name in sorted(os.listdir(input_dir)):
        path = os.path.join(input_dir, name)
        if not os.path.isdir(path) or name.startswith((".", "_")) or os.path.abspath(path) == out_abs:
            continue
        files = set(os.listdir(path))
        if any(m in files for m in MARKER_FILES):
            runs.append(Run(name, path))
        else:
            skipped.append(name)
    runs.sort(key=lambda r: (day_sort_key(r.day), r.name))
    return runs, skipped


def find_nested(runs):
    """Run folders that were copied inside another run folder. They are NOT merged."""
    by_name = dict((r.name, r) for r in runs)
    findings = []
    for r in runs:
        for sub in sorted(os.listdir(r.path)):
            sp = os.path.join(r.path, sub)
            if not os.path.isdir(sp) or sub == "KMZ_EXPORT":
                continue
            inner = set(os.listdir(sp))
            if not any(m in inner for m in MARKER_FILES):
                continue
            twin = by_name.get(sub)
            if twin is None:
                findings.append((r.name, sub, "no top level folder with this name; NOT merged, move it up if it must be included"))
                continue
            same, diff = 0, []
            for f in sorted(inner):
                a, b = os.path.join(sp, f), os.path.join(twin.path, f)
                if f.lower().endswith(".csv") and os.path.isfile(a) and os.path.isfile(b):
                    if sha256_of(a) == sha256_of(b):
                        same += 1
                    else:
                        diff.append(f)
            if diff:
                findings.append((r.name, sub, "DIFFERS from the top level folder in: " + ", ".join(diff) + " (NOT merged)"))
            else:
                findings.append((r.name, sub, "identical copy of the top level folder (%d CSV files compared); skipped" % same))
    return findings


# ---------------------------------------------------------------- CSV pass 1
class CsvInfo(object):
    def __init__(self, run, name, path):
        self.run, self.name, self.path = run, name, path
        self.encoding = "utf-8-sig"
        self.header = []
        self.rows = 0
        self.ragged = 0


def scan_csv(info):
    """Read header and count data rows. Falls back to cp1252 if the file is not UTF-8."""
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(info.path, "r", encoding=enc, newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, [])
                rows = ragged = 0
                for row in reader:
                    if not row:
                        continue
                    rows += 1
                    if len(row) != len(header):
                        ragged += 1
            info.encoding, info.header, info.rows, info.ragged = enc, header, rows, ragged
            return
        except UnicodeDecodeError:
            continue
    raise MergeError("Cannot decode %s as UTF-8 or cp1252" % info.path, 1)


def collect_csvs(runs):
    """name -> list of CsvInfo, sorted by run order."""
    out = OrderedDict()
    names = sorted(set(f for r in runs for f in r.files if f.lower().endswith(".csv")))
    for name in names:
        out[name] = []
        for r in runs:
            if name in r.files:
                info = CsvInfo(r, name, os.path.join(r.path, name))
                scan_csv(info)
                out[name].append(info)
    return out


def union_header(infos):
    union = []
    for i in infos:
        for c in i.header:
            if c not in union:
                union.append(c)
    return union


# ---------------------------------------------------------------- CSV pass 2
def prefix_for(union):
    return [c for c in PREFIX_COLUMNS if c not in union]


def write_csv(out_path, infos, union, expected_counter):
    """Stream the rows of infos into out_path. Returns rows written per Log_Day."""
    prefix = prefix_for(union)
    per_day = defaultdict(int)
    total = 0
    with open(out_path, "w", encoding="utf-8", newline="") as out_fh:
        writer = csv.writer(out_fh, lineterminator="\n")
        writer.writerow(prefix + union)
        for info in infos:
            if not info.header:
                continue
            same = info.header == union
            idx = None if same else [info.header.index(c) if c in info.header else -1 for c in union]
            pre = []
            for c in prefix:
                pre.append(info.run.day if c == "Log_Day" else info.run.name)
            width = len(info.header)
            with open(info.path, "r", encoding=info.encoding, newline="") as fh:
                reader = csv.reader(fh)
                next(reader, None)
                for row in reader:
                    if not row:
                        continue
                    if len(row) != width:
                        row = (row + [""] * width)[:width]
                    if idx is not None:
                        row = [row[i] if i >= 0 else "" for i in idx]
                    writer.writerow(pre + row)
                    total += 1
                    per_day[info.run.day] += 1
    expected_counter[out_path] = total
    return per_day


def count_rows(path):
    with open(path, "r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        next(reader, None)
        return sum(1 for row in reader if row)


def plan_chunks(infos, max_rows):
    """Group run files by day, then pack whole days into chunks of at most max_rows rows."""
    days = OrderedDict()
    for i in sorted(infos, key=lambda x: (day_sort_key(x.run.day), x.run.name)):
        days.setdefault(i.run.day, []).append(i)
    chunks, cur, cur_rows, warnings = [], [], 0, []
    for day, items in days.items():
        n = sum(i.rows for i in items)
        if n > max_rows:
            warnings.append("Day %s has %d rows, more than --max-rows %d; it is kept whole in its own file" % (day or "(no date)", n, max_rows))
        if cur and cur_rows + n > max_rows:
            chunks.append(cur)
            cur, cur_rows = [], 0
        cur.extend(items)
        cur_rows += n
    if cur:
        chunks.append(cur)
    return chunks, warnings


# ---------------------------------------------------------------- other file types
def merge_logs(runs, tmp):
    results = OrderedDict()
    names = sorted(set(f for r in runs for f in r.files if f.lower().endswith(".log")))
    for name in names:
        n = 0
        with open(os.path.join(tmp, name), "w", encoding="utf-8", newline="\n") as out:
            for r in runs:
                if name not in r.files:
                    continue
                out.write("===== %s =====\n" % r.name)
                with open(os.path.join(r.path, name), "r", encoding="utf-8", errors="replace", newline="") as fh:
                    text = fh.read().replace("\r\n", "\n")
                out.write(text if text.endswith("\n") else text + "\n")
                out.write("\n")
                n += 1
        results[name] = n
    return results


def copy_pptx(runs, tmp):
    results = OrderedDict()
    for r in runs:
        for f in r.files:
            if f.lower().endswith(".pptx"):
                folder = os.path.join(tmp, os.path.splitext(f)[0])
                if not os.path.isdir(folder):
                    os.makedirs(folder)
                shutil.copy2(os.path.join(r.path, f), os.path.join(folder, "%s__%s" % (r.name, f)))
                results[f] = results.get(f, 0) + 1
    return results


def copy_kmz(runs, tmp):
    """Copy every .kmz from every KMZ_EXPORT folder into one folder; rename on real collisions."""
    dest = os.path.join(tmp, "KMZ_EXPORT")
    os.makedirs(dest)
    copied = identical = renamed = 0
    other = defaultdict(int)
    for r in runs:
        root = os.path.join(r.path, "KMZ_EXPORT")
        if not os.path.isdir(root):
            continue
        for cur, _dirs, files in os.walk(root):
            for f in sorted(files):
                src = os.path.join(cur, f)
                if not f.lower().endswith(".kmz"):
                    other[os.path.splitext(f)[1].lower() or "(no extension)"] += 1
                    continue
                target = os.path.join(dest, f)
                if os.path.exists(target):
                    if sha256_of(target) == sha256_of(src):
                        identical += 1
                        continue
                    stem, ext = os.path.splitext(f)
                    target = os.path.join(dest, "%s__%s%s" % (stem, r.name, ext))
                    renamed += 1
                shutil.copy2(src, target)
                copied += 1
    return copied, identical, renamed, dict(other)


def unhandled_files(runs):
    """File types found in run folders that the script does not merge."""
    seen = defaultdict(int)
    for r in runs:
        for f in r.files:
            ext = os.path.splitext(f)[1].lower()
            if ext not in (".csv", ".log", ".pptx"):
                seen[ext or "(no extension)"] += 1
    return dict(seen)


# ---------------------------------------------------------------- build
def build(runs, skipped, nested, tmp, max_rows, input_dir, final_output):
    warnings, expected, files_out = [], {}, OrderedDict()
    per_day = OrderedDict()
    csvs = collect_csvs(runs)
    log("Found %d run folders and %d distinct CSV file names." % (len(runs), len(csvs)))

    for name, infos in csvs.items():
        union = union_header(infos)
        variants = set(tuple(i.header) for i in infos if i.header)
        if len(variants) > 1:
            warnings.append("%s: %d different headers; merged on the union of columns, missing values left empty" % (name, len(variants)))
        for i in infos:
            if i.ragged:
                warnings.append("%s in %s: %d rows with a wrong number of fields (padded or truncated)" % (name, i.run.name, i.ragged))
        if name == CONSOLIDATED:
            chunks, w = plan_chunks(infos, max_rows)
            warnings.extend(w)
            for n, chunk in enumerate(chunks, 1):
                out_name = name if len(chunks) == 1 else "%s_%d.csv" % (name[:-4], n)
                days = sorted(set(i.run.day for i in chunk), key=day_sort_key)
                pd = write_csv(os.path.join(tmp, out_name), chunk, union, expected)
                files_out[out_name] = (expected[os.path.join(tmp, out_name)], len(chunk), "%s .. %s" % (days[0] or "(no date)", days[-1] or "(no date)"))
                per_day.setdefault(name, defaultdict(int))
                for d, c in pd.items():
                    per_day[name][d] += c
                log("  %-34s %10d rows  (%d runs)" % (out_name, files_out[out_name][0], len(chunk)))
        else:
            out_path = os.path.join(tmp, name)
            pd = write_csv(out_path, infos, union, expected)
            files_out[name] = (expected[out_path], len(infos), "")
            per_day[name] = pd
            if expected[out_path] > EXCEL_MAX_ROWS:
                warnings.append("%s has %d rows, more than Excel can open (%d)" % (name, expected[out_path], EXCEL_MAX_ROWS))
            log("  %-34s %10d rows  (%d runs)" % (name, expected[out_path], len(infos)))

    logs = merge_logs(runs, tmp)
    pptx = copy_pptx(runs, tmp)
    kmz_copied, kmz_same, kmz_renamed, kmz_other = copy_kmz(runs, tmp)
    log("  logs: %s | pptx: %s | KMZ copied: %d" % (dict(logs), dict(pptx), kmz_copied))

    # verification: recount every merged CSV and compare with the sum of the source files
    for name, infos in csvs.items():
        wanted = sum(i.rows for i in infos)
        got = sum(v[0] for k, v in files_out.items() if k == name or (name == CONSOLIDATED and k.startswith("Consolidated_Dataset_")))
        if wanted != got:
            raise MergeError("Verification failed for %s: sources %d rows, written %d rows" % (name, wanted, got), 3)
    for path, rows in expected.items():
        actual = count_rows(path)
        if actual != rows:
            raise MergeError("Verification failed for %s: wrote %d rows, file contains %d" % (os.path.basename(path), rows, actual), 3)

    # duplicate check on the final verdicts
    dup_note = ""
    rs = os.path.join(tmp, "RCA_Summary.csv")
    if os.path.exists(rs):
        with open(rs, "r", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            head = next(reader, [])
            if "JoinID" in head:
                ji = head.index("JoinID")
                ui = head.index("UE") if "UE" in head else None
                keys = defaultdict(int)
                for row in reader:
                    if row:
                        keys[(row[ji], row[ui] if ui is not None else "")] += 1
                dups = sum(1 for v in keys.values() if v > 1)
                joins = len(set(k[0] for k in keys))
                dup_note = "RCA_Summary: %d unique JoinID, %d duplicated (JoinID, UE) pairs" % (joins, dups)
                if dups:
                    warnings.append(dup_note + " (the same event appears in more than one run folder)")

    write_report(tmp, runs, skipped, nested, files_out, per_day, logs, pptx,
                 (kmz_copied, kmz_same, kmz_renamed, kmz_other), unhandled_files(runs), warnings, dup_note, input_dir, final_output, max_rows)
    return warnings


def write_report(tmp, runs, skipped, nested, files_out, per_day, logs, pptx, kmz, other, warnings, dup_note, input_dir, final_output, max_rows):
    L = []
    L.append("RCA output merge report")
    L.append("=======================")
    L.append("Script version : %s" % VERSION)
    L.append("Created        : %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    L.append("Python         : %s on %s" % (platform.python_version(), platform.system()))
    L.append("Input folder   : %s" % input_dir)
    L.append("Output folder  : %s" % final_output)
    L.append("Max rows per Consolidated file: %d (whole days are never split)" % max_rows)
    L.append("")
    days = sorted(set(r.day for r in runs), key=day_sort_key)
    L.append("Run folders merged: %d, covering %d day(s): %s" % (len(runs), len(days), ", ".join(d or "(no date)" for d in days)))
    if skipped:
        L.append("Folders skipped (no RCA_Summary.csv or Consolidated_Dataset.csv): %s" % ", ".join(skipped))
    L.append("")
    L.append("Merged CSV files (rows exclude the header)")
    L.append("------------------------------------------")
    for name, (rows, n, span) in files_out.items():
        L.append("  %-34s %10d rows   from %3d run folder(s)   %s" % (name, rows, n, span))
    L.append("")
    L.append("Rows per day")
    L.append("------------")
    for name in ("RCA_Summary.csv", CONSOLIDATED):
        if name in per_day:
            L.append("  %s" % name)
            for d in sorted(per_day[name], key=day_sort_key):
                L.append("    %-12s %10d" % (d or "(no date)", per_day[name][d]))
    L.append("")
    L.append("Other merged items")
    L.append("------------------")
    for name, n in logs.items():
        L.append("  %-34s merged from %d run folder(s)" % (name, n))
    for name, n in pptx.items():
        L.append("  %-34s %d file(s) copied to %s/" % (name, n, os.path.splitext(name)[0]))
    L.append("  KMZ_EXPORT: %d copied, %d identical duplicate(s) skipped, %d renamed because of a name collision" % kmz[:3])
    if kmz[3]:
        L.append("  Non-KMZ files found in KMZ_EXPORT folders and NOT copied: %s" % kmz[3])
    L.append("")
    if dup_note:
        L.append(dup_note)
    if nested:
        L.append("")
        L.append("Nested run folders (found inside a run folder, NOT merged)")
        L.append("----------------------------------------------------------")
        for parent, sub, text in nested:
            L.append("  %s / %s : %s" % (parent, sub, text))
    if other:
        L.append("")
        L.append("File types present in run folders that are not merged: %s" % other)
    L.append("")
    L.append("Warnings (%d)" % len(warnings))
    L.append("-------------")
    for w in warnings:
        L.append("  - " + w)
    if not warnings:
        L.append("  none")
    with open(os.path.join(tmp, "Merge_Report.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")


# ---------------------------------------------------------------- main
def swap_into_place(tmp, output):
    old = output + ".old"
    if os.path.isdir(old):
        shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(output):
        try:
            os.rename(output, old)
        except OSError as exc:
            raise MergeError("Cannot replace %s (%s). Close any file from this folder that is open in Excel or another program and run again." % (output, exc), 2)
    os.rename(tmp, output)
    if os.path.isdir(old):
        shutil.rmtree(old, ignore_errors=True)


def probe_output_unlocked(output):
    """Fail early if the existing output folder cannot be renamed (a file in it is open)."""
    if not os.path.isdir(output):
        return
    probe = output + ".probe"
    try:
        os.rename(output, probe)
        os.rename(probe, output)
    except OSError as exc:
        raise MergeError("The existing %s is locked (%s). Close any file from this folder that is open in Excel or another program and run again." % (output, exc), 2)


def run(args):
    input_dir = os.path.abspath(args.input)
    if not os.path.isdir(input_dir):
        raise MergeError("Input folder not found: %s" % input_dir, 1)
    output = os.path.abspath(args.output) if args.output else os.path.join(input_dir, OUTPUT_NAME)
    if args.max_rows < 1:
        raise MergeError("--max-rows must be a positive number", 1)
    runs, skipped = discover_runs(input_dir, output)
    if not runs:
        raise MergeError("No run folders found in %s (a run folder must contain RCA_Summary.csv or Consolidated_Dataset.csv)" % input_dir, 1)
    nested = find_nested(runs)
    for parent, sub, text in nested:
        log("NOTE nested folder %s / %s: %s" % (parent, sub, text))
    probe_output_unlocked(output)
    tmp = output + ".tmp_build"
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    try:
        warnings = build(runs, skipped, nested, tmp, args.max_rows, input_dir, output)
        swap_into_place(tmp, output)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    log("")
    log("Done. %d run folders merged into %s" % (len(runs), output))
    log("%d warning(s). See Merge_Report.txt in the output folder." % len(warnings))
    for w in warnings[:10]:
        log("  WARNING: " + w)
    return 0


def parse_args(argv):
    p = argparse.ArgumentParser(description="Merge the output folders of the RCA pipeline into one _MERGED folder.")
    p.add_argument("--input", "-i", required=True, help="folder that contains the run folders (one sub folder per run)")
    p.add_argument("--output", "-o", default=None, help="output folder (default: <input>/_MERGED)")
    p.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS,
                   help="maximum data rows per Consolidated_Dataset file (default %d)" % DEFAULT_MAX_ROWS)
    p.add_argument("--version", action="version", version="merge_outputs " + VERSION)
    return p.parse_args(argv)


def main(argv=None):
    raise_csv_field_limit()
    try:
        return run(parse_args(argv))
    except MergeError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return exc.code
    except Exception:
        traceback.print_exc()
        return 4


if __name__ == "__main__":
    sys.exit(main())
