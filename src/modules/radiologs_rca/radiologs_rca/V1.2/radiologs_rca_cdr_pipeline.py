"""
RCA Automation — CDR-Driven Pipeline
======================================
Reads Voice CDR → filters Failed/Dropped calls → correlates with SQC log files →
parses metrics for each call's time window → exports Consolidated Datasets per Leg.

Usage:
  python radiologs_rca_cdr_pipeline.py
  python radiologs_rca_cdr_pipeline.py --cdr-path path/to/cdr.csv --logfiles-dir path/to/LOGFILES
  python radiologs_rca_cdr_pipeline.py --output-dir path/to/OUTPUT
"""

import os
import io
import zipfile
import sqlite3
import datetime
import logging
import argparse

import pandas as pd

# Import parser components from radiologs_rca_parser
from radiologs_rca_parser import (
    MVP_MSGTYPES,
    OLE_EPOCH,
    ole_to_datetime,
    extract_mf_from_sqc,
    get_device_info,
    parse_mf_messages,
    build_consolidated_dataset,
    enrich_with_context,
    CONSOLIDATED_COLUMNS,
    MfFile,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("radiologs_rca_cdr_pipeline")


def _config_path() -> str:
    """The configuration file: --config (RADIOLOGS_RCA_CONFIG), else radiologs_rca_config.json next to this script."""
    return os.environ.get('RADIOLOGS_RCA_CONFIG') or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                            'radiologs_rca_config.json')

# Production hardening: counts items skipped due to per-item errors so a
# single corrupt log does not abort an entire batch. Reset per process.
_run_skip_counter = [0]


# ---------------------------------------------------------------------------
# Log-file period detection
# ---------------------------------------------------------------------------

def get_log_date_range(logfiles_dir: str) -> set:
    """Return the set of calendar dates (datetime.date) covered by the SQC
    logfiles in logfiles_dir, derived from the date encoded in each .sqc
    filename (e.g. 'BM01-2026-09-08-...' -> 2026-09-08).

    These dates define which failed calls / data sessions belong to this run:
    only CDR records whose Call_Start_Time falls on one of these dates are
    processed (per task requirement).
    """
    import re as _re
    dates = set()
    for fname in os.listdir(logfiles_dir):
        if not fname.lower().endswith('.sqc'):
            continue
        m = _re.search(r'(\d{4})-(\d{2})-(\d{2})', fname)
        if m:
            try:
                dates.add(datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                pass
    log.info(f"Log-file date range from SQC filenames: "
             f"{sorted(str(d) for d in dates)}")
    return dates


def filter_by_log_dates(df: pd.DataFrame, log_dates: set, label: str) -> pd.DataFrame:
    """Keep only rows whose Call_Start_Time date is in log_dates.
    Records outside the log period (e.g. an earlier measurement week whose
    logs are not part of this run) are dropped entirely."""
    if df.empty or not log_dates:
        return df
    start = pd.to_datetime(df['Call_Start_Time'], errors='coerce')
    mask = start.dt.date.isin(log_dates)
    kept = df[mask].copy()
    dropped = len(df) - len(kept)
    log.info(f"  Log-date filter ({label}): kept {len(kept)}, "
             f"dropped {dropped} outside log period")
    return kept.reset_index(drop=True)


def filter_by_vendor_b_area(df: pd.DataFrame, consider_vendor_b: bool,
                            label: str) -> pd.DataFrame:
    """Optionally restrict to JOIN_IDs that are NOT Vendor B events.

    - consider_vendor_b == True  -> process all rows (no filtering).
    - column 'Vendor_B_Area' absent -> process all rows (behaves as True),
      with a warning.
    - otherwise -> keep only rows where Vendor_B_Area == 'NO' (case-insensitive,
      trimmed). Any other value (e.g. 'YES', blank) is excluded.
    """
    if df.empty:
        return df
    if consider_vendor_b:
        log.info(f"  Vendor B filter ({label}): Consider_Vendor_B_Area=TRUE, "
                 f"processing all {len(df)} rows")
        return df
    if 'Vendor_B_Area' not in df.columns:
        log.warning(f"  Vendor B filter ({label}): 'Vendor_B_Area' column absent "
                    f"in CDR; processing all {len(df)} rows (as if TRUE)")
        return df
    vals = df['Vendor_B_Area'].astype(str).str.strip().str.upper()
    mask = vals == 'NO'
    kept = df[mask].copy()
    dropped = len(df) - len(kept)
    log.info(f"  Vendor B filter ({label}): Consider_Vendor_B_Area=FALSE, "
             f"kept {len(kept)} (Vendor_B_Area=NO), dropped {dropped} (Vendor B / non-NO)")
    return kept.reset_index(drop=True)


def _has_pcell_metrics(parsed: dict) -> bool:
    """Return True if the parsed tables contain enough to determine a PCell:
    an LTE serving cell (FactLTERadio, CarrierIndex==0) with RSRP, OR an NR
    serving cell (FactNR5GRadio, CarrierIndex==0) with RSRP."""
    lte = parsed.get('FactLTERadio')
    if lte is not None and not lte.empty and 'Radio_CarrierIndex' in lte.columns:
        pc = lte[lte['Radio_CarrierIndex'] == 0]
        if not pc.empty and 'Radio_RSRP' in pc.columns and pc['Radio_RSRP'].notna().any():
            return True
    nr = parsed.get('FactNR5GRadio')
    if nr is not None and not nr.empty and 'NRRadio_CarrierIndex' in nr.columns:
        pc = nr[nr['NRRadio_CarrierIndex'] == 0]
        if not pc.empty and 'NRRadio_RSRP' in pc.columns and pc['NRRadio_RSRP'].notna().any():
            return True
    return False


# ---------------------------------------------------------------------------
# CDR reading & filtering
# ---------------------------------------------------------------------------

def read_failed_calls(cdr_path) -> pd.DataFrame:
    """Read Voice CDR(s) and return Failed/Dropped calls with key fields.
    cdr_path can be a string (single file) or list of strings (multiple files).
    """
    if isinstance(cdr_path, str):
        cdr_paths = [cdr_path]
    else:
        cdr_paths = list(cdr_path)

    all_failed = []
    for path in cdr_paths:
        log.info(f"Reading CDR: {os.path.basename(path)}")
        try:
            cdr = pd.read_csv(path, low_memory=False)
        except UnicodeDecodeError:
            cdr = pd.read_csv(path, low_memory=False, encoding='latin-1')
        log.info(f"  Total CDR rows: {len(cdr):,}")

        failed = cdr[cdr['Call_Status'].isin(['Failed', 'Dropped'])].copy()
        log.info(f"  Failed/Dropped: {len(failed):,}")
        all_failed.append(failed)

    combined = pd.concat(all_failed, ignore_index=True)
    log.info(f"Total failed/dropped across all CDRs: {len(combined):,}")

    # Select and clean key columns
    key_cols = [
        'JOIN_ID', 'Call_Status', 'Session_Type', 'Operator', 'Campaign',
        'File_Name_A', 'File_Name_B',
        'Call_Start_Time', 'Call_End_Time',
        'IMSI_A', 'IMSI_B',
        'Failure_Phase', 'Failure_Category', 'Failure_Subcategory',
    ]
    # Carry Vendor_B_Area if present (used for optional Vendor B filtering)
    if 'Vendor_B_Area' in combined.columns:
        key_cols.append('Vendor_B_Area')
    # Carry per-leg start/end GPS coordinates if present (for RCA_Summary)
    for c in ['Call_Start_Latitude_A', 'Call_Start_Longitude_A',
              'Call_End_Latitude_A', 'Call_End_Longitude_A',
              'Call_Start_Latitude_B', 'Call_Start_Longitude_B',
              'Call_End_Latitude_B', 'Call_End_Longitude_B']:
        if c in combined.columns:
            key_cols.append(c)
    result = combined[key_cols].copy()

    # Parse timestamps
    result['Call_Start_Time'] = pd.to_datetime(result['Call_Start_Time'])
    result['Call_End_Time'] = pd.to_datetime(result['Call_End_Time'])

    return result


# ---------------------------------------------------------------------------
# SQC file index builder
# ---------------------------------------------------------------------------

def build_mf_index(logfiles_dir: str) -> tuple:
    """
    Build an index of all .mf files across all SQC archives.
    Returns:
      mf_name_index: {mf_basename: {sqc_path, sqz_name, operator, test_type, leg}}
      imsi_index: {imsi: [{sqc_path, sqz_name, mf_basename, leg, data_start, data_end}, ...]}
    """
    log.info(f"Building .mf file index from: {logfiles_dir}")
    mf_name_index = {}
    imsi_index = {}  # {imsi: [list of mf entries with time ranges]}

    temp_dir = os.path.join(logfiles_dir, '_temp_index')
    os.makedirs(temp_dir, exist_ok=True)

    for sqc_file in sorted(os.listdir(logfiles_dir)):
        if not sqc_file.endswith('.sqc'):
            continue
        sqc_path = os.path.join(logfiles_dir, sqc_file)

        # Production hardening: skip a corrupt or unreadable SQC archive instead
        # of aborting the whole index build. This also skips OneDrive files that
        # have not fully materialised locally (they read as non-zip).
        if not zipfile.is_zipfile(sqc_path):
            log.error(f"  SKIPPING SQC (not a valid zip / not fully downloaded): {sqc_file}")
            _run_skip_counter[0] += 1
            continue

        try:
            _sqc_ctx = zipfile.ZipFile(sqc_path, 'r')
        except Exception as _e:
            log.error(f"  SKIPPING SQC (cannot open: {_e}): {sqc_file}")
            _run_skip_counter[0] += 1
            continue

        with _sqc_ctx as sqc:
            for info in sqc.infolist():
                if not info.filename.endswith('.sqz'):
                    continue

                folder = info.filename.split('/')[0]
                parts = folder.split(' ')
                operator = parts[1] if len(parts) >= 2 else folder
                test_type = ' '.join(parts[3:]) if len(parts) >= 4 else "Unknown"

                sqz_basename = os.path.basename(info.filename)
                if sqz_basename.endswith('-A.sqz'):
                    leg = 'A'
                elif sqz_basename.endswith('-B.sqz'):
                    leg = 'B'
                else:
                    leg = 'S'

                # Index Voice (A/B) and Data (S) legs.
                # Guard against a corrupt/partially-synced .sqz: skip it with a
                # warning instead of aborting the whole run.
                try:
                    sqz_data = sqc.read(info.filename)
                except Exception as _sqz_err:
                    log.warning(f"  Skipping corrupt .sqz '{info.filename}': {str(_sqz_err)[:80]}")
                    _run_skip_counter[0] += 1
                    continue
                sqz_stream = io.BytesIO(sqz_data)
                with zipfile.ZipFile(sqz_stream, 'r') as sqz:
                    for mf_info in sqz.infolist():
                        if mf_info.filename.endswith('.mf'):
                            mf_basename = os.path.basename(mf_info.filename)
                            mf_path = os.path.join(temp_dir, mf_basename)
                            with open(mf_path, 'wb') as f:
                                f.write(sqz.read(mf_info.filename))

                            # Extract IMSI and timestamp range
                            conn = sqlite3.connect(mf_path)
                            try:
                                # IMSI
                                dev_row = conn.execute("SELECT Config FROM Device LIMIT 1").fetchone()
                                imsi = None
                                if dev_row and dev_row[0]:
                                    import xml.etree.ElementTree as ET
                                    try:
                                        root = ET.fromstring(dev_row[0])
                                        imsi = root.findtext('.//Mobile/Imsi', '')
                                    except Exception:
                                        pass

                                # Timestamp range
                                ts_row = conn.execute(
                                    "SELECT MIN(TimeStampCreated), MAX(TimeStampCreated) FROM Message"
                                ).fetchone()
                                data_start = ole_to_datetime(ts_row[0]) if ts_row[0] else None
                                data_end = ole_to_datetime(ts_row[1]) if ts_row[1] else None
                            finally:
                                conn.close()
                            os.remove(mf_path)

                            # Timezone offset (hours): filename local time vs internal UTC min.
                            tz_offset_h = 0
                            try:
                                import re as _re
                                mm = _re.match(r'(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})',
                                               mf_basename)
                                if mm and data_start is not None:
                                    file_dt = datetime.datetime(*map(int, mm.groups()))
                                    tz_offset_h = int(round(
                                        (file_dt - data_start).total_seconds() / 3600.0))
                            except Exception:
                                tz_offset_h = 0

                            entry = {
                                'sqc_path': sqc_path,
                                'sqz_name': info.filename,
                                'mf_basename': mf_basename,
                                'operator': operator,
                                'test_type': test_type,
                                'leg': leg,
                                'imsi': imsi,
                                'data_start': data_start,
                                'data_end': data_end,
                                'tz_offset_h': tz_offset_h,
                            }

                            mf_name_index[mf_basename] = entry

                            if imsi:
                                if imsi not in imsi_index:
                                    imsi_index[imsi] = []
                                imsi_index[imsi].append(entry)

                            break

    # Clean up temp dir
    try:
        os.rmdir(temp_dir)
    except OSError:
        pass

    log.info(f"  Indexed {len(mf_name_index)} .mf files, {len(imsi_index)} unique IMSIs")
    return mf_name_index, imsi_index




# ---------------------------------------------------------------------------
# Correlate CDR calls with available log files
# ---------------------------------------------------------------------------

def correlate_calls_with_logs(failed_calls: pd.DataFrame, imsi_index: dict,
                               mf_name_index: dict) -> pd.DataFrame:
    """
    Match failed calls from CDR with available .mf files using IMSI + time overlap.
    For each call, finds the .mf file where:
      - IMSI matches CDR IMSI_A/IMSI_B
      - Call time window [Call_Start_Time, Call_End_Time] overlaps with .mf data range

    Adds columns: mf_A (mf entry for UE A), mf_B (mf entry for UE B).
    Returns only calls where BOTH A and B have matching .mf data.
    """
    def find_mf_for_imsi_time(imsi, call_start, call_end):
        """Find the .mf file that covers the given IMSI and time range."""
        imsi_str = str(imsi).strip().removesuffix('.0') if pd.notna(imsi) else None
        if not imsi_str or imsi_str not in imsi_index:
            return None
        for entry in imsi_index[imsi_str]:
            if entry['data_start'] and entry['data_end']:
                # Shift CDR (local) times to mf UTC using per-mf offset
                off = entry.get('tz_offset_h', 0) or 0
                cs = call_start - pd.Timedelta(hours=off)
                ce = call_end - pd.Timedelta(hours=off)
                if cs <= entry['data_end'] and ce >= entry['data_start']:
                    return entry
        return None

    matched_rows = []
    for _, call in failed_calls.iterrows():
        call_start = call['Call_Start_Time']
        call_end = call['Call_End_Time']

        mf_a = find_mf_for_imsi_time(call['IMSI_A'], call_start, call_end)
        mf_b = find_mf_for_imsi_time(call['IMSI_B'], call_start, call_end)

        # Keep the call if AT LEAST ONE leg has a matching .mf. The leg without
        # a matching logfile is carried with None basenames and will be emitted
        # as an UNKNOWN placeholder downstream (per task requirement: analyze
        # the leg that has data, mark the other leg UNKNOWN).
        if mf_a is not None or mf_b is not None:
            row = call.copy()
            row['_mf_a_basename'] = mf_a['mf_basename'] if mf_a is not None else None
            row['_mf_a_sqc'] = mf_a['sqc_path'] if mf_a is not None else None
            row['_mf_a_sqz'] = mf_a['sqz_name'] if mf_a is not None else None
            row['_mf_b_basename'] = mf_b['mf_basename'] if mf_b is not None else None
            row['_mf_b_sqc'] = mf_b['sqc_path'] if mf_b is not None else None
            row['_mf_b_sqz'] = mf_b['sqz_name'] if mf_b is not None else None
            matched_rows.append(row)

    if matched_rows:
        matched = pd.DataFrame(matched_rows)
    else:
        matched = pd.DataFrame()

    log.info(f"Correlation (IMSI+time): {len(matched)} / {len(failed_calls)} "
             f"failed calls have matching log files (at least one leg)")

    if len(matched) > 0:
        log.info(f"  By status: {matched['Call_Status'].value_counts().to_dict()}")
        log.info(f"  By type: {matched['Session_Type'].value_counts().to_dict()}")
        log.info(f"  Unique .mf files (A): {matched['_mf_a_basename'].nunique()}")
        log.info(f"  Unique .mf files (B): {matched['_mf_b_basename'].nunique()}")

    return matched

# ---------------------------------------------------------------------------
# Data CDR: read failed Data sessions + correlate (single UE)
# ---------------------------------------------------------------------------

def read_failed_data_sessions(cdr_path) -> pd.DataFrame:
    """Read Data CDR(s) and return Failed/Cutoff sessions with mapped key fields.

    Column mapping (Data CDR -> Consolidated):
      Call_Status      <- Test_Result
      IMSI             <- IMSI
      Session_Type     <- Type_of_Test
      Session_Name     <- Test_Name
      JoinID           <- JOIN_ID
      Call_Start_Time  <- Test_Start_Time
      Call_End_Time    <- Test_End_Time (computed from Test_Start_Time+Test_Duration if empty)
      Session_Duration <- Test_Duration
      File_Name        <- File_Name
    """
    if isinstance(cdr_path, str):
        cdr_paths = [cdr_path]
    else:
        cdr_paths = list(cdr_path)

    all_failed = []
    for path in cdr_paths:
        log.info(f"Reading Data CDR: {os.path.basename(path)}")
        try:
            cdr = pd.read_csv(path, low_memory=False)
        except UnicodeDecodeError:
            cdr = pd.read_csv(path, low_memory=False, encoding='latin-1')
        log.info(f"  Total Data CDR rows: {len(cdr):,}")

        failed = cdr[cdr['Test_Result'].isin(['Failed', 'Cutoff'])].copy()
        log.info(f"  Failed/Cutoff: {len(failed):,}")
        all_failed.append(failed)

    combined = pd.concat(all_failed, ignore_index=True)
    log.info(f"Total failed/cutoff Data sessions across all CDRs: {len(combined):,}")

    # Map to the same schema used by the pipeline
    out = pd.DataFrame()
    out['JOIN_ID'] = combined['JOIN_ID']
    out['Call_Status'] = combined['Test_Result']
    out['Session_Type'] = combined['Type_of_Test']
    out['Session_Name'] = combined['Test_Name']
    out['Operator'] = combined['Operator'] if 'Operator' in combined.columns else None
    out['Campaign'] = combined['Campaign'] if 'Campaign' in combined.columns else None
    out['File_Name'] = combined['File_Name']
    out['IMSI'] = combined['IMSI']
    out['Session_Duration'] = pd.to_numeric(combined['Test_Duration'], errors='coerce')

    # Carry Vendor_B_Area if present (used for optional Vendor B filtering)
    if 'Vendor_B_Area' in combined.columns:
        out['Vendor_B_Area'] = combined['Vendor_B_Area']

    # Carry Data session start GPS coordinates if present (for RCA_Summary)
    if 'Test_Start_Latitude' in combined.columns:
        out['Test_Start_Latitude'] = pd.to_numeric(combined['Test_Start_Latitude'],
                                                    errors='coerce')
    if 'Test_Start_Longitude' in combined.columns:
        out['Test_Start_Longitude'] = pd.to_numeric(combined['Test_Start_Longitude'],
                                                     errors='coerce')

    start = pd.to_datetime(combined['Test_Start_Time'], errors='coerce')
    end = pd.to_datetime(combined['Test_End_Time'], errors='coerce')

    # Compute Call_End_Time from Test_Start_Time + Test_Duration (seconds) where empty
    computed_end = start + pd.to_timedelta(out['Session_Duration'], unit='s')
    end = end.fillna(computed_end)

    out['Call_Start_Time'] = start
    out['Call_End_Time'] = end

    # Drop rows with unusable timestamps
    before = len(out)
    out = out[out['Call_Start_Time'].notna() & out['Call_End_Time'].notna()].copy()
    if len(out) < before:
        log.info(f"  Dropped {before - len(out)} Data sessions with unusable timestamps")

    return out.reset_index(drop=True)


def correlate_data_with_logs(failed_sessions: pd.DataFrame, imsi_index: dict) -> tuple:
    """Match failed Data sessions with .mf files using IMSI + time overlap (single UE).

    Returns (matched_df, missing_df). matched_df has _mf_basename/_mf_sqc/_mf_sqz.
    missing_df holds sessions with no matching .mf (SQC gap).
    """
    def find_mf_for_imsi_time(imsi, s, e):
        imsi_str = str(imsi).strip().removesuffix('.0') if pd.notna(imsi) else None
        if not imsi_str or imsi_str not in imsi_index:
            return None, None
        best = None
        last_entry = None
        for entry in imsi_index[imsi_str]:
            if entry['data_start'] and entry['data_end']:
                last_entry = entry
                # Shift session (local) times to mf UTC using per-mf offset
                off = entry.get('tz_offset_h', 0) or 0
                su = s - pd.Timedelta(hours=off)
                eu = e - pd.Timedelta(hours=off)
                if su <= entry['data_end'] and eu >= entry['data_start']:
                    best = entry
        return best, last_entry

    matched_rows = []
    missing_rows = []
    for _, sess in failed_sessions.iterrows():
        s = sess['Call_Start_Time']
        e = sess['Call_End_Time']
        mf, last_entry = find_mf_for_imsi_time(sess['IMSI'], s, e)
        if mf is not None:
            row = sess.copy()
            row['_mf_basename'] = mf['mf_basename']
            row['_mf_sqc'] = mf['sqc_path']
            row['_mf_sqz'] = mf['sqz_name']
            matched_rows.append(row)
        else:
            m = sess.copy()
            if last_entry is not None:
                m['Last_SQC_MF'] = last_entry.get('mf_basename')
                m['Last_SQC_Data_End'] = last_entry.get('data_end')
                try:
                    m['Gap_Seconds'] = (s - last_entry['data_end']).total_seconds() \
                        if last_entry.get('data_end') else None
                except Exception:
                    m['Gap_Seconds'] = None
            else:
                m['Last_SQC_MF'] = None
                m['Last_SQC_Data_End'] = None
                m['Gap_Seconds'] = None
            missing_rows.append(m)

    matched = pd.DataFrame(matched_rows) if matched_rows else pd.DataFrame()
    missing = pd.DataFrame(missing_rows) if missing_rows else pd.DataFrame()

    log.info(f"Data correlation (IMSI+time): {len(matched)} / {len(failed_sessions)} "
             f"sessions matched, {len(missing)} missing (SQC gap)")
    if not matched.empty:
        log.info(f"  By status: {matched['Call_Status'].value_counts().to_dict()}")

    return matched, missing




# ---------------------------------------------------------------------------
# Time-window filtered message extraction
# ---------------------------------------------------------------------------

def datetime_to_ole(dt: datetime.datetime) -> float:
    """Convert Python datetime to OLE Automation Date."""
    delta = dt - OLE_EPOCH
    return delta.total_seconds() / 86400.0


def _evict_mf_cache(mf_cache: dict, keep_keys, max_keep: int = 3):
    """Bound disk usage of extracted .mf files in the temp dir.

    mf_cache maps mf_basename -> extracted temp path (insertion-ordered =
    least-recently-added first). Keeps the most recently added `max_keep`
    entries plus any in `keep_keys` (currently in use); deletes the rest from
    disk. This bounds peak temp footprint when processing very large SQC sets.
    """
    keep_keys = set(keep_keys)
    # Candidates for eviction: everything except keep_keys, oldest first
    evictable = [k for k in list(mf_cache.keys()) if k not in keep_keys]
    # Keep the newest `max_keep` of the evictable ones
    to_evict = evictable[:-max_keep] if len(evictable) > max_keep else []
    for k in to_evict:
        path = mf_cache.pop(k, None)
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


def compute_mf_tz_offset_hours(mf_path: str) -> int:
    """Determine the timezone offset (hours) between CDR/local time and mf UTC.

    The .mf filename encodes LOCAL time (e.g. BST), while internal
    TimeStampCreated values are in UTC. CDR Call times are also LOCAL.
    We compute offset = round(filename_time - internal_min) to the nearest hour.
    Subtracting this offset from CDR times aligns them with mf internal (UTC) data.

    Returns 0 if it cannot be determined.
    """
    import re
    fn = os.path.basename(mf_path)
    m = re.match(r'(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})', fn)
    if not m:
        return 0
    try:
        file_dt = datetime.datetime(*map(int, m.groups()))
    except ValueError:
        return 0
    try:
        conn = sqlite3.connect(mf_path)
        try:
            row = conn.execute("SELECT MIN(TimeStampCreated) FROM Message").fetchone()
        finally:
            conn.close()
        if not row or row[0] is None:
            return 0
        internal_min = ole_to_datetime(row[0])
    except Exception:
        return 0
    diff_hours = (file_dt - internal_min).total_seconds() / 3600.0
    return int(round(diff_hours))


def extract_messages_in_window(mf_path: str, msg_types: list,
                                start_time: datetime.datetime,
                                end_time: datetime.datetime) -> pd.DataFrame:
    """
    Extract messages from .mf SQLite filtered by time window.
    Much more efficient than extracting all and filtering later.
    """
    placeholders = ','.join(['?'] * len(msg_types))
    ole_start = datetime_to_ole(start_time)
    ole_end = datetime_to_ole(end_time)

    sql = f"""
        SELECT MessageType, MessageData, TimeStampCreated, MeasurementID
        FROM Message
        WHERE MessageType IN ({placeholders})
          AND TimeStampCreated >= ?
          AND TimeStampCreated <= ?
        ORDER BY TimeStampCreated
    """
    params = msg_types + [ole_start, ole_end]

    conn = sqlite3.connect(mf_path)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    df = pd.DataFrame(rows, columns=['MessageType', 'MessageData', 'OleTimestamp', 'MeasurementID'])
    df['Timestamp'] = df['OleTimestamp'].apply(ole_to_datetime)
    return df


def parse_mf_for_call(mf_path: str, start_time: datetime.datetime,
                       end_time: datetime.datetime) -> dict:
    """
    Parse messages from .mf file for a specific call time window.
    Uses the same parsing logic as parse_mf_messages but with time filtering.
    """
    import json
    from radiologs_rca_parser import (
        MSGTYPE_LTE_RRC, MSGTYPE_LTE_NAS, MSGTYPE_NR_RRC, MSGTYPE_NR_NAS,
        MSGTYPE_SIP,
        MSGTYPE_CALL_STATE, MSGTYPE_CALL_RESULT, MSGTYPE_CALL_TYPE,
        MSGTYPE_CALL_NAME, MSGTYPE_CALL_TECH,
        MSGTYPE_LTE_RADIO_PCELL, MSGTYPE_LTE_RADIO_SCELL,
        MSGTYPE_LTE_PUSCH_PCELL, MSGTYPE_LTE_PUSCH_SCELL, MSGTYPE_LTE_PUSCH_AGG,
        MSGTYPE_LTE_NEIGHBORS, MSGTYPE_NR_RADIO, MSGTYPE_NR_PUSCH,
        MSGTYPE_NR_NEIGHBORLIST, MSGTYPE_NR_RRC_STATE, MSGTYPE_NR_BEAM,
        MSGTYPE_RAN_CONFIG_JSON, MSGTYPE_RADIO_TECHNOLOGY,
        MSGTYPE_LTE_PDSCH, MSGTYPE_NR_PDSCH_V1, MSGTYPE_NR_PDSCH_V6,
        MSGTYPE_GPS, MSGTYPE_FACT_EVENT, MSGTYPE_ADV_TRIGGER,
        MSGTYPE_LTE_CELLINFO,
        MSGTYPE_LTE_RRC_STATE,
        MSGTYPE_GSM_RADIO, MSGTYPE_CELL_INFO_COMPACT, MSGTYPE_WCDMA_RADIO,
        parse_l3_lte_rrc, parse_l3_lte_nas, parse_l3_nr_rrc, parse_l3_nr_nas,
        parse_l3_sip,
        parse_call_state, parse_call_result, parse_call_type, parse_call_name, parse_call_tech,
        parse_lte_radio_pcell, parse_lte_radio_scell,
        parse_lte_pusch_pcell, parse_lte_pusch_scell, parse_lte_pusch_agg,
        parse_lte_neighbors, parse_lte_neighbor_as_nrltenl,
        parse_nr_radio, parse_nr_pusch, parse_nr_neighborlist,
        parse_nr_rrc_state, parse_nr_beam, parse_ran_config,
        parse_radio_technology, parse_gps,
        parse_fact_event, parse_adv_trigger_event,
        parse_lte_cellinfo,
        parse_lte_rrc_state,
        parse_gsm_radio, parse_gsm_cellinfo, parse_wcdma_radio, parse_wcdma_cellinfo,
        parse_lte_pdsch, parse_nr_pdsch,
    )

    raw_df = extract_messages_in_window(mf_path, MVP_MSGTYPES, start_time, end_time)

    # Also extract context messages (RANConfiguration, RadioTechnology, GPS) from FULL file
    # These are needed for enrichment but may not fall within the call time window
    context_types = [MSGTYPE_RAN_CONFIG_JSON, MSGTYPE_RADIO_TECHNOLOGY, MSGTYPE_GPS]
    conn = sqlite3.connect(mf_path)
    try:
        placeholders = ','.join(['?'] * len(context_types))
        ctx_sql = f"""
            SELECT MessageType, MessageData, TimeStampCreated, MeasurementID
            FROM Message WHERE MessageType IN ({placeholders})
            ORDER BY TimeStampCreated
        """
        ctx_rows = conn.execute(ctx_sql, context_types).fetchall()
    finally:
        conn.close()
    ctx_df = pd.DataFrame(ctx_rows, columns=['MessageType', 'MessageData', 'OleTimestamp', 'MeasurementID'])
    ctx_df['Timestamp'] = ctx_df['OleTimestamp'].apply(ole_to_datetime)
    # Combine: windowed data + full context.
    # Dedup must include MessageData so that distinct per-carrier rows (PCell +
    # SCells share the same MessageType/Timestamp/MeasurementID but differ in
    # MessageData) are NOT collapsed. Only truly identical rows (the overlap
    # between windowed data and full-file context) are removed.
    raw_df = pd.concat([raw_df, ctx_df], ignore_index=True).drop_duplicates(
        subset=['MessageType', 'OleTimestamp', 'MeasurementID', 'MessageData']
    ).sort_values('OleTimestamp')

    results = {
        'FactCallSession': [],
        'FactEvent': [],
        'FactAdvancedTriggerEvent': [],
        'FactLTECellInfo': [],
        'FactL3Messages': [],
        'FactLTERadio': [],
        'FactLTEPUSCHStatisticsCarrier': [],
        'FactLTEPDSCHStatisticsCarrier': [],
        'FactLTENeighbors': [],
        'FactNR5GRadio': [],
        'FactNR5GPUSCHStatisticsCarrier': [],
        'FactNR5GPDSCHStatisticsCarrier': [],
        'FactNR5GLTENeighborList': [],
        'FactNR5GRRCState': [],
        'FactLTERRCState': [],
        'FactNR5GBeamReportMeasurement': [],
        'FactGSMRadio': [],
        'FactWCDMARadio': [],
        '_RANConfiguration': [],
        '_RadioTechnology': [],
        '_GPS': [],
    }

    for _, msg in raw_df.iterrows():
        mt = msg['MessageType']
        ts = msg['Timestamp']
        data = msg['MessageData']

        if isinstance(data, bytes):
            try:
                data = data.decode('utf-8')
            except UnicodeDecodeError:
                continue
        if data is None:
            continue

        fields = data.split(',') if mt not in (MSGTYPE_NR_BEAM, MSGTYPE_RAN_CONFIG_JSON, MSGTYPE_ADV_TRIGGER) else []

        def _add(table, row):
            row['MsgType'] = mt
            results[table].append(row)
        def _extend(table, rows):
            for r in rows:
                r['MsgType'] = mt
            results[table].extend(rows)

        try:
            if mt == MSGTYPE_LTE_RRC:
                _add('FactL3Messages', parse_l3_lte_rrc(fields, ts))
            elif mt == MSGTYPE_LTE_NAS:
                _add('FactL3Messages', parse_l3_lte_nas(fields, ts))
            elif mt == MSGTYPE_NR_RRC:
                _add('FactL3Messages', parse_l3_nr_rrc(fields, ts))
            elif mt == MSGTYPE_NR_NAS:
                _add('FactL3Messages', parse_l3_nr_nas(fields, ts))
            elif mt == MSGTYPE_SIP:
                _add('FactL3Messages', parse_l3_sip(fields, ts))
            elif mt == MSGTYPE_CALL_STATE:
                _add('FactCallSession', parse_call_state(data, ts))
            elif mt == MSGTYPE_CALL_RESULT:
                _add('FactCallSession', parse_call_result(data, ts))
            elif mt == MSGTYPE_CALL_TYPE:
                _add('FactCallSession', parse_call_type(fields, ts))
            elif mt == MSGTYPE_CALL_NAME:
                _add('FactCallSession', parse_call_name(data, ts))
            elif mt == MSGTYPE_CALL_TECH:
                _add('FactCallSession', parse_call_tech(fields, ts))
            elif mt == MSGTYPE_LTE_RADIO_PCELL:
                _add('FactLTERadio', parse_lte_radio_pcell(fields, ts))
            elif mt == MSGTYPE_LTE_RADIO_SCELL:
                _add('FactLTERadio', parse_lte_radio_scell(fields, ts))
            elif mt == MSGTYPE_LTE_PUSCH_PCELL:
                _add('FactLTEPUSCHStatisticsCarrier', parse_lte_pusch_pcell(fields, ts))
            elif mt == MSGTYPE_LTE_PUSCH_SCELL:
                _add('FactLTEPUSCHStatisticsCarrier', parse_lte_pusch_scell(fields, ts))
            elif mt == MSGTYPE_LTE_PUSCH_AGG:
                _add('FactLTEPUSCHStatisticsCarrier', parse_lte_pusch_agg(fields, ts))
            elif mt == MSGTYPE_LTE_NEIGHBORS:
                _add('FactLTENeighbors', parse_lte_neighbors(fields, ts))
                row_nl = parse_lte_neighbor_as_nrltenl(fields, ts)
                row_nl['MsgType'] = mt
                results['FactNR5GLTENeighborList'].append(row_nl)
            elif mt == MSGTYPE_NR_RADIO:
                _add('FactNR5GRadio', parse_nr_radio(fields, ts))
            elif mt == MSGTYPE_NR_PUSCH:
                _add('FactNR5GPUSCHStatisticsCarrier', parse_nr_pusch(fields, ts))
            elif mt == MSGTYPE_NR_NEIGHBORLIST:
                _add('FactNR5GLTENeighborList', parse_nr_neighborlist(fields, ts))
            elif mt == MSGTYPE_NR_RRC_STATE:
                _add('FactNR5GRRCState', parse_nr_rrc_state(fields, ts))
            elif mt == MSGTYPE_LTE_RRC_STATE:
                _add('FactLTERRCState', parse_lte_rrc_state(fields, ts))
            elif mt == MSGTYPE_NR_BEAM:
                _extend('FactNR5GBeamReportMeasurement', parse_nr_beam(data, ts))
            elif mt == MSGTYPE_FACT_EVENT:
                _extend('FactEvent', parse_fact_event(data, ts))
            elif mt == MSGTYPE_ADV_TRIGGER:
                _extend('FactAdvancedTriggerEvent', parse_adv_trigger_event(data, ts))
            elif mt == MSGTYPE_LTE_CELLINFO:
                _add('FactLTECellInfo', parse_lte_cellinfo(fields, ts))
            elif mt == MSGTYPE_RAN_CONFIG_JSON:
                results['_RANConfiguration'].append(parse_ran_config(data, ts))
            elif mt == MSGTYPE_RADIO_TECHNOLOGY:
                results['_RadioTechnology'].append(parse_radio_technology(fields, ts))
            elif mt == MSGTYPE_GPS:
                results['_GPS'].append(parse_gps(fields, ts))
            elif mt == MSGTYPE_LTE_PDSCH:
                _add('FactLTEPDSCHStatisticsCarrier', parse_lte_pdsch(fields, ts))
            elif mt in (MSGTYPE_NR_PDSCH_V1, MSGTYPE_NR_PDSCH_V6):
                _add('FactNR5GPDSCHStatisticsCarrier', parse_nr_pdsch(fields, ts))
            elif mt == MSGTYPE_GSM_RADIO:
                _add('FactGSMRadio', parse_gsm_radio(fields, ts))
            elif mt == MSGTYPE_WCDMA_RADIO:
                _add('FactWCDMARadio', parse_wcdma_radio(fields, ts))
            elif mt == MSGTYPE_CELL_INFO_COMPACT:
                # Compact serving cell-info: RAT code in fields[3] (2=GSM, 6=WCDMA/UMTS)
                rat_code = fields[3] if len(fields) > 3 else ''
                if str(rat_code).strip() == '2':
                    _add('FactGSMRadio', parse_gsm_cellinfo(fields, ts))
                elif str(rat_code).strip() in ('3', '5'):  # WCDMA/UMTS codes (verify per market)
                    _add('FactWCDMARadio', parse_wcdma_cellinfo(fields, ts))
        except Exception as e:
            continue

    # Convert to DataFrames
    dfs = {}
    for table_name, rows in results.items():
        dfs[table_name] = pd.DataFrame(rows) if rows else pd.DataFrame()

    # Enrich with RANConfiguration and RadioTechnology
    dfs = enrich_with_context(dfs)

    return dfs


# ---------------------------------------------------------------------------
# Build Consolidated Dataset for a single call leg
# ---------------------------------------------------------------------------

def build_call_consolidated(
    parsed_tables: dict,
    join_id: str,
    leg: str,
    mf_basename: str,
    cdr_info: dict = None,
) -> pd.DataFrame:
    """Build Consolidated Dataset for one call leg (A or B).
    cdr_info: dict with Campaign, Operator, Session_Type, Call_Status,
              IMSI, Call_Start_Time, Call_End_Time"""

    # Build all column names in order
    all_columns = list(CONSOLIDATED_COLUMNS['common_pre'])
    for table_name in [
        'FactCallSession',
        'FactEvent', 'FactAdvancedTriggerEvent',
        'FactL3Messages', 'FactLTERRCState', 'FactLTECellInfo',
        'FactLTERadio', 'FactLTENeighbors',
        'FactLTEPUSCHStatisticsCarrier', 'FactLTEPDSCHStatisticsCarrier',
        'FactNR5GRRCState',
        'FactNR5GRadio', 'FactNR5GLTENeighborList',
        'FactNR5GPUSCHStatisticsCarrier', 'FactNR5GPDSCHStatisticsCarrier',
        'FactNR5GBeamReportMeasurement',
        'FactGSMRadio', 'FactWCDMARadio',
    ]:
        all_columns.extend(CONSOLIDATED_COLUMNS[table_name])
    all_columns.extend(CONSOLIDATED_COLUMNS['tail'])

    fulldate_col_map = {
        'FactCallSession': 'CallSession_FullDate',
        'FactEvent': 'Event_FullDate',
        'FactAdvancedTriggerEvent': 'ATE_FullDate',
        'FactLTECellInfo': 'CellInfo_FullDate',
        'FactLTERRCState': 'LTERRC_FullDate',
        'FactL3Messages': 'L3_FullDate',
        'FactLTERadio': 'Radio_FullDate',
        'FactLTENeighbors': 'Neigh_FullDate',
        'FactLTEPUSCHStatisticsCarrier': 'PUSCH_FullDate',
        'FactLTEPDSCHStatisticsCarrier': 'PDSCH_FullDate',
        'FactNR5GRadio': 'NRRadio_FullDate',
        'FactNR5GBeamReportMeasurement': 'NRBeam_FullDate',
        'FactNR5GPUSCHStatisticsCarrier': 'NRPUSCH_FullDate',
        'FactNR5GPDSCHStatisticsCarrier': 'NRPDSCH_FullDate',
        'FactNR5GRRCState': 'NRRRC_FullDate',
        'FactNR5GLTENeighborList': 'NRLTENL_FullDate',
        'FactGSMRadio': 'GSMRadio_FullDate',
        'FactWCDMARadio': 'WCDMARadio_FullDate',
    }

    if cdr_info is None:
        cdr_info = {}

    all_rows = []
    for table_name, df in parsed_tables.items():
        if table_name.startswith('_') or df is None or df.empty:
            continue
        if table_name not in CONSOLIDATED_COLUMNS:
            continue

        fulldate_col = fulldate_col_map.get(table_name)

        for _, row in df.iterrows():
            record = {col: None for col in all_columns}
            # CDR metadata
            record['Campaign'] = cdr_info.get('Campaign')
            record['Operator'] = cdr_info.get('Operator')
            record['Session_Type'] = cdr_info.get('Session_Type')
            record['Session_Name'] = cdr_info.get('Session_Name')
            record['Call_Status'] = cdr_info.get('Call_Status')
            record['JoinID'] = join_id
            record['IMSI'] = cdr_info.get('IMSI')
            record['Call_Start_Time'] = cdr_info.get('Call_Start_Time')
            record['Call_End_Time'] = cdr_info.get('Call_End_Time')
            record['Session_Duration'] = cdr_info.get('Session_Duration')
            record['CDR_Start_Latitude'] = cdr_info.get('Start_Latitude')
            record['CDR_Start_Longitude'] = cdr_info.get('Start_Longitude')
            record['CDR_End_Latitude'] = cdr_info.get('End_Latitude')
            record['CDR_End_Longitude'] = cdr_info.get('End_Longitude')
            record['Aggregation_Window_Extension'] = cdr_info.get('Aggregation_Window_Extension', '')
            record['UE'] = leg
            record['Source_File_Name'] = mf_basename
            record['SourceTable'] = table_name
            record['MsgType'] = row.get('MsgType')
            record['DmnIdFile'] = None
            record['Is_Placeholder'] = False

            event_ts = row.get(fulldate_col) if fulldate_col else None
            record['EventFullDate'] = event_ts
            record['FullDate'] = event_ts

            # GPS from enrichment
            record['Latitude'] = row.get('Latitude')
            record['Longitude'] = row.get('Longitude')

            # ECI/NCI from enrichment
            record['LTE_ECI'] = row.get('LTE_ECI')
            record['LTE_eNodeB_ID'] = row.get('LTE_eNodeB_ID')
            record['LTE_Sector_ID'] = row.get('LTE_Sector_ID')
            record['NR_NCI'] = row.get('NR_NCI')

            for col in CONSOLIDATED_COLUMNS[table_name]:
                if col in row.index:
                    record[col] = row[col]

            # Copy hex payload for L3 detail export (not in CONSOLIDATED_COLUMNS)
            if table_name == 'FactL3Messages' and 'L3_HexPayload' in row.index:
                record['L3_HexPayload'] = row['L3_HexPayload']

            all_rows.append(record)

    if not all_rows:
        # No Fact measurements found in the window for this leg. Emit ONE
        # placeholder row so the (JoinID, UE) still appears in the Consolidated
        # Dataset and downstream RCA_Summary (it will be classified UNKNOWN).
        record = {col: None for col in all_columns}
        record['Campaign'] = cdr_info.get('Campaign')
        record['Operator'] = cdr_info.get('Operator')
        record['Session_Type'] = cdr_info.get('Session_Type')
        record['Session_Name'] = cdr_info.get('Session_Name')
        record['Call_Status'] = cdr_info.get('Call_Status')
        record['JoinID'] = join_id
        record['IMSI'] = cdr_info.get('IMSI')
        record['Call_Start_Time'] = cdr_info.get('Call_Start_Time')
        record['Call_End_Time'] = cdr_info.get('Call_End_Time')
        record['Session_Duration'] = cdr_info.get('Session_Duration')
        record['CDR_Start_Latitude'] = cdr_info.get('Start_Latitude')
        record['CDR_Start_Longitude'] = cdr_info.get('Start_Longitude')
        record['CDR_End_Latitude'] = cdr_info.get('End_Latitude')
        record['CDR_End_Longitude'] = cdr_info.get('End_Longitude')
        record['Aggregation_Window_Extension'] = cdr_info.get('Aggregation_Window_Extension', '')
        record['UE'] = leg
        record['Source_File_Name'] = mf_basename
        record['SourceTable'] = 'NoMeasurements'
        record['MsgType'] = None
        record['Is_Placeholder'] = True
        record['EventFullDate'] = None
        record['FullDate'] = None
        _ph = pd.DataFrame([record])
        _extra = [c for c in _ph.columns if c not in all_columns]
        return _ph[all_columns + _extra]

    result = pd.DataFrame(all_rows)
    # Reorder: put all_columns first, then any extra columns from enrichment
    extra_cols = [c for c in result.columns if c not in all_columns]
    result = result[all_columns + extra_cols]
    result.sort_values('EventFullDate', inplace=True, ignore_index=True)
    return result


# ---------------------------------------------------------------------------
# Main CDR-driven pipeline
# ---------------------------------------------------------------------------

def run_cdr_pipeline(
    cdr_path: str,
    logfiles_dir: str,
    output_dir: str,
) -> dict:
    """
    Main pipeline: CDR -> correlate -> parse -> export.

    Returns summary dict with stats.
    """
    os.makedirs(output_dir, exist_ok=True)
    temp_dir = os.path.join(output_dir, '_temp')
    os.makedirs(temp_dir, exist_ok=True)

    # Step 1: Read CDR, filter failed/dropped
    failed_calls = read_failed_calls(cdr_path)

    # Step 2: Build .mf file index (IMSI + timestamp based)
    mf_name_index, imsi_index = build_mf_index(logfiles_dir)

    # Step 3: Correlate by IMSI + time overlap
    matched_calls = correlate_calls_with_logs(failed_calls, imsi_index, mf_name_index)
    if matched_calls.empty:
        log.warning("No matching calls found!")
        return {'matched': 0, 'processed': 0}

    # Step 4: Process each matched call
    mf_cache = {}  # mf_basename -> extracted temp path

    all_consolidated_a = []
    all_consolidated_b = []
    processed_count = 0

    for idx, (_, call) in enumerate(matched_calls.iterrows()):
        try:
            join_id = call['JOIN_ID']
            start_time = call['Call_Start_Time'].to_pydatetime()
            end_time = call['Call_End_Time'].to_pydatetime()

            log.info(f"\n[{idx+1}/{len(matched_calls)}] JOIN_ID={join_id}")
            log.info(f"  Status={call['Call_Status']}, Type={call['Session_Type']}")
            log.info(f"  Time: {start_time} -> {end_time}")

            # Process Leg A (using IMSI-matched .mf file)
            fn_a = call['_mf_a_basename']
            if fn_a not in mf_cache:
                mf_file_a = extract_mf_from_sqc(call['_mf_a_sqc'], call['_mf_a_sqz'], temp_dir)
                mf_cache[fn_a] = mf_file_a.path
                log.info(f"  Extracted Leg A: {fn_a}")
            else:
                log.info(f"  Leg A cached: {fn_a}")

            parsed_a = parse_mf_for_call(mf_cache[fn_a], start_time, end_time)
            total_a = sum(len(df) for df in parsed_a.values() if not df.empty)
            log.info(f"  Leg A: {total_a:,} measurement rows in time window")

            cdr_info_a = {
                'Campaign': call.get('Campaign'),
                'Operator': call.get('Operator'),
                'Session_Type': call.get('Session_Type'),
                'Call_Status': call.get('Call_Status'),
                'IMSI': call.get('IMSI_A'),
                'Call_Start_Time': str(call['Call_Start_Time']),
                'Call_End_Time': str(call['Call_End_Time']),
            }
            cons_a = build_call_consolidated(parsed_a, join_id, 'A', fn_a, cdr_info=cdr_info_a)
            all_consolidated_a.append(cons_a)

            # Process Leg B (using IMSI-matched .mf file)
            fn_b = call['_mf_b_basename']
            if fn_b not in mf_cache:
                mf_file_b = extract_mf_from_sqc(call['_mf_b_sqc'], call['_mf_b_sqz'], temp_dir)
                mf_cache[fn_b] = mf_file_b.path
                log.info(f"  Extracted Leg B: {fn_b}")
            else:
                log.info(f"  Leg B cached: {fn_b}")

            parsed_b = parse_mf_for_call(mf_cache[fn_b], start_time, end_time)
            total_b = sum(len(df) for df in parsed_b.values() if not df.empty)
            log.info(f"  Leg B: {total_b:,} measurement rows in time window")

            cdr_info_b = {
                'Campaign': call.get('Campaign'),
                'Operator': call.get('Operator'),
                'Session_Type': call.get('Session_Type'),
                'Call_Status': call.get('Call_Status'),
                'IMSI': call.get('IMSI_B'),
                'Call_Start_Time': str(call['Call_Start_Time']),
                'Call_End_Time': str(call['Call_End_Time']),
            }
            cons_b = build_call_consolidated(parsed_b, join_id, 'B', fn_b, cdr_info=cdr_info_b)
            all_consolidated_b.append(cons_b)

            processed_count += 1
        except Exception as _e:
            _jid = call.get('JOIN_ID')
            log.error(f"    SKIPPING item {_jid!r} due to error: {_e}")
            import traceback as _tb; log.debug(_tb.format_exc())
            try:
                _run_skip_counter[0] += 1
            except Exception:
                pass
            continue

    # Step 6: Combine all calls into final DataFrames
    log.info(f"\nCombining results...")

    if all_consolidated_a:
        final_a = pd.concat(all_consolidated_a, ignore_index=True)
    else:
        final_a = pd.DataFrame()

    if all_consolidated_b:
        final_b = pd.concat(all_consolidated_b, ignore_index=True)
    else:
        final_b = pd.DataFrame()

    log.info(f"  UE A total: {len(final_a):,} rows")
    log.info(f"  UE B total: {len(final_b):,} rows")

    # Step 7: Export merged A+B
    consolidated_parts = []
    if not final_a.empty:
        consolidated_parts.append(final_a)
    if not final_b.empty:
        consolidated_parts.append(final_b)

    if consolidated_parts:
        final_combined = pd.concat(consolidated_parts, ignore_index=True)
        if 'Leg' in final_combined.columns:
            final_combined.rename(columns={'Leg': 'UE'}, inplace=True)
        final_combined.sort_values(['JoinID', 'UE', 'EventFullDate'], inplace=True, ignore_index=True)
    else:
        final_combined = pd.DataFrame()

    csv_combined = os.path.join(output_dir, 'Consolidated_Dataset.csv')
    if not final_combined.empty:
        final_combined.to_csv(csv_combined, index=False)
        log.info(f"  Exported combined: {csv_combined}")

    # Also export the matched calls summary
    summary_path = os.path.join(output_dir, 'Matched_Calls_Summary.csv')
    matched_calls.to_csv(summary_path, index=False)
    log.info(f"  Exported summary: {summary_path}")

    # Cleanup temp .mf files
    for path in mf_cache.values():
        try:
            os.remove(path)
        except OSError:
            pass
    try:
        os.rmdir(temp_dir)
    except OSError:
        pass

    # Print summary
    log.info(f"\n{'='*60}")
    log.info(f"PIPELINE COMPLETE")
    log.info(f"{'='*60}")
    log.info(f"  Total failed/dropped in CDR: {len(failed_calls)}")
    log.info(f"  Matched with log files:      {len(matched_calls)}")
    log.info(f"  Processed calls:             {processed_count}")
    log.info(f"  Items skipped on error:      {_run_skip_counter[0]}")
    log.info(f"  Leg A rows:                  {len(final_a):,}")
    log.info(f"  Leg B rows:                  {len(final_b):,}")

    # Per-call breakdown
    if not final_a.empty:
        per_call = final_a.groupby('JoinID').size()
        log.info(f"  Rows per call (Leg A): min={per_call.min()}, "
                 f"max={per_call.max()}, avg={per_call.mean():.0f}")

    return {
        'matched': len(matched_calls),
        'processed': processed_count,
        'leg_a_rows': len(final_a),
        'leg_b_rows': len(final_b),
        'csv_combined': csv_combined if not final_combined.empty else None,
        'skipped': _run_skip_counter[0],
    }


# ---------------------------------------------------------------------------
# Multi-CDR pipeline: process ALL CDR files and combine results
# ---------------------------------------------------------------------------

def run_multi_cdr_pipeline(
    cdr_paths: list,
    logfiles_dir: str,
    output_dir: str,
) -> dict:
    """
    Process multiple CDR files and combine their Consolidated Datasets.

    Each CDR is processed independently through the same pipeline, then
    results are merged into single Consolidated_LegA / LegB files.
    """
    os.makedirs(output_dir, exist_ok=True)
    temp_dir = os.path.join(output_dir, '_temp')
    os.makedirs(temp_dir, exist_ok=True)

    # Build .mf index ONCE (shared across all CDRs)
    mf_name_index, imsi_index = build_mf_index(logfiles_dir)

    # Determine the calendar dates covered by this run's logfiles. Only failed
    # calls / data sessions whose Call_Start_Time falls on one of these dates
    # are included in the outputs (task requirement).
    log_dates = get_log_date_range(logfiles_dir)

    # Vendor B filtering option (default FALSE = exclude Vendor B events).
    consider_vendor_b = False
    fallback_win_s = 5
    try:
        from radiologs_rca_aggregation import load_config as _load_cfg
        _cfg_path = _config_path()
        if os.path.exists(_cfg_path):
            _gen = _load_cfg(_cfg_path).get('General', {})
            consider_vendor_b = bool(_gen.get('Consider_Vendor_B_Area', False))
            fallback_win_s = float(_gen.get('Fallback_Parse_Window_s', 5) or 5)
    except Exception as e:
        log.warning(f"Could not read Consider_Vendor_B_Area from config "
                    f"({e}); defaulting to FALSE")
    log.info(f"Consider_Vendor_B_Area = {consider_vendor_b} "
             f"({'process all JOIN_IDs' if consider_vendor_b else 'only Vendor_B_Area=NO'})")
    log.info(f"Fallback_Parse_Window_s = {fallback_win_s} "
             f"(widen parse/aggregation window when no PCell metrics)")

    # Split CDRs into Voice and Data by filename ('Data' => Data CDR)
    data_cdr_paths = [p for p in cdr_paths if 'Data' in os.path.basename(p)]
    voice_cdr_paths = [p for p in cdr_paths if p not in data_cdr_paths]
    log.info(f"Voice CDRs: {len(voice_cdr_paths)}, Data CDRs: {len(data_cdr_paths)}")

    grand_a = []
    grand_b = []
    grand_data = []       # Consolidated rows for UE='Data'
    grand_matched = []
    grand_missing = []    # Missing Data sessions (SQC gap)
    total_processed = 0
    total_failed = 0
    total_matched = 0

    for cdr_path in voice_cdr_paths:
        operator_label = os.path.basename(cdr_path).replace('.csv', '').split('_')[-1]
        log.info(f"\n{'='*60}")
        log.info(f"PROCESSING CDR: {operator_label}")
        log.info(f"  File: {os.path.basename(cdr_path)}")
        log.info(f"{'='*60}")

        # Step 1: Read CDR, filter failed/dropped
        failed_calls = read_failed_calls(cdr_path)
        total_failed += len(failed_calls)

        # Restrict to the run's log-file dates (drop earlier periods entirely)
        failed_calls = filter_by_log_dates(failed_calls, log_dates, f"Voice {operator_label}")
        # Optionally exclude Vendor B events (Consider_Vendor_B_Area=FALSE)
        failed_calls = filter_by_vendor_b_area(failed_calls, consider_vendor_b,
                                               f"Voice {operator_label}")
        if failed_calls.empty:
            log.warning(f"  No failed calls within log period for {operator_label}! Skipping.")
            continue

        # Step 2: Correlate by IMSI + time
        matched_calls = correlate_calls_with_logs(failed_calls, imsi_index, mf_name_index)
        total_matched += len(matched_calls)

        if matched_calls.empty:
            log.warning(f"  No matching calls for {operator_label}! Skipping.")
            continue

        matched_calls = matched_calls.copy()
        matched_calls['CDR_Source'] = operator_label
        grand_matched.append(matched_calls)

        # Step 3: Process each matched call
        mf_cache = {}
        processed_count = 0

        for idx, (_, call) in enumerate(matched_calls.iterrows()):
            try:
                join_id = call['JOIN_ID']
                start_time = call['Call_Start_Time'].to_pydatetime()
                end_time = call['Call_End_Time'].to_pydatetime()

                log.info(f"\n  [{idx+1}/{len(matched_calls)}] JOIN_ID={join_id}")
                log.info(f"    Status={call['Call_Status']}, Type={call['Session_Type']}")
                log.info(f"    Time: {start_time} -> {end_time}")

                # Per-leg CDR GPS coordinates (carried into Consolidated as metadata)
                def _co(key):
                    v = call.get(key)
                    return None if v is None or (isinstance(v, float) and pd.isna(v)) else v
                coords_a = {
                    'Start_Latitude': _co('Call_Start_Latitude_A'),
                    'Start_Longitude': _co('Call_Start_Longitude_A'),
                    'End_Latitude': _co('Call_End_Latitude_A'),
                    'End_Longitude': _co('Call_End_Longitude_A'),
                }
                coords_b = {
                    'Start_Latitude': _co('Call_Start_Latitude_B'),
                    'Start_Longitude': _co('Call_Start_Longitude_B'),
                    'End_Latitude': _co('Call_End_Latitude_B'),
                    'End_Longitude': _co('Call_End_Longitude_B'),
                }

                # Process Leg A (using IMSI-matched .mf)
                fn_a = call['_mf_a_basename']
                if fn_a is None or (isinstance(fn_a, float) and pd.isna(fn_a)):
                    # No matching logfile for this leg -> emit UNKNOWN placeholder.
                    log.warning(f"    Leg A: no matching logfile -> UNKNOWN placeholder")
                    cdr_info_a = {
                        'Campaign': call.get('Campaign'),
                        'Operator': call.get('Operator'),
                        'Session_Type': call.get('Session_Type'),
                        'Call_Status': call.get('Call_Status'),
                        'IMSI': call.get('IMSI_A'),
                        'Call_Start_Time': str(start_time),
                        'Call_End_Time': str(end_time),
                        **coords_a,
                    }
                    cons_a = build_call_consolidated({}, join_id, 'A', None, cdr_info=cdr_info_a)
                    cons_a['CDR_Source'] = operator_label
                    grand_a.append(cons_a)
                else:
                    if fn_a not in mf_cache:
                        mf_file_a = extract_mf_from_sqc(call['_mf_a_sqc'], call['_mf_a_sqz'], temp_dir)
                        mf_cache[fn_a] = mf_file_a.path
                        log.info(f"    Extracted Leg A: {fn_a}")
                    else:
                        log.info(f"    Leg A cached: {fn_a}")

                    # Align CDR (local) times to mf (UTC) via per-mf detected offset
                    off_a = compute_mf_tz_offset_hours(mf_cache[fn_a])
                    start_a = start_time - datetime.timedelta(hours=off_a)
                    end_a = end_time - datetime.timedelta(hours=off_a)
                    if off_a:
                        log.info(f"    Leg A tz offset: -{off_a}h -> window {start_a} .. {end_a}")

                    parsed_a = parse_mf_for_call(mf_cache[fn_a], start_a, end_a)
                    total_a = sum(len(df) for df in parsed_a.values() if not df.empty)
                    fact_a = sum(len(df) for k, df in parsed_a.items()
                                 if not k.startswith('_') and not df.empty)
                    log.info(f"    Leg A: {total_a:,} measurement rows in time window")
                    # Fallback: if no PCell metrics in the standard window (e.g. a
                    # zero-duration failure), widen the parse window and re-parse.
                    ext_a = ''
                    if not _has_pcell_metrics(parsed_a):
                        w = datetime.timedelta(seconds=fallback_win_s)
                        ws = min(start_a, end_a) - w
                        we = end_a + w
                        parsed_try = parse_mf_for_call(mf_cache[fn_a], ws, we)
                        if _has_pcell_metrics(parsed_try):
                            parsed_a = parsed_try
                            ext_a = 'YES'
                            log.info(f"    Leg A: no PCell metrics in standard window; "
                                     f"widened to [{ws} .. {we}] -> PCell metrics found "
                                     f"(Aggregation_Window_Extension=YES)")
                    if fact_a == 0 and ext_a != 'YES':
                        log.warning(f"    Leg A ({fn_a}): NO Fact measurements in call window "
                                    f"(logfile gap for this UE) -> UE A will be absent")

                    cdr_info_a = {
                        'Campaign': call.get('Campaign'),
                        'Operator': call.get('Operator'),
                        'Session_Type': call.get('Session_Type'),
                        'Call_Status': call.get('Call_Status'),
                        'IMSI': call.get('IMSI_A'),
                        'Call_Start_Time': str(start_a),
                        'Call_End_Time': str(end_a),
                        **coords_a,
                        'Aggregation_Window_Extension': ext_a,
                    }
                    cons_a = build_call_consolidated(parsed_a, join_id, 'A', fn_a, cdr_info=cdr_info_a)
                    if not cons_a.empty:
                        cons_a['CDR_Source'] = operator_label
                    grand_a.append(cons_a)

                # Process Leg B (using IMSI-matched .mf)
                fn_b = call['_mf_b_basename']
                if fn_b is None or (isinstance(fn_b, float) and pd.isna(fn_b)):
                    log.warning(f"    Leg B: no matching logfile -> UNKNOWN placeholder")
                    cdr_info_b = {
                        'Campaign': call.get('Campaign'),
                        'Operator': call.get('Operator'),
                        'Session_Type': call.get('Session_Type'),
                        'Call_Status': call.get('Call_Status'),
                        'IMSI': call.get('IMSI_B'),
                        'Call_Start_Time': str(start_time),
                        'Call_End_Time': str(end_time),
                        **coords_b,
                    }
                    cons_b = build_call_consolidated({}, join_id, 'B', None, cdr_info=cdr_info_b)
                    cons_b['CDR_Source'] = operator_label
                    grand_b.append(cons_b)
                else:
                    if fn_b not in mf_cache:
                        mf_file_b = extract_mf_from_sqc(call['_mf_b_sqc'], call['_mf_b_sqz'], temp_dir)
                        mf_cache[fn_b] = mf_file_b.path
                        log.info(f"    Extracted Leg B: {fn_b}")
                    else:
                        log.info(f"    Leg B cached: {fn_b}")

                    off_b = compute_mf_tz_offset_hours(mf_cache[fn_b])
                    start_b = start_time - datetime.timedelta(hours=off_b)
                    end_b = end_time - datetime.timedelta(hours=off_b)
                    if off_b:
                        log.info(f"    Leg B tz offset: -{off_b}h -> window {start_b} .. {end_b}")

                    parsed_b = parse_mf_for_call(mf_cache[fn_b], start_b, end_b)
                    total_b = sum(len(df) for df in parsed_b.values() if not df.empty)
                    fact_b = sum(len(df) for k, df in parsed_b.items()
                                 if not k.startswith('_') and not df.empty)
                    log.info(f"    Leg B: {total_b:,} measurement rows in time window")
                    ext_b = ''
                    if not _has_pcell_metrics(parsed_b):
                        w = datetime.timedelta(seconds=fallback_win_s)
                        ws = min(start_b, end_b) - w
                        we = end_b + w
                        parsed_try = parse_mf_for_call(mf_cache[fn_b], ws, we)
                        if _has_pcell_metrics(parsed_try):
                            parsed_b = parsed_try
                            ext_b = 'YES'
                            log.info(f"    Leg B: no PCell metrics in standard window; "
                                     f"widened to [{ws} .. {we}] -> PCell metrics found "
                                     f"(Aggregation_Window_Extension=YES)")
                    if fact_b == 0 and ext_b != 'YES':
                        log.warning(f"    Leg B ({fn_b}): NO Fact measurements in call window "
                                    f"(logfile gap for this UE) -> UE B will be absent")

                    cdr_info_b = {
                        'Campaign': call.get('Campaign'),
                        'Operator': call.get('Operator'),
                        'Session_Type': call.get('Session_Type'),
                        'Call_Status': call.get('Call_Status'),
                        'IMSI': call.get('IMSI_B'),
                        'Call_Start_Time': str(start_b),
                        'Call_End_Time': str(end_b),
                        **coords_b,
                        'Aggregation_Window_Extension': ext_b,
                    }
                    cons_b = build_call_consolidated(parsed_b, join_id, 'B', fn_b, cdr_info=cdr_info_b)
                    if not cons_b.empty:
                        cons_b['CDR_Source'] = operator_label
                    grand_b.append(cons_b)

                processed_count += 1
                # Bound temp disk usage: keep only a few recent extracted .mf
                keep = {k for k in (fn_a, fn_b) if isinstance(k, str)}
                _evict_mf_cache(mf_cache, keep_keys=keep, max_keep=3)
            except Exception as _e:
                _jid = call.get('JOIN_ID')
                log.error(f"    SKIPPING item {_jid!r} due to error: {_e}")
                import traceback as _tb; log.debug(_tb.format_exc())
                try:
                    _run_skip_counter[0] += 1
                except Exception:
                    pass
                continue

        total_processed += processed_count

        # Cleanup temp .mf files for this CDR
        for path in mf_cache.values():
            try:
                os.remove(path)
            except OSError:
                pass

        log.info(f"\n  {operator_label}: processed {processed_count} calls")

    # =======================================================================
    # Process Data CDRs (single UE = 'Data')
    # =======================================================================
    for cdr_path in data_cdr_paths:
        operator_label = os.path.basename(cdr_path).replace('.csv', '').split('_')[-1]
        log.info(f"\n{'='*60}")
        log.info(f"PROCESSING DATA CDR: {operator_label}")
        log.info(f"  File: {os.path.basename(cdr_path)}")
        log.info(f"{'='*60}")

        failed_sessions = read_failed_data_sessions(cdr_path)
        total_failed += len(failed_sessions)

        # Restrict to the run's log-file dates (drop earlier periods entirely)
        failed_sessions = filter_by_log_dates(failed_sessions, log_dates,
                                              f"Data {operator_label}")
        # Optionally exclude Vendor B events (Consider_Vendor_B_Area=FALSE)
        failed_sessions = filter_by_vendor_b_area(failed_sessions, consider_vendor_b,
                                                  f"Data {operator_label}")
        if failed_sessions.empty:
            log.warning(f"  No failed Data sessions within log period for "
                        f"{operator_label}! Skipping.")
            continue

        matched_data, missing_data = correlate_data_with_logs(failed_sessions, imsi_index)
        total_matched += len(matched_data)

        if not missing_data.empty:
            missing_data = missing_data.copy()
            missing_data['CDR_Source'] = operator_label
            grand_missing.append(missing_data)
            # Per task requirement: sessions that fall within the log period but
            # have no measurements in the logfiles must still appear in
            # RCA_Summary as UNKNOWN. Emit an UNKNOWN placeholder for each.
            for _, ms in missing_data.iterrows():
                cdr_info_ms = {
                    'Campaign': ms.get('Campaign'),
                    'Operator': ms.get('Operator'),
                    'Session_Type': ms.get('Session_Type'),
                    'Session_Name': ms.get('Session_Name'),
                    'Call_Status': ms.get('Call_Status'),
                    'IMSI': ms.get('IMSI'),
                    'Call_Start_Time': str(ms.get('Call_Start_Time')),
                    'Call_End_Time': str(ms.get('Call_End_Time')),
                    'Session_Duration': ms.get('Session_Duration'),
                    'Start_Latitude': (ms.get('Test_Start_Latitude')
                                       if pd.notna(ms.get('Test_Start_Latitude')) else None),
                    'Start_Longitude': (ms.get('Test_Start_Longitude')
                                        if pd.notna(ms.get('Test_Start_Longitude')) else None),
                }
                cons_ms = build_call_consolidated({}, ms.get('JOIN_ID'), 'Data', None,
                                                  cdr_info=cdr_info_ms)
                cons_ms['CDR_Source'] = operator_label
                grand_data.append(cons_ms)
            log.info(f"  Added {len(missing_data)} UNKNOWN placeholders for "
                     f"in-period Data sessions without measurements")

        if matched_data.empty:
            log.warning(f"  No matching Data sessions for {operator_label}! Skipping.")
            continue

        mf_cache = {}
        processed_count = 0
        for idx, (_, sess) in enumerate(matched_data.iterrows()):
            try:
                join_id = sess['JOIN_ID']
                start_time = sess['Call_Start_Time'].to_pydatetime()
                end_time = sess['Call_End_Time'].to_pydatetime()

                log.info(f"\n  [{idx+1}/{len(matched_data)}] JOIN_ID={join_id}")
                log.info(f"    Status={sess['Call_Status']}, Type={sess['Session_Type']}, "
                         f"Name={sess['Session_Name']}")
                log.info(f"    Time: {start_time} -> {end_time} (dur={sess['Session_Duration']}s)")

                fn = sess['_mf_basename']
                if fn not in mf_cache:
                    mf_file = extract_mf_from_sqc(sess['_mf_sqc'], sess['_mf_sqz'], temp_dir)
                    mf_cache[fn] = mf_file.path
                    log.info(f"    Extracted: {fn}")
                else:
                    log.info(f"    Cached: {fn}")

                # Align CDR (local) times to mf (UTC)
                off = compute_mf_tz_offset_hours(mf_cache[fn])
                start_u = start_time - datetime.timedelta(hours=off)
                end_u = end_time - datetime.timedelta(hours=off)
                if off:
                    log.info(f"    tz offset: -{off}h -> window {start_u} .. {end_u}")

                parsed = parse_mf_for_call(mf_cache[fn], start_u, end_u)
                total_rows = sum(len(df) for df in parsed.values() if not df.empty)
                log.info(f"    Data: {total_rows:,} measurement rows in time window")
                # Fallback: only if the standard window has no PCell metrics (LTE/NR
                # serving cell RSRP). Short sessions that already have PCell metrics
                # in their (adaptive) window are NOT widened.
                ext = ''
                if not _has_pcell_metrics(parsed):
                    w = datetime.timedelta(seconds=fallback_win_s)
                    ws = min(start_u, end_u) - w
                    we = end_u + w
                    parsed_try = parse_mf_for_call(mf_cache[fn], ws, we)
                    if _has_pcell_metrics(parsed_try):
                        parsed = parsed_try
                        ext = 'YES'
                        log.info(f"    Data: no PCell metrics in standard window; "
                                 f"widened to [{ws} .. {we}] -> PCell metrics found "
                                 f"(Aggregation_Window_Extension=YES)")

                cdr_info = {
                    'Campaign': sess.get('Campaign'),
                    'Operator': sess.get('Operator'),
                    'Session_Type': sess.get('Session_Type'),
                    'Session_Name': sess.get('Session_Name'),
                    'Call_Status': sess.get('Call_Status'),
                    'IMSI': sess.get('IMSI'),
                    'Call_Start_Time': str(start_u),
                    'Call_End_Time': str(end_u),
                    'Session_Duration': sess.get('Session_Duration'),
                    'Start_Latitude': (sess.get('Test_Start_Latitude')
                                       if pd.notna(sess.get('Test_Start_Latitude')) else None),
                    'Start_Longitude': (sess.get('Test_Start_Longitude')
                                        if pd.notna(sess.get('Test_Start_Longitude')) else None),
                    'Aggregation_Window_Extension': ext,
                }
                cons = build_call_consolidated(parsed, join_id, 'Data', fn, cdr_info=cdr_info)
                if not cons.empty:
                    cons['CDR_Source'] = operator_label
                grand_data.append(cons)
                processed_count += 1
                # Bound temp disk usage: keep only a few recent extracted .mf
                _evict_mf_cache(mf_cache, keep_keys={fn}, max_keep=3)
            except Exception as _e:
                _jid = sess.get('JOIN_ID')
                log.error(f"    SKIPPING item {_jid!r} due to error: {_e}")
                import traceback as _tb; log.debug(_tb.format_exc())
                try:
                    _run_skip_counter[0] += 1
                except Exception:
                    pass
                continue

        total_processed += processed_count

        for path in mf_cache.values():
            try:
                os.remove(path)
            except OSError:
                pass

        log.info(f"\n  {operator_label}: processed {processed_count} Data sessions")


    # Cleanup temp dir
    try:
        os.rmdir(temp_dir)
    except OSError:
        pass

    # Combine all results
    log.info(f"\nCombining results from all CDR files...")

    # Filter out empty DataFrames before concatenating to avoid FutureWarning
    non_empty_a = [df for df in grand_a if not df.empty]
    non_empty_b = [df for df in grand_b if not df.empty]
    non_empty_data = [df for df in grand_data if not df.empty]

    if non_empty_a:
        final_a = pd.concat(non_empty_a, ignore_index=True)
    else:
        final_a = pd.DataFrame()

    if non_empty_b:
        final_b = pd.concat(non_empty_b, ignore_index=True)
    else:
        final_b = pd.DataFrame()

    if non_empty_data:
        final_data = pd.concat(non_empty_data, ignore_index=True)
    else:
        final_data = pd.DataFrame()

    log.info(f"  Combined UE A total: {len(final_a):,} rows")
    log.info(f"  Combined UE B total: {len(final_b):,} rows")
    log.info(f"  Combined UE Data total: {len(final_data):,} rows")

    # Merge A, B and Data into single consolidated file, rename Leg -> UE
    consolidated_parts = []
    if not final_a.empty:
        consolidated_parts.append(final_a)
    if not final_b.empty:
        consolidated_parts.append(final_b)
    if not final_data.empty:
        consolidated_parts.append(final_data)

    if consolidated_parts:
        final_combined = pd.concat(consolidated_parts, ignore_index=True)
        # Rename Leg -> UE
        if 'Leg' in final_combined.columns:
            final_combined.rename(columns={'Leg': 'UE'}, inplace=True)
        final_combined.sort_values(['JoinID', 'UE', 'EventFullDate'], inplace=True, ignore_index=True)

        # Add Aggregation Window markers
        log.info("  Adding Aggregation Window markers...")
        from radiologs_rca_aggregation import load_config
        config_path = _config_path()
        if os.path.exists(config_path):
            agg_config = load_config(config_path)
            lte_window_s = agg_config['LTE']['Aggregation_Window_s']
            nr_window_s = agg_config['NR']['Aggregation_Window_s']
        else:
            lte_window_s = 5
            nr_window_s = 5

        final_combined['LTE_Aggregation_Window'] = None
        final_combined['NR_Aggregation_Window'] = None
        final_combined['EventFullDate'] = pd.to_datetime(final_combined['EventFullDate'], errors='coerce')
        final_combined['Call_End_Time'] = pd.to_datetime(final_combined['Call_End_Time'], errors='coerce')

        for (jid, ue), grp in final_combined.groupby(['JoinID', 'UE']):
            call_end = grp['Call_End_Time'].iloc[0]
            if pd.isna(call_end):
                continue
            lte_start = call_end - pd.Timedelta(seconds=lte_window_s)
            nr_start = call_end - pd.Timedelta(seconds=nr_window_s)
            mask = grp.index
            evt = final_combined.loc[mask, 'EventFullDate']
            lte_in = (evt >= lte_start) & (evt <= call_end)
            nr_in = (evt >= nr_start) & (evt <= call_end)
            final_combined.loc[mask[lte_in], 'LTE_Aggregation_Window'] = 'YES'
            final_combined.loc[mask[nr_in], 'NR_Aggregation_Window'] = 'YES'

        # Ensure window columns are right after Longitude
        cols = list(final_combined.columns)
        for col_name in ['NR_Aggregation_Window', 'LTE_Aggregation_Window']:
            if col_name in cols:
                cols.remove(col_name)
        lon_idx = cols.index('Longitude') if 'Longitude' in cols else -1
        if lon_idx >= 0:
            cols.insert(lon_idx + 1, 'LTE_Aggregation_Window')
            cols.insert(lon_idx + 2, 'NR_Aggregation_Window')
        else:
            cols.extend(['LTE_Aggregation_Window', 'NR_Aggregation_Window'])

        # Add svodny RANConfiguration: coalesce all *_RANConfiguration columns
        ran_cols = [c for c in final_combined.columns if c.endswith('_RANConfiguration')]
        if ran_cols:
            final_combined['RANConfiguration'] = final_combined[ran_cols].bfill(axis=1).iloc[:, 0]
        else:
            final_combined['RANConfiguration'] = None

        # Position RANConfiguration after NR_Aggregation_Window
        if 'RANConfiguration' in cols:
            cols.remove('RANConfiguration')
        nr_agg_idx = cols.index('NR_Aggregation_Window') if 'NR_Aggregation_Window' in cols else -1
        if nr_agg_idx >= 0:
            cols.insert(nr_agg_idx + 1, 'RANConfiguration')
        else:
            cols.append('RANConfiguration')

        # Position ECI/NCI after RANConfiguration
        # Create LTE_ECI_Combined: coalesce CellInfo_ECI (primary) + LTE_ECI (fallback)
        if 'CellInfo_ECI' in final_combined.columns or 'LTE_ECI' in final_combined.columns:
            cellinfo_eci = final_combined.get('CellInfo_ECI')
            lte_eci = final_combined.get('LTE_ECI')
            if cellinfo_eci is not None and lte_eci is not None:
                final_combined['LTE_ECI_Combined'] = cellinfo_eci.fillna(lte_eci)
            elif cellinfo_eci is not None:
                final_combined['LTE_ECI_Combined'] = cellinfo_eci
            elif lte_eci is not None:
                final_combined['LTE_ECI_Combined'] = lte_eci
            else:
                final_combined['LTE_ECI_Combined'] = None
        else:
            final_combined['LTE_ECI_Combined'] = None

        eci_cols = ['LTE_ECI_Combined', 'LTE_ECI', 'LTE_eNodeB_ID', 'LTE_Sector_ID', 'NR_NCI']
        for ec in eci_cols:
            if ec in cols:
                cols.remove(ec)
            # Ensure columns exist in DataFrame
            if ec not in final_combined.columns:
                final_combined[ec] = None
        ran_idx = cols.index('RANConfiguration') if 'RANConfiguration' in cols else -1
        for i, ec in enumerate(eci_cols):
            cols.insert(ran_idx + 1 + i, ec)

        # Add File_Name column right after JoinID (= mf logfile basename)
        if 'File_Name' not in final_combined.columns:
            final_combined['File_Name'] = final_combined['Source_File_Name']
        if 'File_Name' in cols:
            cols.remove('File_Name')
        if 'JoinID' in cols:
            cols.insert(cols.index('JoinID') + 1, 'File_Name')
        else:
            cols.append('File_Name')

        final_combined = final_combined[cols]
    else:
        final_combined = pd.DataFrame()

    csv_combined = os.path.join(output_dir, 'Consolidated_Dataset.csv')
    if not final_combined.empty:
        # Remove hex payload from Consolidated Dataset (kept in L3_Messages_Detail.csv)
        export_cols = [c for c in final_combined.columns if c != 'L3_HexPayload']
        final_combined[export_cols].to_csv(csv_combined, index=False)
        log.info(f"  Exported combined: {csv_combined} ({len(final_combined):,} rows)")

    # Generate L3_Messages_Detail.csv — full L3 messages with hex payload and decoded text
    if not final_combined.empty:
        l3_data = final_combined[final_combined['SourceTable'] == 'FactL3Messages'].copy()
        if not l3_data.empty and 'L3_HexPayload' in l3_data.columns:
            # Decode hex payloads to readable text
            log.info("  Decoding L3 messages...")
            try:
                from radiologs_rca_l3_decoder import decode_l3_message
                decoded_texts = []
                for _, row in l3_data.iterrows():
                    layer = row.get('L3_Layer', '')
                    msg_name = row.get('L3_SimpleMsgName', '')
                    hex_p = row.get('L3_HexPayload', '')
                    decoded = decode_l3_message(layer, msg_name, hex_p) if hex_p else None
                    decoded_texts.append(decoded)
                l3_data['L3_DecodedText'] = decoded_texts
            except ImportError:
                log.warning("  radiologs_rca_l3_decoder not available — skipping decode")
                l3_data['L3_DecodedText'] = None

            l3_detail_cols = [
                'Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
                'JoinID', 'UE', 'EventFullDate', 'Session_Duration',
                'L3_Layer', 'L3_Direction', 'L3_SimpleMsgName',
                'L3_SIPResponse', 'L3_SIPCallId',
                'L3_HexPayload', 'L3_DecodedText',
            ]
            l3_detail = l3_data[[c for c in l3_detail_cols if c in l3_data.columns]].copy()

            # Normalize EventFullDate to the SAME string format used in the
            # Consolidated Dataset (YYYY-MM-DD HH:MM:SS.fff), so the column format
            # is consistent across L3_Messages_Detail (CSV + Excel) and Consolidated.
            if 'EventFullDate' in l3_detail.columns:
                _ts = pd.to_datetime(l3_detail['EventFullDate'], errors='coerce')
                l3_detail['EventFullDate'] = _ts.dt.strftime('%Y-%m-%d %H:%M:%S.%f').str[:-3]

            # Strip control characters that Excel/openpyxl cannot store (e.g. raw
            # binary bytes inside decoded SIP-SMS payloads). Keep tab/newline/CR.
            import re as _re_ctrl
            _ILLEGAL = _re_ctrl.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')

            def _clean_xlsx(x):
                return _ILLEGAL.sub('', x) if isinstance(x, str) else x

            # CSV: replace newlines with ' | ' for safe CSV
            l3_csv_safe = l3_detail.copy()
            if 'L3_DecodedText' in l3_csv_safe.columns:
                l3_csv_safe['L3_DecodedText'] = l3_csv_safe['L3_DecodedText'].apply(
                    lambda x: x.replace('\r\n', ' | ').replace('\n', ' | ').replace('\r', ' | ')
                    if isinstance(x, str) else x)
            l3_csv = os.path.join(output_dir, 'L3_Messages_Detail.csv')
            l3_csv_safe.to_csv(l3_csv, index=False)
            log.info(f"  Exported L3 CSV: {l3_csv} ({len(l3_csv_safe):,} rows)")

            # Excel: native multiline. Keep original decoded text WITH newlines
            # (no ' | ' replacement) and enable wrap_text so Excel renders
            # multi-line ASN.1/NAS/SIP text properly. Split into sheets if >1M rows.
            EXCEL_MAX_ROWS = 1_048_576
            try:
                from openpyxl.styles import Alignment
                l3_xlsx = os.path.join(output_dir, 'L3_Messages_Detail.xlsx')
                chunk_size = EXCEL_MAX_ROWS - 1  # reserve 1 row for header

                # Excel-safe copy: strip control chars from all object columns.
                l3_xlsx_df = l3_detail.copy()
                for _c in l3_xlsx_df.columns:
                    if l3_xlsx_df[_c].dtype == object:
                        l3_xlsx_df[_c] = l3_xlsx_df[_c].map(_clean_xlsx)

                # Determine 1-based column index of L3_DecodedText for styling
                dec_col_idx = None
                if 'L3_DecodedText' in l3_xlsx_df.columns:
                    dec_col_idx = list(l3_xlsx_df.columns).index('L3_DecodedText') + 1

                def _style_sheet(ws):
                    """Enable wrap_text + top alignment on the decoded-text column."""
                    if dec_col_idx is None:
                        return
                    col_letter = ws.cell(row=1, column=dec_col_idx).column_letter
                    ws.column_dimensions[col_letter].width = 100
                    wrap = Alignment(wrap_text=True, vertical='top')
                    for row_cells in ws.iter_rows(min_row=2, min_col=dec_col_idx,
                                                  max_col=dec_col_idx):
                        for cell in row_cells:
                            cell.alignment = wrap

                with pd.ExcelWriter(l3_xlsx, engine='openpyxl') as writer:
                    n_sheets = 0
                    for i, start in enumerate(range(0, len(l3_xlsx_df), chunk_size)):
                        chunk = l3_xlsx_df.iloc[start:start + chunk_size]
                        sheet = 'L3_Messages' if len(l3_xlsx_df) <= chunk_size else f'L3_Messages_{i+1}'
                        chunk.to_excel(writer, index=False, sheet_name=sheet)
                        _style_sheet(writer.sheets[sheet])
                        n_sheets += 1
                        log.info(f"  Excel sheet {sheet}: {len(chunk):,} rows")
                log.info(f"  Exported L3 Excel: {l3_xlsx} "
                         f"({len(l3_detail):,} rows, {n_sheets} sheet(s))")
            except Exception as e:
                log.warning(f"  Excel export failed: {e}")

    # Export combined matched calls summary
    if grand_matched:
        summary_df = pd.concat(grand_matched, ignore_index=True)
    else:
        summary_df = pd.DataFrame()
    summary_path = os.path.join(output_dir, 'Matched_Calls_Summary.csv')
    summary_df.to_csv(summary_path, index=False)
    log.info(f"  Exported summary: {summary_path}")

    # Export missing Data sessions (SQC gap) -> Missing_Calls_SQC_Gap.csv
    missing_path = os.path.join(output_dir, 'Missing_Calls_SQC_Gap.csv')
    if grand_missing:
        missing_df = pd.concat(grand_missing, ignore_index=True)
        # Drop internal helper columns if present
        drop_cols = [c for c in missing_df.columns if c.startswith('_mf')]
        missing_df = missing_df.drop(columns=drop_cols, errors='ignore')
        missing_df.to_csv(missing_path, index=False)
        log.info(f"  Exported missing Data sessions: {missing_path} ({len(missing_df)} rows)")
    else:
        # Write empty file with headers so stale data isn't left behind
        pd.DataFrame(columns=['JOIN_ID', 'Call_Status', 'Session_Type', 'Session_Name',
                              'Operator', 'IMSI', 'File_Name', 'Call_Start_Time',
                              'Call_End_Time', 'Session_Duration', 'Last_SQC_MF',
                              'Last_SQC_Data_End', 'Gap_Seconds', 'CDR_Source']
                     ).to_csv(missing_path, index=False)
        log.info(f"  No missing Data sessions; wrote empty {missing_path}")

    # Print summary
    log.info(f"\n{'='*60}")
    log.info(f"MULTI-CDR PIPELINE COMPLETE")
    log.info(f"{'='*60}")
    log.info(f"  CDR files processed:         {len(cdr_paths)}")
    log.info(f"  Total failed/dropped:        {total_failed}")
    log.info(f"  Total matched with logs:     {total_matched}")
    log.info(f"  Total processed calls:       {total_processed}")
    log.info(f"  Items skipped on error:      {_run_skip_counter[0]}")
    log.info(f"  Combined Leg A rows:         {len(final_a):,}")
    log.info(f"  Combined Leg B rows:         {len(final_b):,}")

    if not final_a.empty:
        per_source = final_a.groupby('CDR_Source').size()
        log.info(f"  Leg A rows by operator: {per_source.to_dict()}")

    if not final_b.empty:
        per_source = final_b.groupby('CDR_Source').size()
        log.info(f"  Leg B rows by operator: {per_source.to_dict()}")

    return {
        'cdr_count': len(cdr_paths),
        'matched': total_matched,
        'processed': total_processed,
        'leg_a_rows': len(final_a),
        'leg_b_rows': len(final_b),
        'csv_combined': csv_combined if not final_combined.empty else None,
        'skipped': _run_skip_counter[0],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='RCA Automation -- CDR-Driven Pipeline',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--cdr-path', default=None, nargs='*',
                        help='Path(s) to Voice CDR CSV file(s). If omitted, all CSVs in CDR/ folder are used.')
    parser.add_argument('--logfiles-dir', default=None,
                        help='Path to LOGFILES directory with SQC files')
    parser.add_argument('--output-dir', '-d', default=None,
                        help='Output directory (default: ./OUTPUT)')
    parser.add_argument('--config', '-c', default=None,
                        help='radiologs_rca_config.json to use (default: the one next to this script)')
    parser.add_argument('--verbose', '-v', action='store_true')

    args = parser.parse_args()
    if args.config:
        os.environ['RADIOLOGS_RCA_CONFIG'] = os.path.abspath(args.config)

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Auto-detect paths relative to script location
    base_dir = os.path.dirname(os.path.abspath(__file__))

    cdr_paths = args.cdr_path
    if cdr_paths is None:
        # Auto-detect ALL CSV files in CDR/ folder
        cdr_dir = os.path.join(base_dir, 'CDR')
        csv_files = sorted([f for f in os.listdir(cdr_dir) if f.endswith('.csv')])
        if csv_files:
            cdr_paths = [os.path.join(cdr_dir, f) for f in csv_files]
            log.info(f"Auto-detected {len(cdr_paths)} CDR file(s) in {cdr_dir}:")
            for p in cdr_paths:
                log.info(f"  - {os.path.basename(p)}")
        else:
            raise FileNotFoundError(f"No CSV files found in {cdr_dir}")
    elif isinstance(cdr_paths, str):
        cdr_paths = [cdr_paths]

    logfiles_dir = args.logfiles_dir or os.path.join(base_dir, 'LOGFILES')
    output_dir = args.output_dir or os.path.join(base_dir, 'OUTPUT')

    # Use multi-CDR pipeline if multiple files, else single
    if len(cdr_paths) == 1:
        results = run_cdr_pipeline(cdr_paths[0], logfiles_dir, output_dir)
    else:
        results = run_multi_cdr_pipeline(cdr_paths, logfiles_dir, output_dir)

    print(f"\nDone! Processed {results['processed']} calls.")
    if results.get('csv_combined'):
        total = results.get('leg_a_rows', 0) + results.get('leg_b_rows', 0)
        print(f"  Combined: {total:,} rows -> {results['csv_combined']}")
