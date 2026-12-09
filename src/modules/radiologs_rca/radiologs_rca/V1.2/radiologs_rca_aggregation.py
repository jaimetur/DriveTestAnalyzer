"""
RCA Automation — Phase 4: Metric Aggregation (v2)
===================================================
Fixes: no rounding, correct RANConfiguration/Anchor logic, correct NR PUSCH mapping.
Outputs 6 separate files matching EXAMPLE_1 format.

Output files:
  1. Aggregate.csv              — Window info per (JoinID, UE)
  2. LTE_SCell_Aggregation.csv  — Per LTE SCell (EARFCN+PCI): Avg RSRP, SINR
  3. LTE_NCell_Aggregation.csv  — Per LTE NCell (EARFCN+PCI): Avg RSRP
  4. NR_SCell_Aggregation.csv   — Per NR SCell (NRARFCN+PCI): Avg RSRP, SINR
  5. NR_NCell_Aggregation.csv   — Per NR NCell (NRARFCN+PCI): Avg RSRP
  6. NR_LNCell_Aggregation.csv  — Per NR LNCell (EARFCN+PCI): Avg RSRP
  + RCA_Summary.csv             — PCell aggregated metrics + Anchor Access (pre-RCA)
"""

import os
import json
import logging
import argparse
import datetime

import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("radiologs_rca_aggregation")


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------

def load_config(config_path: str) -> dict:
    """Load RCA configuration, extracting parameter values."""
    with open(config_path, 'r') as f:
        raw = json.load(f)
    config = {}
    for section in ['LTE', 'NR', 'General']:
        if section not in raw:
            continue
        config[section] = {}
        for key, val in raw[section].items():
            if key.startswith('_'):
                continue
            if isinstance(val, dict) and 'value' in val:
                config[section][key] = val['value']
            else:
                config[section][key] = val
    log.info(f"Config: LTE window={config['LTE']['Aggregation_Window_s']}s, "
             f"NR window={config['NR']['Aggregation_Window_s']}s")
    return config


# ---------------------------------------------------------------------------
# Connection Type / Anchor Access (Spec 4.1)
# ---------------------------------------------------------------------------

def determine_connection_type_and_anchor(call_data: pd.DataFrame,
                                          window_start: datetime.datetime,
                                          window_end: datetime.datetime) -> tuple:
    """
    Determine Connection Type and Anchor Access from RANConfiguration fields
    within the aggregation window (Spec 4.1.1, 4.1.2).

    Collects RANConfiguration from ALL source tables, takes the LAST value
    in the window to determine the active configuration at call end.

    Returns: (connection_type, anchor_access, ran_config_value)
    """
    # Collect ALL RANConfiguration values with timestamps from all tables
    ran_col_map = {
        'CallSession_RANConfiguration': 'CallSession_FullDate',
        'Event_RANConfiguration': 'Event_FullDate',
        'ATE_RANConfiguration': 'ATE_FullDate',
        'CellInfo_RANConfiguration': 'CellInfo_FullDate',
        'LTERRC_RANConfiguration': 'LTERRC_FullDate',
        'L3_RANConfiguration': 'L3_FullDate',
        'Radio_RANConfiguration': 'Radio_FullDate',
        'Neigh_RANConfiguration': 'Neigh_FullDate',
        'PUSCH_RANConfiguration': 'PUSCH_FullDate',
        'PDSCH_RANConfiguration': 'PDSCH_FullDate',
        'NRRadio_RANConfiguration': 'NRRadio_FullDate',
        'NRBeam_RANConfiguration': 'NRBeam_FullDate',
        'NRPUSCH_RANConfiguration': 'NRPUSCH_FullDate',
        'NRPDSCH_RANConfiguration': 'NRPDSCH_FullDate',
        'NRRRC_RANConfiguration': 'NRRRC_FullDate',
        'NRLTENL_RANConfiguration': 'NRLTENL_FullDate',
        'GSMRadio_RANConfiguration': 'GSMRadio_FullDate',
        'WCDMARadio_RANConfiguration': 'WCDMARadio_FullDate',
    }

    all_ran_entries = []  # [(timestamp, ran_config_value)]

    for ran_col, ts_col in ran_col_map.items():
        if ran_col not in call_data.columns or ts_col not in call_data.columns:
            continue
        mask = call_data[ran_col].notna() & call_data[ts_col].notna()
        for _, row in call_data[mask].iterrows():
            ts = pd.to_datetime(row[ts_col])
            all_ran_entries.append((ts, str(row[ran_col])))

    # Also use the composite 'RANConfiguration' column (coalesced from ALL source
    # tables during pipeline build). This ensures the connection type / anchor is
    # derived from every table that carries a RANConfiguration (e.g. FactCallSession,
    # FactLTECellInfo), even when a call/session has no radio measurements.
    if 'RANConfiguration' in call_data.columns and 'EventFullDate' in call_data.columns:
        mask = call_data['RANConfiguration'].notna() & call_data['EventFullDate'].notna()
        for _, row in call_data[mask].iterrows():
            ts = pd.to_datetime(row['EventFullDate'])
            all_ran_entries.append((ts, str(row['RANConfiguration'])))

    if not all_ran_entries:
        # Fallback: check EventFullDate column
        if 'EventFullDate' in call_data.columns:
            for ran_col in ran_col_map.keys():
                if ran_col in call_data.columns:
                    mask = call_data[ran_col].notna()
                    for _, row in call_data[mask].iterrows():
                        ts = pd.to_datetime(row['EventFullDate'])
                        all_ran_entries.append((ts, str(row[ran_col])))

    if not all_ran_entries:
        return ('UNKNOWN', 'UNKNOWN', None)

    # Sort by timestamp, take the last entry in or before the window
    all_ran_entries.sort(key=lambda x: x[0])

    # Prefer entries within the window
    in_window = [(ts, rc) for ts, rc in all_ran_entries if window_start <= ts <= window_end]
    if in_window:
        last_ran = in_window[-1][1]
    else:
        # Take the last entry before or at window end
        before_window = [(ts, rc) for ts, rc in all_ran_entries if ts <= window_end]
        if before_window:
            last_ran = before_window[-1][1]
        else:
            last_ran = all_ran_entries[-1][1]

    # Map RANConfiguration -> Connection Type (Spec 4.1.1)
    rc_upper = last_ran.upper().strip()
    if rc_upper == 'LTE' or rc_upper == 'LTE-CA':
        connection_type = 'LTE'
    elif '5G EN-DC' in rc_upper or 'EN-DC' in rc_upper or 'EN_DC' in rc_upper:
        connection_type = 'EN-DC'
    elif '5G SA' in rc_upper or rc_upper == '5G-NR' or rc_upper == '5GNR-CA':
        connection_type = 'NR SA'
    elif rc_upper == 'GSM':
        connection_type = 'GSM'
    elif rc_upper in ('WCDMA', 'UMTS', 'HSPA', 'HSPA+'):
        connection_type = 'WCDMA'
    else:
        connection_type = 'UNKNOWN'

    # Map Connection Type -> Anchor Access (Spec 4.1.2)
    anchor_map = {
        'LTE': 'LTE',
        'EN-DC': 'LTE',
        'NR SA': 'NR',
        'GSM': 'GSM',
        'WCDMA': 'WCDMA',
        'UNKNOWN': 'UNKNOWN',
    }
    anchor_access = anchor_map.get(connection_type, 'UNKNOWN')

    return (connection_type, anchor_access, last_ran)


# ---------------------------------------------------------------------------
# Time window filtering
# ---------------------------------------------------------------------------

def _filter_window(df: pd.DataFrame, ts_col: str,
                   w_start: datetime.datetime, w_end: datetime.datetime) -> pd.DataFrame:
    """Filter DataFrame to rows within [w_start, w_end]."""
    if df.empty or ts_col not in df.columns:
        return pd.DataFrame()
    ts = pd.to_datetime(df[ts_col], errors='coerce')
    mask = (ts >= w_start) & (ts <= w_end)
    return df[mask].copy()


# ---------------------------------------------------------------------------
# Aggregation per (JoinID, UE)
# ---------------------------------------------------------------------------

def aggregate_call(call_data: pd.DataFrame, call_end_time: datetime.datetime,
                   config: dict, session_duration=None, call_start_time=None,
                   extend_window_s=None) -> dict:
    """Aggregate all metrics for one (JoinID, UE).

    For Data sessions (session_duration provided): if Aggregation_Window_s > session
    duration, aggregate over the ENTIRE session [call_start_time, call_end_time];
    otherwise use the standard [call_end_time - Window, call_end_time] window.

    extend_window_s: when set (fallback for cases without PCell metrics in the
    standard window, e.g. zero-duration failures), the window is widened to
    [min(call_start,call_end) - W, call_end + W] for both LTE and NR so radio
    measurements around the event are aggregated. The reported *_Aggregation_Window_s
    values are left unchanged; the widening is flagged separately.
    """

    # Use LTE window initially, we'll adjust if Anchor=NR
    lte_window_s = config['LTE']['Aggregation_Window_s']
    nr_window_s = config['NR']['Aggregation_Window_s']

    # Standard windows
    lte_w_start = call_end_time - datetime.timedelta(seconds=lte_window_s)
    nr_w_start = call_end_time - datetime.timedelta(seconds=nr_window_s)
    lte_w_end = call_end_time
    nr_w_end = call_end_time

    # Adaptive window for Data sessions shorter than the aggregation window
    dur = None
    try:
        if session_duration is not None and not pd.isna(session_duration):
            dur = float(session_duration)
    except (ValueError, TypeError):
        dur = None

    if dur is not None and call_start_time is not None:
        # If window > session duration, use the whole session
        if lte_window_s > dur:
            lte_w_start = call_start_time
        if nr_window_s > dur:
            nr_w_start = call_start_time

    # Fallback widening: only when explicitly requested (no PCell metrics in the
    # standard window). Widen symmetrically around the event.
    if extend_window_s:
        w = datetime.timedelta(seconds=float(extend_window_s))
        anchor_start = min(call_start_time, call_end_time) if call_start_time is not None else call_end_time
        lte_w_start = anchor_start - w
        nr_w_start = anchor_start - w
        lte_w_end = call_end_time + w
        nr_w_end = call_end_time + w

    # Determine Connection Type and Anchor Access
    conn_type, anchor, ran_config = determine_connection_type_and_anchor(
        call_data, lte_w_start, lte_w_end)

    result = {
        'RANConfiguration': ran_config,
        'Connection_Type': conn_type,
        'Anchor_Access': anchor,
        'LTE_Aggregation_Window_s': lte_window_s,
        'NR_Aggregation_Window_s': nr_window_s,
        'LTE_Window_Start': lte_w_start,
        'LTE_Window_End': lte_w_end,
        'NR_Window_Start': nr_w_start,
        'NR_Window_End': nr_w_end,
    }

    # --- LTE Metrics ---
    result.update(_aggregate_lte(call_data, lte_w_start, lte_w_end))

    # --- NR Metrics ---
    result.update(_aggregate_nr(call_data, nr_w_start, nr_w_end))

    # --- RRC Reestablishment ---
    result.update(_count_rrc_reestablishment(call_data, lte_w_start, lte_w_end))

    # --- LTE PCell ECI (from CellInfo_ECI matching PCell EARFCN+PCI) ---
    lte_pcell_eci = None
    pcell_earfcn = result.get('LTE_PCell_EARFCN')
    pcell_pci = result.get('LTE_PCell_PCI')
    if pcell_earfcn is not None and pcell_pci is not None:
        # Try CellInfo_ECI first (FactLTECellInfo)
        if 'CellInfo_ECI' in call_data.columns and 'CellInfo_EARFCN' in call_data.columns:
            ci = call_data[
                (call_data['SourceTable'] == 'FactLTECellInfo') &
                (call_data['CellInfo_EARFCN'] == pcell_earfcn) &
                (call_data['CellInfo_PCI'] == pcell_pci) &
                (call_data['CellInfo_ECI'].notna())
            ]
            if not ci.empty:
                lte_pcell_eci = ci['CellInfo_ECI'].iloc[-1]
        # Fallback: LTE_ECI from enrichment
        if lte_pcell_eci is None and 'LTE_ECI' in call_data.columns:
            eci_vals = call_data['LTE_ECI'].dropna()
            if not eci_vals.empty:
                lte_pcell_eci = eci_vals.iloc[-1]
    result['LTE_PCell_ECI'] = lte_pcell_eci

    # --- NR PCell NCI (from NR_NCI matching PCell NRARFCN+PCI) ---
    nr_pcell_nci = None
    nr_pcell_nrarfcn = result.get('NR_PCell_NRARFCN')
    nr_pcell_pci = result.get('NR_PCell_PCI')
    if nr_pcell_nrarfcn is not None and nr_pcell_pci is not None:
        if 'NR_NCI' in call_data.columns:
            nci_vals = call_data['NR_NCI'].dropna()
            if not nci_vals.empty:
                nr_pcell_nci = nci_vals.iloc[-1]
    result['NR_PCell_NCI'] = nr_pcell_nci

    return result


def _aggregate_lte(data: pd.DataFrame, w_start, w_end) -> dict:
    """Aggregate LTE PCell, SCells, NCells. NO ROUNDING."""
    r = {}

    # LTE PCell (CarrierIndex=0) from FactLTERadio
    lte_radio = data[data['SourceTable'] == 'FactLTERadio'].copy()
    if not lte_radio.empty:
        lte_radio['_ts'] = pd.to_datetime(lte_radio['EventFullDate'], errors='coerce')
        pcell = lte_radio[lte_radio['Radio_CarrierIndex'] == 0]
        pw = _filter_window(pcell, '_ts', w_start, w_end)
        if not pw.empty:
            r['LTE_PCell_EARFCN'] = pw['Radio_EARFCN'].dropna().iloc[-1] if pw['Radio_EARFCN'].notna().any() else None
            r['LTE_PCell_PCI'] = pw['Radio_PhyCellId'].dropna().iloc[-1] if pw['Radio_PhyCellId'].notna().any() else None
            r['LTE_PCell_RSRP'] = pw['Radio_RSRP'].mean() if pw['Radio_RSRP'].notna().any() else None
            r['LTE_PCell_RSRQ'] = pw['Radio_RSRQ'].mean() if pw['Radio_RSRQ'].notna().any() else None
            r['LTE_PCell_SINR'] = pw['Radio_SINR'].mean() if pw['Radio_SINR'].notna().any() else None

        # LTE SCells (CarrierIndex > 0) - exclude SCell whose (EARFCN,PCI)==PCell
        scells = lte_radio[lte_radio['Radio_CarrierIndex'] > 0]
        sw = _filter_window(scells, '_ts', w_start, w_end)
        scell_list = []
        pc_e, pc_p = r.get('LTE_PCell_EARFCN'), r.get('LTE_PCell_PCI')
        if not sw.empty:
            for (earfcn, pci), grp in sw.groupby(['Radio_EARFCN', 'Radio_PhyCellId']):
                # Exclude SCell on the SAME frequency (EARFCN) as PCell:
                # one carrier cannot be both PCell and SCell.
                if pc_e is not None and earfcn == pc_e:
                    continue
                scell_list.append({
                    'EARFCN': earfcn, 'PCI': pci,
                    'Avg_RSRP': grp['Radio_RSRP'].mean() if grp['Radio_RSRP'].notna().any() else None,
                    'Avg_RSRQ': grp['Radio_RSRQ'].mean() if grp['Radio_RSRQ'].notna().any() else None,
                    'Avg_SINR': grp['Radio_SINR'].mean() if grp['Radio_SINR'].notna().any() else None,
                })
        r['LTE_SCells'] = scell_list

    # LTE PCell UE Tx Power from FactLTEPUSCHStatisticsCarrier
    lte_pusch = data[data['SourceTable'] == 'FactLTEPUSCHStatisticsCarrier'].copy()
    if not lte_pusch.empty:
        lte_pusch['_ts'] = pd.to_datetime(lte_pusch['EventFullDate'], errors='coerce')
        pp = lte_pusch[lte_pusch['PUSCH_CarrierIndex'] == 0]
        ppw = _filter_window(pp, '_ts', w_start, w_end)
        if not ppw.empty:
            if ppw['PUSCH_PuschTxPower'].notna().any():
                r['LTE_PCell_UE_Tx_Power'] = ppw['PUSCH_PuschTxPower'].mean()
            if 'PUSCH_AvgMCS' in ppw.columns and ppw['PUSCH_AvgMCS'].notna().any():
                r['LTE_PCell_PUSCH_MCS'] = ppw['PUSCH_AvgMCS'].mean()
            if 'PUSCH_QPSKRate' in ppw.columns and ppw['PUSCH_QPSKRate'].notna().any():
                r['LTE_PCell_PUSCH_QPSKRate'] = ppw['PUSCH_QPSKRate'].mean()
            if 'PUSCH_NumRBs' in ppw.columns and ppw['PUSCH_NumRBs'].notna().any():
                r['LTE_PCell_PUSCH_RBs'] = ppw['PUSCH_NumRBs'].mean()

    # LTE PCell PDSCH metrics from FactLTEPDSCHStatisticsCarrier
    lte_pdsch = data[data['SourceTable'] == 'FactLTEPDSCHStatisticsCarrier'].copy()
    if not lte_pdsch.empty:
        lte_pdsch['_ts'] = pd.to_datetime(lte_pdsch['EventFullDate'], errors='coerce')
        # PDSCH (spec does not specify CarrierIndex filter -> aggregate all in window)
        pdw = _filter_window(lte_pdsch, '_ts', w_start, w_end)
        if not pdw.empty:
            if 'PDSCH_BLERDecimal' in pdw.columns and pdw['PDSCH_BLERDecimal'].notna().any():
                r['LTE_PCell_PDSCH_BLER'] = pdw['PDSCH_BLERDecimal'].mean()
            if 'PDSCH_AvgMCS' in pdw.columns and pdw['PDSCH_AvgMCS'].notna().any():
                r['LTE_PCell_PDSCH_MCS'] = pdw['PDSCH_AvgMCS'].mean()
            if 'PDSCH_QPSKRate' in pdw.columns and pdw['PDSCH_QPSKRate'].notna().any():
                r['LTE_PCell_PDSCH_QPSKRate'] = pdw['PDSCH_QPSKRate'].mean()
            if 'PDSCH_AvgCQI' in pdw.columns and pdw['PDSCH_AvgCQI'].notna().any():
                r['LTE_PCell_PDSCH_CQI'] = pdw['PDSCH_AvgCQI'].mean()
            if 'PDSCH_NumRBs' in pdw.columns and pdw['PDSCH_NumRBs'].notna().any():
                r['LTE_PCell_PDSCH_RBs'] = pdw['PDSCH_NumRBs'].mean()

    # LTE NCells from FactLTENeighbors - exclude NCell whose (EARFCN,PCI)==PCell
    lte_neigh = data[data['SourceTable'] == 'FactLTENeighbors'].copy()
    ncell_list = []
    pc_e, pc_p = r.get('LTE_PCell_EARFCN'), r.get('LTE_PCell_PCI')
    if not lte_neigh.empty:
        lte_neigh['_ts'] = pd.to_datetime(lte_neigh['EventFullDate'], errors='coerce')
        nw = _filter_window(lte_neigh, '_ts', w_start, w_end)
        if not nw.empty:
            for (earfcn, pci), grp in nw.groupby(['Neigh_DL_EARFCN', 'Neigh_PCI']):
                if pc_e is not None and pc_p is not None and earfcn == pc_e and pci == pc_p:
                    continue  # self-neighbor (same as PCell) - skip
                ncell_list.append({
                    'EARFCN': earfcn, 'PCI': pci,
                    'Avg_RSRP': grp['Neigh_RSRP'].mean() if grp['Neigh_RSRP'].notna().any() else None,
                    'Avg_RSRQ': grp['Neigh_RSRQ'].mean() if grp['Neigh_RSRQ'].notna().any() else None,
                })
    r['LTE_NCells'] = ncell_list

    return r


def _aggregate_nr(data: pd.DataFrame, w_start, w_end) -> dict:
    """Aggregate NR PCell, SCells, NCells, LNCells. NO ROUNDING."""
    r = {}

    # NR PCell (CarrierIndex=0) from FactNR5GRadio
    nr_radio = data[data['SourceTable'] == 'FactNR5GRadio'].copy()
    if not nr_radio.empty:
        nr_radio['_ts'] = pd.to_datetime(nr_radio['EventFullDate'], errors='coerce')
        pcell = nr_radio[nr_radio['NRRadio_CarrierIndex'] == 0]
        pw = _filter_window(pcell, '_ts', w_start, w_end)
        if not pw.empty:
            r['NR_PCell_NRARFCN'] = pw['NRRadio_NRARFCN'].dropna().iloc[-1] if pw['NRRadio_NRARFCN'].notna().any() else None
            r['NR_PCell_PCI'] = pw['NRRadio_PCI'].dropna().iloc[-1] if pw['NRRadio_PCI'].notna().any() else None
            r['NR_PCell_RSRP'] = pw['NRRadio_RSRP'].mean() if pw['NRRadio_RSRP'].notna().any() else None
            r['NR_PCell_RSRQ'] = pw['NRRadio_RSRQ'].mean() if pw['NRRadio_RSRQ'].notna().any() else None
            r['NR_PCell_SINR'] = pw['NRRadio_SINR'].mean() if pw['NRRadio_SINR'].notna().any() else None

        # NR SCells - exclude SCell whose (NRARFCN,PCI)==PCell
        scells = nr_radio[nr_radio['NRRadio_CarrierIndex'] > 0]
        sw = _filter_window(scells, '_ts', w_start, w_end)
        scell_list = []
        pc_a, pc_p = r.get('NR_PCell_NRARFCN'), r.get('NR_PCell_PCI')
        if not sw.empty:
            for (arfcn, pci), grp in sw.groupby(['NRRadio_NRARFCN', 'NRRadio_PCI']):
                # Exclude SCell on the SAME frequency (NRARFCN) as PCell.
                if pc_a is not None and arfcn == pc_a:
                    continue
                scell_list.append({
                    'NRARFCN': arfcn, 'PCI': pci,
                    'Avg_RSRP': grp['NRRadio_RSRP'].mean() if grp['NRRadio_RSRP'].notna().any() else None,
                    'Avg_RSRQ': grp['NRRadio_RSRQ'].mean() if grp['NRRadio_RSRQ'].notna().any() else None,
                    'Avg_SINR': grp['NRRadio_SINR'].mean() if grp['NRRadio_SINR'].notna().any() else None,
                })
        r['NR_SCells'] = scell_list

    # NR PCell UE Tx Power from FactNR5GPUSCHStatisticsCarrier
    nr_pusch = data[data['SourceTable'] == 'FactNR5GPUSCHStatisticsCarrier'].copy()
    if not nr_pusch.empty:
        nr_pusch['_ts'] = pd.to_datetime(nr_pusch['EventFullDate'], errors='coerce')
        npw = _filter_window(nr_pusch, '_ts', w_start, w_end)
        if not npw.empty:
            if npw['NRPUSCH_PUSCHTxPower'].notna().any():
                r['NR_PCell_UE_Tx_Power'] = npw['NRPUSCH_PUSCHTxPower'].mean()
            if 'NRPUSCH_AvgMCSIndex' in npw.columns and npw['NRPUSCH_AvgMCSIndex'].notna().any():
                r['NR_PCell_PUSCH_MCS'] = npw['NRPUSCH_AvgMCSIndex'].mean()
            if 'NRPUSCH_NumRBs' in npw.columns and npw['NRPUSCH_NumRBs'].notna().any():
                r['NR_PCell_PUSCH_RBs'] = npw['NRPUSCH_NumRBs'].mean()

    # NR PCell PDSCH metrics from FactNR5GPDSCHStatisticsCarrier
    nr_pdsch = data[data['SourceTable'] == 'FactNR5GPDSCHStatisticsCarrier'].copy()
    if not nr_pdsch.empty:
        nr_pdsch['_ts'] = pd.to_datetime(nr_pdsch['EventFullDate'], errors='coerce')
        npdw = _filter_window(nr_pdsch, '_ts', w_start, w_end)
        if not npdw.empty:
            if 'NRPDSCH_BLERDecimal' in npdw.columns and npdw['NRPDSCH_BLERDecimal'].notna().any():
                r['NR_PCell_PDSCH_BLER'] = npdw['NRPDSCH_BLERDecimal'].mean()
            if 'NRPDSCH_AvgMCSIndex' in npdw.columns and npdw['NRPDSCH_AvgMCSIndex'].notna().any():
                r['NR_PCell_PDSCH_MCS'] = npdw['NRPDSCH_AvgMCSIndex'].mean()
            if 'NRPDSCH_NumRBs' in npdw.columns and npdw['NRPDSCH_NumRBs'].notna().any():
                r['NR_PCell_PDSCH_RBs'] = npdw['NRPDSCH_NumRBs'].mean()

    # NR NCells (Technology=5G NR)
    nr_neigh = data[
        (data['SourceTable'] == 'FactNR5GLTENeighborList') &
        (data.get('NRLTENL_Technology', pd.Series()) == '5G NR')
    ].copy() if 'NRLTENL_Technology' in data.columns else pd.DataFrame()
    nr_ncell_list = []
    pc_a, pc_p = r.get('NR_PCell_NRARFCN'), r.get('NR_PCell_PCI')
    if not nr_neigh.empty:
        nr_neigh['_ts'] = pd.to_datetime(nr_neigh['EventFullDate'], errors='coerce')
        nw = _filter_window(nr_neigh, '_ts', w_start, w_end)
        if not nw.empty:
            for (arfcn, pci), grp in nw.groupby(['NRLTENL_ARFCN', 'NRLTENL_PCI']):
                if pc_a is not None and pc_p is not None and arfcn == pc_a and pci == pc_p:
                    continue  # self-neighbor (same as NR PCell) - skip
                nr_ncell_list.append({
                    'NRARFCN': arfcn, 'PCI': pci,
                    'Avg_RSRP': grp['NRLTENL_RSRP'].mean() if grp['NRLTENL_RSRP'].notna().any() else None,
                    'Avg_RSRQ': grp['NRLTENL_RSRQ'].mean() if grp['NRLTENL_RSRQ'].notna().any() else None,
                })
    r['NR_NCells'] = nr_ncell_list

    # NR LNCells (Technology=LTE)
    lte_neigh_nr = data[
        (data['SourceTable'] == 'FactNR5GLTENeighborList') &
        (data.get('NRLTENL_Technology', pd.Series()) == 'LTE')
    ].copy() if 'NRLTENL_Technology' in data.columns else pd.DataFrame()
    lncell_list = []
    if not lte_neigh_nr.empty:
        lte_neigh_nr['_ts'] = pd.to_datetime(lte_neigh_nr['EventFullDate'], errors='coerce')
        lw = _filter_window(lte_neigh_nr, '_ts', w_start, w_end)
        if not lw.empty:
            for (earfcn, pci), grp in lw.groupby(['NRLTENL_ARFCN', 'NRLTENL_PCI']):
                lncell_list.append({
                    'EARFCN': earfcn, 'PCI': pci,
                    'Avg_RSRP': grp['NRLTENL_RSRP'].mean() if grp['NRLTENL_RSRP'].notna().any() else None,
                })
    r['NR_LNCells'] = lncell_list

    return r


def _count_rrc_reestablishment(data: pd.DataFrame, w_start, w_end) -> dict:
    """Count RRC Reestablishment messages in window."""
    r = {'LTE_Reestablishment_Count': 0, 'NR_Reestablishment_Count': 0}
    l3 = data[data['SourceTable'] == 'FactL3Messages'].copy()
    if l3.empty:
        return r
    l3['_ts'] = pd.to_datetime(l3['EventFullDate'], errors='coerce')
    l3w = _filter_window(l3, '_ts', w_start, w_end)
    if l3w.empty:
        return r
    r['LTE_Reestablishment_Count'] = len(l3w[
        (l3w['L3_Layer'] == 'LTE-RRC') &
        (l3w['L3_SimpleMsgName'].str.contains('Reestablishment', case=False, na=False))
    ])
    r['NR_Reestablishment_Count'] = len(l3w[
        (l3w['L3_Layer'] == '5GNR-RRC') &
        (l3w['L3_SimpleMsgName'].str.contains('Reestablishment', case=False, na=False))
    ])
    return r


# ---------------------------------------------------------------------------
# Per-PCell-segment aggregation (RCA_Aggr_Metrics_PCell.csv)
# ---------------------------------------------------------------------------

def _mean_in(df, ts_col, col, t0, t1, inclusive_end=False):
    """Mean of numeric col for rows in the segment interval.
    inclusive_end=False -> [t0, t1) (t1 is the NEXT segment's start; its first
    sample must not be counted in this segment).
    inclusive_end=True  -> [t0, t1] (last segment ending at call end)."""
    if df is None or df.empty or col not in df.columns:
        return None
    if inclusive_end:
        m = (df[ts_col] >= t0) & (df[ts_col] <= t1)
    else:
        m = (df[ts_col] >= t0) & (df[ts_col] < t1)
    v = pd.to_numeric(df.loc[m, col], errors='coerce').dropna()
    return v.mean() if len(v) else None


def _norm_ran(raw):
    """Normalize a raw RANConfiguration string to a canonical category."""
    if raw is None:
        return None
    u = str(raw).upper().strip()
    if u in ('LTE', 'LTE-CA'):
        return 'LTE'
    if '5G EN-DC' in u or u in ('EN-DC', 'EN_DC'):
        return 'EN-DC'
    if '5G SA' in u or u in ('5G-NR', '5GNR-CA', 'NR SA'):
        return 'NR SA'
    if u == 'GSM':
        return 'GSM'
    if u in ('UMTS', 'WCDMA'):
        return 'UMTS'
    return u or None


def _conn_anchor_from_ran(cat):
    """Map canonical RAN category -> (Connection_Type, Anchor_Access)."""
    m = {
        'LTE': ('LTE', 'LTE'),
        'EN-DC': ('EN-DC', 'LTE'),
        'NR SA': ('NR SA', 'NR'),
        'GSM': ('GSM', 'GSM'),
        'UMTS': ('UMTS', 'UMTS'),
    }
    return m.get(cat, ('UNKNOWN', 'UNKNOWN'))


def _segments_from_series(ser_df, freq_col, pci_col, ran_ok_set, final_end=None):
    """Given a time-sorted DataFrame of PCell samples (CarrierIndex==0) with
    columns [_ts, freq_col, pci_col, RANConfiguration], produce contiguous
    serving segments. A NEW segment starts when ANY of (freq, pci, normalized
    RANConfiguration) changes, or when RANConfiguration leaves ran_ok_set.
    Each returned dict: {freq, pci, ran, t_start, t_end, closed}.
    t_end = start of next segment / RAT-change time (closed=True); the last
    still-open segment gets t_end=final_end (closed=False).
    Metric aggregation uses [t_start, t_end) for closed segments and
    [t_start, t_end] for the final one."""
    segs = []
    cur = None
    for _, row in ser_df.iterrows():
        cat = _norm_ran(row.get('RANConfiguration'))
        ran_ok = cat in ran_ok_set
        f = row.get(freq_col)
        p = row.get(pci_col)
        ts = row['_ts']
        if not ran_ok or pd.isna(f) or pd.isna(p):
            # serving by this RAT ends here (IRAT / no serving)
            if cur is not None:
                cur['t_end'] = ts
                cur['closed'] = True
                segs.append(cur)
                cur = None
            continue
        if cur is None:
            cur = {'freq': f, 'pci': p, 'ran': cat, 't_start': ts, 't_end': ts, 'closed': False}
        elif f == cur['freq'] and p == cur['pci'] and cat == cur['ran']:
            cur['t_end'] = ts  # extend (same cell AND same RAN config)
        else:
            # cell OR RANConfiguration changed -> close previous, open new
            cur['t_end'] = ts
            cur['closed'] = True
            segs.append(cur)
            cur = {'freq': f, 'pci': p, 'ran': cat, 't_start': ts, 't_end': ts, 'closed': False}
    if cur is not None:
        if final_end is not None:
            cur['t_end'] = final_end
        cur['closed'] = False
        segs.append(cur)
    return segs


def _overlaps(t0, t1, w0, w1):
    """True if [t0,t1] overlaps [w0,w1]."""
    if w0 is None or w1 is None:
        return False
    return t0 <= w1 and t1 >= w0


def aggregate_pcell_segments(call_data: pd.DataFrame, common: dict, agg: dict,
                             call_start_time, call_end_time,
                             lte_w_start, nr_w_start) -> list:
    """Build per-PCell-segment rows for one (JoinID, UE).
    Returns list of row dicts (LTE segments then NR segments)."""
    rows = []
    # Canonical RAN categories (see _norm_ran) in which each RAT provides a PCell
    LTE_RAN = {'LTE', 'EN-DC'}
    NR_RAN = {'NR SA', 'EN-DC'}

    total_s = None
    try:
        if call_start_time is not None and call_end_time is not None:
            total_s = (call_end_time - call_start_time).total_seconds()
    except Exception:
        total_s = None

    meta = {
        'Campaign': common.get('Campaign'), 'Operator': common.get('Operator'),
        'Session_Type': common.get('Session_Type'), 'Session_Name': common.get('Session_Name'),
        'Call_Status': common.get('Call_Status'), 'JoinID': common.get('JoinID'),
        'UE': common.get('UE'), 'Source_File_Name': common.get('Source_File_Name'),
        'Session_Duration': common.get('Session_Duration'),
        'LTE_Aggregation_Window_s': agg.get('LTE_Aggregation_Window_s'),
        'NR_Aggregation_Window_s': agg.get('NR_Aggregation_Window_s'),
    }
    lte_win_s = agg.get('LTE_Aggregation_Window_s')
    nr_win_s = agg.get('NR_Aggregation_Window_s')

    # ---------- LTE PCell segments ----------
    lte_radio = call_data[call_data['SourceTable'] == 'FactLTERadio'].copy()
    if not lte_radio.empty:
        lte_radio['_ts'] = pd.to_datetime(lte_radio['EventFullDate'], errors='coerce')
        lte_pc = lte_radio[lte_radio['Radio_CarrierIndex'] == 0].sort_values('_ts')
        lte_pc = lte_pc[lte_pc['_ts'].notna()]
        segs = _segments_from_series(lte_pc, 'Radio_EARFCN', 'Radio_PhyCellId', LTE_RAN,
                                     final_end=call_end_time)

        lte_pusch = lte_radio  # placeholder; PUSCH/PDSCH pulled below
        pusch = call_data[call_data['SourceTable'] == 'FactLTEPUSCHStatisticsCarrier'].copy()
        if not pusch.empty:
            pusch['_ts'] = pd.to_datetime(pusch['EventFullDate'], errors='coerce')
            pusch = pusch[pusch['PUSCH_CarrierIndex'] == 0]
        pdsch = call_data[call_data['SourceTable'] == 'FactLTEPDSCHStatisticsCarrier'].copy()
        if not pdsch.empty:
            pdsch['_ts'] = pd.to_datetime(pdsch['EventFullDate'], errors='coerce')
        cellinfo = call_data[call_data['SourceTable'] == 'FactLTECellInfo'].copy()
        if not cellinfo.empty:
            cellinfo['_ts'] = pd.to_datetime(cellinfo['EventFullDate'], errors='coerce')
        l3 = call_data[call_data['SourceTable'] == 'FactL3Messages'].copy()
        if not l3.empty:
            l3['_ts'] = pd.to_datetime(l3['EventFullDate'], errors='coerce')

        for seg in segs:
            t0, t1 = seg['t_start'], seg['t_end']
            incl = not seg.get('closed', False)  # last (open) segment: inclusive end
            serv = (t1 - t0).total_seconds()

            def _hmask(dframe):
                if incl:
                    return (dframe['_ts'] >= t0) & (dframe['_ts'] <= t1)
                return (dframe['_ts'] >= t0) & (dframe['_ts'] < t1)

            # ECI: match CellInfo by EARFCN+PCI within segment; fallback last non-null combined
            eci = None
            if not cellinfo.empty and 'CellInfo_EARFCN' in cellinfo.columns:
                ci = cellinfo[(cellinfo['CellInfo_EARFCN'] == seg['freq']) &
                              (cellinfo['CellInfo_PCI'] == seg['pci']) & _hmask(cellinfo)]
                col = 'LTE_ECI_Combined' if 'LTE_ECI_Combined' in ci.columns else ('CellInfo_ECI' if 'CellInfo_ECI' in ci.columns else None)
                if col and not ci.empty and ci[col].notna().any():
                    eci = ci[col].dropna().iloc[-1]
            if eci is None and 'LTE_ECI_Combined' in lte_pc.columns:
                seg_rows = lte_pc[_hmask(lte_pc)]
                if 'LTE_ECI_Combined' in seg_rows.columns and seg_rows['LTE_ECI_Combined'].notna().any():
                    eci = seg_rows['LTE_ECI_Combined'].dropna().iloc[-1]
            in_win = _overlaps(t0, t1, lte_w_start, call_end_time)
            perc_total = (100.0 * serv / total_s) if (total_s and total_s > 0) else None
            perc_win = None
            if in_win and lte_win_s:
                ov0 = max(t0, lte_w_start); ov1 = min(t1, call_end_time)
                ov = max(0.0, (ov1 - ov0).total_seconds())
                perc_win = 100.0 * ov / lte_win_s if lte_win_s > 0 else None
            # RRC reest count in segment (LTE-RRC)
            reest = 0
            if not l3.empty:
                reest = len(l3[_hmask(l3) &
                               (l3['L3_Layer'] == 'LTE-RRC') &
                               (l3['L3_SimpleMsgName'].str.contains('Reestablishment', case=False, na=False))])
            ctype, anchor = _conn_anchor_from_ran(seg.get('ran'))
            rows.append({
                **meta,
                'Connection_Type': ctype, 'Anchor_Access': anchor,
                '_t_start': t0, '_t_end': t1, '_seg_kind': 'LTE', '_ran': seg.get('ran'),
                'LTE_PCell_ECI': eci,
                'LTE_PCell_EARFCN': seg['freq'], 'LTE_PCell_PCI': seg['pci'],
                'LTE_PCell_Serv_Time': serv,
                'LTE_PCell_Perc_Time_Total': perc_total,
                'LTE_PCell_Perc_Time_Aggr_Window': perc_win,
                'Aggregation_Window_LTE': 'YES' if in_win else None,
                'LTE_Avg_PCell_RSRP': _mean_in(lte_pc, '_ts', 'Radio_RSRP', t0, t1, incl),
                'LTE_Avg_PCell_RSRQ': _mean_in(lte_pc, '_ts', 'Radio_RSRQ', t0, t1, incl),
                'LTE_Avg_PCell_SINR': _mean_in(lte_pc, '_ts', 'Radio_SINR', t0, t1, incl),
                'LTE_Avg_PCell_TxPower_dBm': _mean_in(pusch, '_ts', 'PUSCH_PuschTxPower', t0, t1, incl),
                'LTE_RRC_Reest_Count': reest,
                'LTE_Avg_PCell_PUSCH_MCS': _mean_in(pusch, '_ts', 'PUSCH_AvgMCS', t0, t1, incl),
                'LTE_Avg_PCell_PUSCH_QPSKRate': _mean_in(pusch, '_ts', 'PUSCH_QPSKRate', t0, t1, incl),
                'LTE_Avg_PCell_PUSCH_RBs': _mean_in(pusch, '_ts', 'PUSCH_NumRBs', t0, t1, incl),
                'LTE_Avg_PCell_PDSCH_BLER': _mean_in(pdsch, '_ts', 'PDSCH_BLERDecimal', t0, t1, incl),
                'LTE_Avg_PCell_PDSCH_MCS': _mean_in(pdsch, '_ts', 'PDSCH_AvgMCS', t0, t1, incl),
                'LTE_Avg_PCell_PDSCH_QPSKRate': _mean_in(pdsch, '_ts', 'PDSCH_QPSKRate', t0, t1, incl),
                'LTE_Avg_PCell_PDSCH_CQI': _mean_in(pdsch, '_ts', 'PDSCH_AvgCQI', t0, t1, incl),
                'LTE_Avg_PCell_PDSCH_RBs': _mean_in(pdsch, '_ts', 'PDSCH_NumRBs', t0, t1, incl),
                '_seg_kind': 'LTE',
            })

    # ---------- NR PCell segments ----------
    nr_radio = call_data[call_data['SourceTable'] == 'FactNR5GRadio'].copy()
    if not nr_radio.empty:
        nr_radio['_ts'] = pd.to_datetime(nr_radio['EventFullDate'], errors='coerce')
        nr_pc = nr_radio[nr_radio['NRRadio_CarrierIndex'] == 0].sort_values('_ts')
        nr_pc = nr_pc[nr_pc['_ts'].notna()]
        segs = _segments_from_series(nr_pc, 'NRRadio_NRARFCN', 'NRRadio_PCI', NR_RAN,
                                     final_end=call_end_time)

        npusch = call_data[call_data['SourceTable'] == 'FactNR5GPUSCHStatisticsCarrier'].copy()
        if not npusch.empty:
            npusch['_ts'] = pd.to_datetime(npusch['EventFullDate'], errors='coerce')
        npdsch = call_data[call_data['SourceTable'] == 'FactNR5GPDSCHStatisticsCarrier'].copy()
        if not npdsch.empty:
            npdsch['_ts'] = pd.to_datetime(npdsch['EventFullDate'], errors='coerce')
        nl3 = call_data[call_data['SourceTable'] == 'FactL3Messages'].copy()
        if not nl3.empty:
            nl3['_ts'] = pd.to_datetime(nl3['EventFullDate'], errors='coerce')

        for seg in segs:
            t0, t1 = seg['t_start'], seg['t_end']
            incl = not seg.get('closed', False)
            serv = (t1 - t0).total_seconds()

            def _hmaskn(dframe):
                if incl:
                    return (dframe['_ts'] >= t0) & (dframe['_ts'] <= t1)
                return (dframe['_ts'] >= t0) & (dframe['_ts'] < t1)

            nci = None
            if 'NR_NCI' in nr_pc.columns:
                seg_rows = nr_pc[_hmaskn(nr_pc)]
                if seg_rows['NR_NCI'].notna().any():
                    nci = seg_rows['NR_NCI'].dropna().iloc[-1]
            in_win = _overlaps(t0, t1, nr_w_start, call_end_time)
            perc_total = (100.0 * serv / total_s) if (total_s and total_s > 0) else None
            perc_win = None
            if in_win and nr_win_s:
                ov0 = max(t0, nr_w_start); ov1 = min(t1, call_end_time)
                ov = max(0.0, (ov1 - ov0).total_seconds())
                perc_win = 100.0 * ov / nr_win_s if nr_win_s > 0 else None
            reest = 0
            if not nl3.empty:
                reest = len(nl3[_hmaskn(nl3) &
                               (nl3['L3_Layer'] == '5GNR-RRC') &
                               (nl3['L3_SimpleMsgName'].str.contains('Reestablishment', case=False, na=False))])
            ctype, anchor = _conn_anchor_from_ran(seg.get('ran'))
            rows.append({
                **meta,
                'Connection_Type': ctype, 'Anchor_Access': anchor,
                '_t_start': t0, '_t_end': t1, '_seg_kind': 'NR', '_ran': seg.get('ran'),
                'NR_PCell_NCI': nci,
                'NR_PCell_NRARFCN': seg['freq'], 'NR_PCell_PCI': seg['pci'],
                'NR_PCell_Serv_Time': serv,
                'NR_PCell_Perc_Time_Total': perc_total,
                'NR_PCell_Perc_Time_Aggr_Window': perc_win,
                'Aggregation_Window_NR': 'YES' if in_win else None,
                'NR_Avg_PCell_RSRP': _mean_in(nr_pc, '_ts', 'NRRadio_RSRP', t0, t1, incl),
                'NR_Avg_PCell_RSRQ': _mean_in(nr_pc, '_ts', 'NRRadio_RSRQ', t0, t1, incl),
                'NR_Avg_PCell_SINR': _mean_in(nr_pc, '_ts', 'NRRadio_SINR', t0, t1, incl),
                'NR_Avg_PCell_TxPower_dBm': _mean_in(npusch, '_ts', 'NRPUSCH_PUSCHTxPower', t0, t1, incl),
                'NR_RRC_Reest_Count': reest,
                'NR_Avg_PCell_PUSCH_MCS': _mean_in(npusch, '_ts', 'NRPUSCH_AvgMCSIndex', t0, t1, incl),
                'NR_Avg_PCell_PUSCH_RBs': _mean_in(npusch, '_ts', 'NRPUSCH_NumRBs', t0, t1, incl),
                'NR_Avg_PCell_PDSCH_BLER': _mean_in(npdsch, '_ts', 'NRPDSCH_BLERDecimal', t0, t1, incl),
                'NR_Avg_PCell_PDSCH_MCS': _mean_in(npdsch, '_ts', 'NRPDSCH_AvgMCSIndex', t0, t1, incl),
                'NR_Avg_PCell_PDSCH_RBs': _mean_in(npdsch, '_ts', 'NRPDSCH_NumRBs', t0, t1, incl),
                '_seg_kind': 'NR',
            })

    # ---------- GSM / UMTS segments (no PCell cells, but get an order) ----------
    # Build a unified RAN timeline from all CI=0 serving radio samples.
    ran_tl = []
    lr = call_data[call_data['SourceTable'] == 'FactLTERadio'].copy()
    if not lr.empty:
        lr = lr[lr['Radio_CarrierIndex'] == 0]
        for _, rw in lr.iterrows():
            ran_tl.append((pd.to_datetime(rw['EventFullDate'], errors='coerce'),
                           _norm_ran(rw.get('RANConfiguration'))))
    nr_ = call_data[call_data['SourceTable'] == 'FactNR5GRadio'].copy()
    if not nr_.empty:
        nr_ = nr_[nr_['NRRadio_CarrierIndex'] == 0]
        for _, rw in nr_.iterrows():
            ran_tl.append((pd.to_datetime(rw['EventFullDate'], errors='coerce'),
                           _norm_ran(rw.get('RANConfiguration'))))
    # Also consider RANConfiguration carried on any row (for GSM/UMTS periods
    # where no LTE/NR radio exists) via the enrichment column if present.
    if 'RANConfiguration' in call_data.columns:
        gu = call_data[call_data['RANConfiguration'].notna()]
        for _, rw in gu.iterrows():
            cat = _norm_ran(rw.get('RANConfiguration'))
            if cat in ('GSM', 'UMTS'):
                ran_tl.append((pd.to_datetime(rw['EventFullDate'], errors='coerce'), cat))
    ran_tl = [(t, c) for t, c in ran_tl if pd.notna(t)]
    ran_tl.sort(key=lambda x: x[0])
    # Contiguous GSM/UMTS segments
    cur = None
    gsm_umts_segs = []
    for t, c in ran_tl:
        if c in ('GSM', 'UMTS'):
            if cur is None:
                cur = {'ran': c, 't_start': t, 't_end': t}
            elif c == cur['ran']:
                cur['t_end'] = t
            else:
                gsm_umts_segs.append(cur); cur = {'ran': c, 't_start': t, 't_end': t}
        else:
            if cur is not None:
                cur['t_end'] = t
                gsm_umts_segs.append(cur); cur = None
    if cur is not None:
        cur['t_end'] = call_end_time if call_end_time is not None else cur['t_end']
        gsm_umts_segs.append(cur)
    for seg in gsm_umts_segs:
        serv = (seg['t_end'] - seg['t_start']).total_seconds()
        ctype, anchor = _conn_anchor_from_ran(seg['ran'])
        perc_total = (100.0 * serv / total_s) if (total_s and total_s > 0) else None
        rows.append({
            **meta,
            'Connection_Type': ctype, 'Anchor_Access': anchor,
            '_t_start': seg['t_start'], '_t_end': seg['t_end'],
            '_seg_kind': 'OTHER', '_ran': seg['ran'],
            # All PCell metric columns remain empty for GSM/UMTS
        })

    # ---------- Assign PCell_Order (Anchor-based) and order rows ----------
    # Anchor rows get a new number: LTE (LTE / EN-DC), NR SA, GSM, UMTS.
    # EN-DC NR rows are NOT anchors: they inherit the order of the LAST LTE
    # PCell within the same contiguous EN-DC connection and are placed right
    # after their LTE PCell(s).
    def _is_endc_nr(row):
        return row.get('_seg_kind') == 'NR' and row.get('_ran') == 'EN-DC'

    anchors = [r for r in rows if not _is_endc_nr(r)]
    endc_nr = [r for r in rows if _is_endc_nr(r)]
    anchors.sort(key=lambda x: (x.get('_t_start') is None, x.get('_t_start')))
    for i, r in enumerate(anchors, start=1):
        r['PCell_Order'] = i

    # For each EN-DC NR row, inherit order of the LAST LTE PCell within the
    # SAME contiguous EN-DC connection. An EN-DC connection is a maximal time
    # span covered by EN-DC LTE and/or EN-DC NR segments with no non-EN-DC gap.
    lte_endc = [r for r in anchors
                if r.get('_seg_kind') == 'LTE' and r.get('_ran') == 'EN-DC']
    # Build contiguous EN-DC connection intervals from all EN-DC segments
    endc_all = sorted(
        [r for r in rows if r.get('_ran') == 'EN-DC'
         and r.get('_t_start') is not None and r.get('_t_end') is not None],
        key=lambda r: r['_t_start'])
    connections = []  # list of [start, end]
    for r in endc_all:
        s0, e0 = r['_t_start'], r['_t_end']
        if connections and s0 <= connections[-1][1]:
            connections[-1][1] = max(connections[-1][1], e0)
        else:
            connections.append([s0, e0])

    def _conn_of(ts):
        for c in connections:
            if c[0] <= ts <= c[1]:
                return tuple(c)
        return None

    for nr_row in endc_nr:
        ts = nr_row.get('_t_start')
        conn = _conn_of(ts) if ts is not None else None
        cand = []
        if conn is not None:
            cand = [r for r in lte_endc if r.get('_t_start') is not None
                    and conn[0] <= r['_t_start'] <= conn[1]]
        if not cand:
            # Fallback: any LTE EN-DC at/before this NR
            cand = [r for r in lte_endc if r.get('_t_start') is not None
                    and ts is not None and r['_t_start'] <= ts]
        if cand:
            # LAST LTE PCell in the connection = max t_start
            nr_row['PCell_Order'] = max(cand, key=lambda r: r['_t_start'])['PCell_Order']
        else:
            prev = [r for r in anchors if r.get('_t_start') is not None and ts is not None
                    and r['_t_start'] <= ts]
            nr_row['PCell_Order'] = (max(prev, key=lambda r: r['_t_start'])['PCell_Order']
                                     if prev else 1)

    # Final row order: by PCell_Order, then anchor(0) before EN-DC-NR(1),
    # then by t_start (keeps EN-DC NR right after their LTE PCells).
    def _sort_key(r):
        return (r.get('PCell_Order', 0), 1 if _is_endc_nr(r) else 0,
                r.get('_t_start') is None, r.get('_t_start'))
    rows.sort(key=_sort_key)
    return rows


# Column order for RCA_Aggr_Metrics_PCell.csv
PCELL_SEG_COLUMNS = [
    'Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
    'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
    'Connection_Type', 'Anchor_Access', 'LTE_Aggregation_Window_s', 'NR_Aggregation_Window_s',
    'Aggregation_Window_Extension',
    'PCell_Order',
    'LTE_PCell_ECI', 'LTE_PCell_EARFCN', 'LTE_PCell_PCI',
    'LTE_PCell_Serv_Time', 'LTE_PCell_Perc_Time_Total', 'LTE_PCell_Perc_Time_Aggr_Window',
    'Aggregation_Window_LTE',
    'LTE_Avg_PCell_RSRP', 'LTE_Avg_PCell_RSRQ', 'LTE_Avg_PCell_SINR', 'LTE_Avg_PCell_TxPower_dBm',
    'LTE_RRC_Reest_Count',
    'LTE_Avg_PCell_PUSCH_MCS', 'LTE_Avg_PCell_PUSCH_QPSKRate', 'LTE_Avg_PCell_PUSCH_RBs',
    'LTE_Avg_PCell_PDSCH_BLER', 'LTE_Avg_PCell_PDSCH_MCS', 'LTE_Avg_PCell_PDSCH_QPSKRate',
    'LTE_Avg_PCell_PDSCH_CQI', 'LTE_Avg_PCell_PDSCH_RBs',
    'NR_PCell_NCI', 'NR_PCell_NRARFCN', 'NR_PCell_PCI',
    'NR_PCell_Serv_Time', 'NR_PCell_Perc_Time_Total', 'NR_PCell_Perc_Time_Aggr_Window',
    'Aggregation_Window_NR',
    'NR_Avg_PCell_RSRP', 'NR_Avg_PCell_RSRQ', 'NR_Avg_PCell_SINR', 'NR_Avg_PCell_TxPower_dBm',
    'NR_RRC_Reest_Count',
    'NR_Avg_PCell_PUSCH_MCS', 'NR_Avg_PCell_PUSCH_RBs',
    'NR_Avg_PCell_PDSCH_BLER', 'NR_Avg_PCell_PDSCH_MCS', 'NR_Avg_PCell_PDSCH_RBs',
]


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run_aggregation(consolidated_csv: str, config_path: str, output_dir: str = None) -> dict:
    """Run aggregation, produce 6 output files."""
    config = load_config(config_path)
    fallback_win_s = float(config.get('General', {}).get('Fallback_Parse_Window_s', 5) or 5)

    log.info(f"Reading: {consolidated_csv}")
    df = pd.read_csv(consolidated_csv, low_memory=False)
    log.info(f"  Shape: {df.shape}")

    groups = df.groupby(['JoinID', 'UE'])
    log.info(f"  Unique (JoinID, UE) pairs: {len(groups)}")

    # Collect results for each output file
    agg_rows = []          # Aggregate.csv
    rca_rows = []          # RCA_Summary.csv (pre-RCA, metrics only)
    lte_scell_rows = []    # LTE_SCell_Aggregation.csv
    lte_ncell_rows = []    # LTE_NCell_Aggregation.csv
    nr_scell_rows = []     # NR_SCell_Aggregation.csv
    nr_ncell_rows = []     # NR_NCell_Aggregation.csv
    nr_lncell_rows = []    # NR_LNCell_Aggregation.csv
    pcell_seg_rows = []    # RCA_Aggr_Metrics_PCell.csv (per-PCell-segment)

    for (join_id, ue), call_data in groups:
        call_end_str = call_data['Call_End_Time'].iloc[0]
        call_end_time = pd.to_datetime(call_end_str)
        call_start_str = call_data['Call_Start_Time'].iloc[0] if 'Call_Start_Time' in call_data.columns else None
        call_start_time = pd.to_datetime(call_start_str) if call_start_str is not None else None
        source_file = call_data['Source_File_Name'].iloc[0]
        campaign = call_data['Campaign'].iloc[0] if 'Campaign' in call_data.columns else None
        operator = call_data['Operator'].iloc[0] if 'Operator' in call_data.columns else None
        call_status = call_data['Call_Status'].iloc[0] if 'Call_Status' in call_data.columns else None
        session_type = call_data['Session_Type'].iloc[0] if 'Session_Type' in call_data.columns else None
        session_name = call_data['Session_Name'].iloc[0] if 'Session_Name' in call_data.columns else None
        session_duration = call_data['Session_Duration'].iloc[0] if 'Session_Duration' in call_data.columns else None

        log.info(f"  {join_id[:30]}... UE={ue}, End={call_end_time}")

        # Aggregation window extension flag (set by pipeline when the standard
        # window had no PCell metrics and the window was widened).
        awe = ''
        if 'Aggregation_Window_Extension' in call_data.columns:
            vals = call_data['Aggregation_Window_Extension'].dropna().astype(str)
            if (vals.str.upper() == 'YES').any():
                awe = 'YES'
        extend_s = fallback_win_s if awe == 'YES' else None

        # --- Start/End coordinates for RCA_Summary ---
        # Voice (UE A/B): Start/End come from the CDR (CDR_Start_*/CDR_End_*).
        # Data: Start from CDR (Test_Start_* carried as CDR_Start_*), End from the
        #       last (max EventFullDate) non-null GPS sample in the Consolidated.
        def _first_non_null(colname):
            if colname in call_data.columns:
                s = call_data[colname].dropna()
                if not s.empty:
                    return s.iloc[0]
            return None
        start_lat = _first_non_null('CDR_Start_Latitude')
        start_lon = _first_non_null('CDR_Start_Longitude')
        end_lat = _first_non_null('CDR_End_Latitude')
        end_lon = _first_non_null('CDR_End_Longitude')
        if str(ue) == 'Data':
            # End = last non-null GPS by max EventFullDate
            if {'EventFullDate', 'Latitude', 'Longitude'}.issubset(call_data.columns):
                g = call_data.copy()
                g['_ts'] = pd.to_datetime(g['EventFullDate'], errors='coerce')
                g = g[g['_ts'].notna() & g['Latitude'].notna() & g['Longitude'].notna()]
                if not g.empty:
                    g = g.sort_values('_ts')
                    end_lat = g['Latitude'].iloc[-1]
                    end_lon = g['Longitude'].iloc[-1]

        agg = aggregate_call(call_data, call_end_time, config,
                             session_duration=session_duration,
                             call_start_time=call_start_time,
                             extend_window_s=extend_s)

        common = {
            'JoinID': join_id, 'UE': ue, 'Source_File_Name': source_file,
        }

        # Per-PCell-segment aggregation (RCA_Aggr_Metrics_PCell.csv)
        seg_common = {
            'Campaign': campaign, 'Operator': operator, 'Session_Type': session_type,
            'Session_Name': session_name, 'Call_Status': call_status,
            'JoinID': join_id, 'UE': ue, 'Source_File_Name': source_file,
            'Session_Duration': session_duration,
        }
        pcell_segs = aggregate_pcell_segments(
            call_data, seg_common, agg, call_start_time, agg.get('LTE_Window_End'),
            agg.get('LTE_Window_Start'), agg.get('NR_Window_Start'))
        if not pcell_segs:
            # No PCell (or GSM/UMTS) segments were found for this (JoinID, UE),
            # e.g. a Data session / call with no radio measurements. Still emit a
            # single placeholder row so this (JoinID, UE) appears in
            # RCA_Aggr_Metrics_PCell.csv (aggregated PCell metric cells stay empty),
            # keeping it consistent with RCA_Summary.csv.
            pcell_segs = [{
                'Campaign': campaign, 'Operator': operator,
                'Session_Type': session_type, 'Session_Name': session_name,
                'Call_Status': call_status,
                'JoinID': join_id, 'UE': ue, 'Source_File_Name': source_file,
                'Session_Duration': session_duration,
                'Connection_Type': agg.get('Connection_Type'),
                'Anchor_Access': agg.get('Anchor_Access'),
                'LTE_Aggregation_Window_s': agg.get('LTE_Aggregation_Window_s'),
                'NR_Aggregation_Window_s': agg.get('NR_Aggregation_Window_s'),
                'PCell_Order': 1,
            }]
        # Tag every PCell segment row of this (JoinID, UE) with the extension flag
        for _seg in pcell_segs:
            _seg['Aggregation_Window_Extension'] = awe
        pcell_seg_rows.extend(pcell_segs)

        # 1. Aggregate.csv row
        agg_rows.append({
            **common,
            'Window_Start': agg['LTE_Window_Start'],
            'Window_End': agg['LTE_Window_End'],
        })

        # 2. RCA_Summary row (PCell metrics, no rounding!)
        rca_rows.append({
            'Campaign': campaign, 'Operator': operator,
            'Session_Type': session_type, 'Session_Name': session_name,
            'Call_Status': call_status,
            **common,
            'Start_Latitude': start_lat, 'Start_Longitude': start_lon,
            'End_Latitude': end_lat, 'End_Longitude': end_lon,
            'Session_Duration': session_duration,
            'Connection_Type': agg['Connection_Type'],
            'Anchor_Access': agg['Anchor_Access'],
            'LTE_Aggregation_Window_s': agg['LTE_Aggregation_Window_s'],
            'NR_Aggregation_Window_s': agg['NR_Aggregation_Window_s'],
            'Aggregation_Window_Extension': awe,
            'LTE_PCell_ECI': agg.get('LTE_PCell_ECI'),
            'LTE_PCell_EARFCN': agg.get('LTE_PCell_EARFCN'),
            'LTE_PCell_PCI': agg.get('LTE_PCell_PCI'),
            'LTE_Avg_PCell_RSRP': agg.get('LTE_PCell_RSRP'),
            'LTE_Avg_PCell_RSRQ': agg.get('LTE_PCell_RSRQ'),
            'LTE_Avg_PCell_SINR': agg.get('LTE_PCell_SINR'),
            'LTE_Avg_PCell_TxPower_dBm': agg.get('LTE_PCell_UE_Tx_Power'),
            'LTE_RRC_Reest_Count': agg.get('LTE_Reestablishment_Count', 0),
            'LTE_Avg_PCell_PUSCH_MCS': agg.get('LTE_PCell_PUSCH_MCS'),
            'LTE_Avg_PCell_PUSCH_QPSKRate': agg.get('LTE_PCell_PUSCH_QPSKRate'),
            'LTE_Avg_PCell_PUSCH_RBs': agg.get('LTE_PCell_PUSCH_RBs'),
            'LTE_Avg_PCell_PDSCH_BLER': agg.get('LTE_PCell_PDSCH_BLER'),
            'LTE_Avg_PCell_PDSCH_MCS': agg.get('LTE_PCell_PDSCH_MCS'),
            'LTE_Avg_PCell_PDSCH_QPSKRate': agg.get('LTE_PCell_PDSCH_QPSKRate'),
            'LTE_Avg_PCell_PDSCH_CQI': agg.get('LTE_PCell_PDSCH_CQI'),
            'LTE_Avg_PCell_PDSCH_RBs': agg.get('LTE_PCell_PDSCH_RBs'),
            'NR_PCell_NCI': agg.get('NR_PCell_NCI'),
            'NR_PCell_NRARFCN': agg.get('NR_PCell_NRARFCN'),
            'NR_PCell_PCI': agg.get('NR_PCell_PCI'),
            'NR_Avg_PCell_RSRP': agg.get('NR_PCell_RSRP'),
            'NR_Avg_PCell_RSRQ': agg.get('NR_PCell_RSRQ'),
            'NR_Avg_PCell_SINR': agg.get('NR_PCell_SINR'),
            'NR_Avg_PCell_TxPower_dBm': agg.get('NR_PCell_UE_Tx_Power'),
            'NR_RRC_Reest_Count': agg.get('NR_Reestablishment_Count', 0),
            'NR_Avg_PCell_PUSCH_MCS': agg.get('NR_PCell_PUSCH_MCS'),
            'NR_Avg_PCell_PUSCH_RBs': agg.get('NR_PCell_PUSCH_RBs'),
            'NR_Avg_PCell_PDSCH_BLER': agg.get('NR_PCell_PDSCH_BLER'),
            'NR_Avg_PCell_PDSCH_MCS': agg.get('NR_PCell_PDSCH_MCS'),
            'NR_Avg_PCell_PDSCH_RBs': agg.get('NR_PCell_PDSCH_RBs'),
        })

        log.info(f"    Anchor={agg['Anchor_Access']}, ConnType={agg['Connection_Type']}, "
                 f"LTE RSRP={agg.get('LTE_PCell_RSRP')}, NR RSRP={agg.get('NR_PCell_RSRP')}")

        # 3. LTE SCell rows
        for sc in agg.get('LTE_SCells', []):
            lte_scell_rows.append({
                **common,
                'SCell_EARFCN': sc['EARFCN'], 'SCell_PCI': sc['PCI'],
                'SCell_Avg_RSRP': sc['Avg_RSRP'],
                'SCell_Avg_RSRQ': sc.get('Avg_RSRQ'),
                'SCell_Avg_SINR': sc.get('Avg_SINR'),
            })

        # 4. LTE NCell rows
        for nc in agg.get('LTE_NCells', []):
            lte_ncell_rows.append({
                **common,
                'NCell_EARFCN': nc['EARFCN'], 'NCell_PCI': nc['PCI'],
                'NCell_Avg_RSRP': nc['Avg_RSRP'],
                'NCell_Avg_RSRQ': nc.get('Avg_RSRQ'),
            })

        # 5. NR SCell rows
        for sc in agg.get('NR_SCells', []):
            nr_scell_rows.append({
                **common,
                'SCell_NRARFCN': sc['NRARFCN'], 'SCell_PCI': sc['PCI'],
                'SCell_Avg_RSRP': sc['Avg_RSRP'],
                'SCell_Avg_RSRQ': sc.get('Avg_RSRQ'),
                'SCell_Avg_SINR': sc.get('Avg_SINR'),
            })

        # 6. NR NCell rows
        for nc in agg.get('NR_NCells', []):
            nr_ncell_rows.append({
                **common,
                'NCell_NRARFCN': nc['NRARFCN'], 'NCell_PCI': nc['PCI'],
                'NCell_Avg_RSRP': nc['Avg_RSRP'],
                'NCell_Avg_RSRQ': nc.get('Avg_RSRQ'),
            })

        # 7. NR LNCell rows
        for lnc in agg.get('NR_LNCells', []):
            nr_lncell_rows.append({
                **common,
                'LNCell_EARFCN': lnc['EARFCN'], 'LNCell_PCI': lnc['PCI'],
                'LNCell_Avg_RSRP': lnc['Avg_RSRP'],
            })

    # Export all files
    if output_dir is None:
        output_dir = os.path.dirname(consolidated_csv)
    os.makedirs(output_dir, exist_ok=True)

    files = {}
    def _export(name, rows, cols=None):
        path = os.path.join(output_dir, name)
        d = pd.DataFrame(rows)
        if cols:
            if d.empty:
                d = pd.DataFrame(columns=cols)
            else:
                for c in cols:
                    if c not in d.columns:
                        d[c] = None
                d = d[cols]
        d.to_csv(path, index=False)
        log.info(f"  {name}: {len(d)} rows")
        files[name] = path
        return d

    # Remove old files to avoid confusion
    old_files = [
        'LTE_SCell_Aggregation.csv', 'LTE_NCell_Aggregation.csv',
        'NR_SCell_Aggregation.csv', 'NR_NCell_Aggregation.csv',
        'NR_LNCell_Aggregation.csv', 'Aggregated_Metrics.csv',
        'Voice_Aggr_Metrics_LTE_SCell.csv', 'Voice_Aggr_Metrics_LTE_NCell.csv',
        'Voice_Aggr_Metrics_NR_SCell.csv', 'Voice_Aggr_Metrics_NR_NCell.csv',
        'Voice_Aggr_Metrics_NR_LNCell.csv',
    ]
    for old in old_files:
        old_path = os.path.join(output_dir, old)
        if os.path.exists(old_path):
            os.remove(old_path)
            log.info(f"  Removed old file: {old}")

    _export('Aggregate.csv', agg_rows,
            ['JoinID', 'UE', 'Source_File_Name', 'Window_Start', 'Window_End'])

    # NOTE: RCA_Summary.csv is exported LAST (after cell files) so we can
    # aggregate the HO counters computed in the cell files into it.

    # Build PCell lookup for enrichment (keyed by JoinID+UE)
    pcell_lookup = {}
    for row in rca_rows:
        key = (row['JoinID'], row.get('UE'))
        pcell_lookup[key] = row

    # Helper: get CDR + PCell fields from lookup
    def _pcell_ctx(key, pc):
        """Common CDR metadata + PCell context fields."""
        return {
            'Campaign': pc.get('Campaign'),
            'Operator': pc.get('Operator'),
            'Session_Type': pc.get('Session_Type'),
            'Session_Name': pc.get('Session_Name'),
            'Call_Status': pc.get('Call_Status'),
            'Session_Duration': pc.get('Session_Duration'),
        }

    def _safe_diff(a, b):
        """Compute a - b, return None if either is None/NaN."""
        if a is None or b is None:
            return None
        try:
            fa, fb = float(a), float(b)
            if pd.isna(fa) or pd.isna(fb):
                return None
            return fa - fb
        except (ValueError, TypeError):
            return None

    def _freq_neighbor_type(pcell_freq, cell_freq):
        """INTRA if same frequency, INTER if different."""
        if pcell_freq is None or cell_freq is None:
            return None
        try:
            return 'INTRA' if float(pcell_freq) == float(cell_freq) else 'INTER'
        except (ValueError, TypeError):
            return None

    def _num(v):
        """Coerce to float or None."""
        if v is None:
            return None
        try:
            f = float(v)
            return None if pd.isna(f) else f
        except (ValueError, TypeError):
            return None

    # Threshold values from config
    lte_rsrp_low = _num(config['LTE'].get('RSRP_Low_dBm'))
    lte_sinr_low = _num(config['LTE'].get('SINR_Low_dB'))
    lte_intra_thr = _num(config['LTE'].get('Missing_Or_Late_INTRA_HO_Thr_dB'))
    lte_inter_thr = _num(config['LTE'].get('Missing_Or_Late_INTER_HO_Thr_dB'))
    nr_rsrp_low = _num(config['NR'].get('RSRP_Low_dBm'))
    nr_sinr_low = _num(config['NR'].get('SINR_Low_dB'))
    nr_intra_thr = _num(config['NR'].get('Missing_Or_Late_INTRA_HO_Thr_dB'))
    nr_inter_thr = _num(config['NR'].get('Missing_Or_Late_INTER_HO_Thr_dB'))
    nr_irat_thr = _num(config['NR'].get('Missing_Or_Late_IRAT_HO_Thr_dB'))

    def _flag_intra(pcell_rsrp, pcell_sinr, ntype, rsrp_diff, rsrp_low, sinr_low, thr):
        """INTRA HO flag: (RSRP<low OR (RSRP>=low AND SINR<low)) AND INTRA AND diff>thr."""
        pr, ps, rd = _num(pcell_rsrp), _num(pcell_sinr), _num(rsrp_diff)
        if pr is None or rd is None or rsrp_low is None or thr is None:
            return None
        cond1 = (pr < rsrp_low) or (pr >= rsrp_low and ps is not None and sinr_low is not None and ps < sinr_low)
        cond2 = (ntype == 'INTRA')
        cond3 = (rd > thr)
        return 1 if (cond1 and cond2 and cond3) else None

    def _flag_inter(pcell_rsrp, ntype, rsrp_diff, rsrp_low, thr):
        """INTER HO flag: RSRP<low AND INTER AND diff>thr."""
        pr, rd = _num(pcell_rsrp), _num(rsrp_diff)
        if pr is None or rd is None or rsrp_low is None or thr is None:
            return None
        return 1 if (pr < rsrp_low and ntype == 'INTER' and rd > thr) else None

    def _flag_irat(pcell_rsrp, rsrp_diff, rsrp_low, thr):
        """IRAT HO flag: NR RSRP<low AND diff>thr."""
        pr, rd = _num(pcell_rsrp), _num(rsrp_diff)
        if pr is None or rd is None or rsrp_low is None or thr is None:
            return None
        return 1 if (pr < rsrp_low and rd > thr) else None

    # --- LTE SCell (enriched) ---
    lte_scell_enriched = []
    for sc in lte_scell_rows:
        key = (sc['JoinID'], sc['UE'])
        pc = pcell_lookup.get(key, {})
        pcell_earfcn = pc.get('LTE_PCell_EARFCN')
        pcell_rsrp = pc.get('LTE_Avg_PCell_RSRP')
        pcell_sinr = pc.get('LTE_Avg_PCell_SINR')
        ntype = _freq_neighbor_type(pcell_earfcn, sc.get('SCell_EARFCN'))
        rsrp_diff = _safe_diff(sc.get('SCell_Avg_RSRP'), pcell_rsrp)
        lte_scell_enriched.append({
            **_pcell_ctx(key, pc),
            **sc,
            'Connection_Type': pc.get('Connection_Type'),
            'Anchor_Access': pc.get('Anchor_Access'),
            'LTE_Aggregation_Window_s': pc.get('LTE_Aggregation_Window_s'),
            'LTE_PCell_EARFCN': pcell_earfcn,
            'LTE_PCell_PCI': pc.get('LTE_PCell_PCI'),
            'LTE_Avg_PCell_RSRP': pcell_rsrp,
            'LTE_Avg_PCell_RSRQ': pc.get('LTE_Avg_PCell_RSRQ'),
            'LTE_Avg_PCell_SINR': pcell_sinr,
            'LTE-LTE_Neighbor_Type': ntype,
            'SCell_Avg_RSRQ': sc.get('SCell_Avg_RSRQ'),
            'LTE_SCell-PCell_RSRP_Difference': rsrp_diff,
            'COUNT_LTE_MISS_OR_LATE_INTER_HO': _flag_inter(
                pcell_rsrp, ntype, rsrp_diff, lte_rsrp_low, lte_inter_thr),
        })
    _export('RCA_Aggr_Metrics_LTE_SCell.csv', lte_scell_enriched,
            ['Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
             'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
             'Connection_Type', 'Anchor_Access', 'LTE_Aggregation_Window_s',
             'LTE_PCell_EARFCN', 'LTE_PCell_PCI', 'LTE_Avg_PCell_RSRP', 'LTE_Avg_PCell_RSRQ',
             'LTE_Avg_PCell_SINR',
             'LTE-LTE_Neighbor_Type',
             'SCell_EARFCN', 'SCell_PCI', 'SCell_Avg_RSRP', 'SCell_Avg_RSRQ', 'SCell_Avg_SINR',
             'LTE_SCell-PCell_RSRP_Difference',
             'COUNT_LTE_MISS_OR_LATE_INTER_HO'])

    # --- LTE NCell (enriched) ---
    lte_ncell_enriched = []
    for nc in lte_ncell_rows:
        key = (nc['JoinID'], nc['UE'])
        pc = pcell_lookup.get(key, {})
        pcell_earfcn = pc.get('LTE_PCell_EARFCN')
        pcell_rsrp = pc.get('LTE_Avg_PCell_RSRP')
        pcell_sinr = pc.get('LTE_Avg_PCell_SINR')
        ntype = _freq_neighbor_type(pcell_earfcn, nc.get('NCell_EARFCN'))
        rsrp_diff = _safe_diff(nc.get('NCell_Avg_RSRP'), pcell_rsrp)
        lte_ncell_enriched.append({
            **_pcell_ctx(key, pc),
            **nc,
            'Connection_Type': pc.get('Connection_Type'),
            'Anchor_Access': pc.get('Anchor_Access'),
            'LTE_Aggregation_Window_s': pc.get('LTE_Aggregation_Window_s'),
            'LTE_PCell_EARFCN': pcell_earfcn,
            'LTE_PCell_PCI': pc.get('LTE_PCell_PCI'),
            'LTE_Avg_PCell_RSRP': pcell_rsrp,
            'LTE_Avg_PCell_RSRQ': pc.get('LTE_Avg_PCell_RSRQ'),
            'LTE_Avg_PCell_SINR': pcell_sinr,
            'LTE-LTE_Neighbor_Type': ntype,
            'NCell_Avg_RSRQ': nc.get('NCell_Avg_RSRQ'),
            'LTE_NCell-PCell_RSRP_Difference': rsrp_diff,
            'COUNT_LTE_MISS_OR_LATE_INTRA_HO': _flag_intra(
                pcell_rsrp, pcell_sinr, ntype, rsrp_diff,
                lte_rsrp_low, lte_sinr_low, lte_intra_thr),
            'COUNT_LTE_MISS_OR_LATE_INTER_HO': _flag_inter(
                pcell_rsrp, ntype, rsrp_diff, lte_rsrp_low, lte_inter_thr),
        })
    _export('RCA_Aggr_Metrics_LTE_NCell.csv', lte_ncell_enriched,
            ['Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
             'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
             'Connection_Type', 'Anchor_Access', 'LTE_Aggregation_Window_s',
             'LTE_PCell_EARFCN', 'LTE_PCell_PCI', 'LTE_Avg_PCell_RSRP', 'LTE_Avg_PCell_RSRQ',
             'LTE_Avg_PCell_SINR',
             'LTE-LTE_Neighbor_Type',
             'NCell_EARFCN', 'NCell_PCI', 'NCell_Avg_RSRP', 'NCell_Avg_RSRQ',
             'LTE_NCell-PCell_RSRP_Difference',
             'COUNT_LTE_MISS_OR_LATE_INTRA_HO', 'COUNT_LTE_MISS_OR_LATE_INTER_HO'])

    # --- NR SCell (enriched) ---
    nr_scell_enriched = []
    for sc in nr_scell_rows:
        key = (sc['JoinID'], sc['UE'])
        pc = pcell_lookup.get(key, {})
        pcell_nrarfcn = pc.get('NR_PCell_NRARFCN')
        pcell_rsrp = pc.get('NR_Avg_PCell_RSRP')
        ntype = _freq_neighbor_type(pcell_nrarfcn, sc.get('SCell_NRARFCN'))
        rsrp_diff = _safe_diff(sc.get('SCell_Avg_RSRP'), pcell_rsrp)
        nr_scell_enriched.append({
            **_pcell_ctx(key, pc),
            **sc,
            'Connection_Type': pc.get('Connection_Type'),
            'Anchor_Access': pc.get('Anchor_Access'),
            'NR_Aggregation_Window_s': pc.get('NR_Aggregation_Window_s'),
            'NR_PCell_NRARFCN': pcell_nrarfcn,
            'NR_PCell_PCI': pc.get('NR_PCell_PCI'),
            'NR_Avg_PCell_RSRP': pcell_rsrp,
            'NR_Avg_PCell_RSRQ': pc.get('NR_Avg_PCell_RSRQ'),
            'NR_Avg_PCell_SINR': pc.get('NR_Avg_PCell_SINR'),
            'NR-NR_Neighbor_Type': ntype,
            'SCell_Avg_RSRQ': sc.get('SCell_Avg_RSRQ'),
            'NR_SCell-PCell_RSRP_Difference': rsrp_diff,
            'COUNT_NR_MISS_OR_LATE_INTER_HO': _flag_inter(
                pcell_rsrp, ntype, rsrp_diff, nr_rsrp_low, nr_inter_thr),
        })
    _export('RCA_Aggr_Metrics_NR_SCell.csv', nr_scell_enriched,
            ['Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
             'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
             'Connection_Type', 'Anchor_Access', 'NR_Aggregation_Window_s',
             'NR_PCell_NRARFCN', 'NR_PCell_PCI', 'NR_Avg_PCell_RSRP', 'NR_Avg_PCell_RSRQ',
             'NR_Avg_PCell_SINR',
             'NR-NR_Neighbor_Type',
             'SCell_NRARFCN', 'SCell_PCI', 'SCell_Avg_RSRP', 'SCell_Avg_RSRQ', 'SCell_Avg_SINR',
             'NR_SCell-PCell_RSRP_Difference',
             'COUNT_NR_MISS_OR_LATE_INTER_HO'])

    # --- NR NCell (enriched) ---
    nr_ncell_enriched = []
    for nc in nr_ncell_rows:
        key = (nc['JoinID'], nc['UE'])
        pc = pcell_lookup.get(key, {})
        pcell_nrarfcn = pc.get('NR_PCell_NRARFCN')
        pcell_rsrp = pc.get('NR_Avg_PCell_RSRP')
        pcell_sinr = pc.get('NR_Avg_PCell_SINR')
        ntype = _freq_neighbor_type(pcell_nrarfcn, nc.get('NCell_NRARFCN'))
        rsrp_diff = _safe_diff(nc.get('NCell_Avg_RSRP'), pcell_rsrp)
        nr_ncell_enriched.append({
            **_pcell_ctx(key, pc),
            **nc,
            'Connection_Type': pc.get('Connection_Type'),
            'Anchor_Access': pc.get('Anchor_Access'),
            'NR_Aggregation_Window_s': pc.get('NR_Aggregation_Window_s'),
            'NR_PCell_NRARFCN': pcell_nrarfcn,
            'NR_PCell_PCI': pc.get('NR_PCell_PCI'),
            'NR_Avg_PCell_RSRP': pcell_rsrp,
            'NR_Avg_PCell_RSRQ': pc.get('NR_Avg_PCell_RSRQ'),
            'NR_Avg_PCell_SINR': pcell_sinr,
            'NR-NR_Neighbor_Type': ntype,
            'NCell_Avg_RSRQ': nc.get('NCell_Avg_RSRQ'),
            'NR_NCell-PCell_RSRP_Difference': rsrp_diff,
            'COUNT_NR_MISS_OR_LATE_INTRA_HO': _flag_intra(
                pcell_rsrp, pcell_sinr, ntype, rsrp_diff,
                nr_rsrp_low, nr_sinr_low, nr_intra_thr),
            'COUNT_NR_MISS_OR_LATE_INTER_HO': _flag_inter(
                pcell_rsrp, ntype, rsrp_diff, nr_rsrp_low, nr_inter_thr),
        })
    _export('RCA_Aggr_Metrics_NR_NCell.csv', nr_ncell_enriched,
            ['Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
             'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
             'Connection_Type', 'Anchor_Access', 'NR_Aggregation_Window_s',
             'NR_PCell_NRARFCN', 'NR_PCell_PCI', 'NR_Avg_PCell_RSRP', 'NR_Avg_PCell_RSRQ',
             'NR_Avg_PCell_SINR',
             'NR-NR_Neighbor_Type',
             'NCell_NRARFCN', 'NCell_PCI', 'NCell_Avg_RSRP', 'NCell_Avg_RSRQ',
             'NR_NCell-PCell_RSRP_Difference',
             'COUNT_NR_MISS_OR_LATE_INTRA_HO', 'COUNT_NR_MISS_OR_LATE_INTER_HO'])

    # --- NR LNCell (enriched) ---
    nr_lncell_enriched = []
    for lnc in nr_lncell_rows:
        key = (lnc['JoinID'], lnc['UE'])
        pc = pcell_lookup.get(key, {})
        pcell_nrarfcn = pc.get('NR_PCell_NRARFCN')
        pcell_pci = pc.get('NR_PCell_PCI')
        # Only include rows where NR PCell NRARFCN AND PCI are both present
        if pcell_nrarfcn is None or pcell_pci is None:
            continue
        try:
            if pd.isna(pcell_nrarfcn) or pd.isna(pcell_pci):
                continue
        except (TypeError, ValueError):
            pass
        pcell_rsrp = pc.get('NR_Avg_PCell_RSRP')
        rsrp_diff = _safe_diff(lnc.get('LNCell_Avg_RSRP'), pcell_rsrp)
        nr_lncell_enriched.append({
            **_pcell_ctx(key, pc),
            **lnc,
            'Connection_Type': pc.get('Connection_Type'),
            'Anchor_Access': pc.get('Anchor_Access'),
            'NR_Aggregation_Window_s': pc.get('NR_Aggregation_Window_s'),
            'NR_PCell_NRARFCN': pcell_nrarfcn,
            'NR_PCell_PCI': pcell_pci,
            'NR_Avg_PCell_RSRP': pcell_rsrp,
            'NR_Avg_PCell_RSRQ': pc.get('NR_Avg_PCell_RSRQ'),
            'NR_Avg_PCell_SINR': pc.get('NR_Avg_PCell_SINR'),
            'NR-LTE_Neighbor_Type': 'IRAT',
            'NR_LNCell-PCell_RSRP_Difference': rsrp_diff,
            'COUNT_NRLTE_MISS_OR_LATE_IRAT_HO': _flag_irat(
                pcell_rsrp, rsrp_diff, nr_rsrp_low, nr_irat_thr),
        })
    _export('RCA_Aggr_Metrics_NR_LNCell.csv', nr_lncell_enriched,
            ['Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
             'JoinID', 'UE', 'Source_File_Name', 'Session_Duration',
             'Connection_Type', 'Anchor_Access', 'NR_Aggregation_Window_s',
             'NR_PCell_NRARFCN', 'NR_PCell_PCI', 'NR_Avg_PCell_RSRP', 'NR_Avg_PCell_RSRQ',
             'NR_Avg_PCell_SINR',
             'NR-LTE_Neighbor_Type',
             'LNCell_EARFCN', 'LNCell_PCI', 'LNCell_Avg_RSRP',
             'NR_LNCell-PCell_RSRP_Difference',
             'COUNT_NRLTE_MISS_OR_LATE_IRAT_HO'])

    # --- Export per-PCell-segment metrics ---
    _export('RCA_Aggr_Metrics_PCell.csv', pcell_seg_rows, PCELL_SEG_COLUMNS)

    # --- Aggregate HO counters into RCA_Summary (summed per JoinID AND UE) ---
    def _sum_counter(rows, counter_col):
        """Sum a counter column grouped by (JoinID, UE) (treat None as 0)."""
        totals = {}
        for row in rows:
            key = (row.get('JoinID'), row.get('UE'))
            val = row.get(counter_col)
            if val is not None:
                try:
                    totals[key] = totals.get(key, 0) + int(val)
                except (ValueError, TypeError):
                    pass
        return totals

    lte_intra_tot = _sum_counter(lte_ncell_enriched, 'COUNT_LTE_MISS_OR_LATE_INTRA_HO')
    lte_inter_tot = _sum_counter(lte_ncell_enriched, 'COUNT_LTE_MISS_OR_LATE_INTER_HO')
    for key, v in _sum_counter(lte_scell_enriched, 'COUNT_LTE_MISS_OR_LATE_INTER_HO').items():
        lte_inter_tot[key] = lte_inter_tot.get(key, 0) + v
    nr_intra_tot = _sum_counter(nr_ncell_enriched, 'COUNT_NR_MISS_OR_LATE_INTRA_HO')
    nr_inter_tot = _sum_counter(nr_ncell_enriched, 'COUNT_NR_MISS_OR_LATE_INTER_HO')
    for key, v in _sum_counter(nr_scell_enriched, 'COUNT_NR_MISS_OR_LATE_INTER_HO').items():
        nr_inter_tot[key] = nr_inter_tot.get(key, 0) + v
    nrlte_irat_tot = _sum_counter(nr_lncell_enriched, 'COUNT_NRLTE_MISS_OR_LATE_IRAT_HO')

    # Attach summed counters to each RCA_Summary row, keyed by (JoinID, UE)
    for row in rca_rows:
        key = (row['JoinID'], row.get('UE'))
        row['COUNT_LTE_MISS_OR_LATE_INTRA_HO'] = lte_intra_tot.get(key, 0)
        row['COUNT_LTE_MISS_OR_LATE_INTER_HO'] = lte_inter_tot.get(key, 0)
        row['COUNT_NR_MISS_OR_LATE_INTRA_HO'] = nr_intra_tot.get(key, 0)
        row['COUNT_NR_MISS_OR_LATE_INTER_HO'] = nr_inter_tot.get(key, 0)
        row['COUNT_NRLTE_MISS_OR_LATE_IRAT_HO'] = nrlte_irat_tot.get(key, 0)

    # Reorder RCA_Summary columns:
    #  - LTE counters right after LTE_RRC_Reest_Count (before LTE_Avg_PCell_PUSCH_MCS)
    #  - NR counters right after NR_RRC_Reest_Count (before NR_Avg_PCell_PUSCH_MCS)
    rca_df = pd.DataFrame(rca_rows)
    lte_counter_cols = ['COUNT_LTE_MISS_OR_LATE_INTRA_HO', 'COUNT_LTE_MISS_OR_LATE_INTER_HO']
    nr_counter_cols = ['COUNT_NR_MISS_OR_LATE_INTRA_HO', 'COUNT_NR_MISS_OR_LATE_INTER_HO',
                       'COUNT_NRLTE_MISS_OR_LATE_IRAT_HO']
    all_counter_cols = lte_counter_cols + nr_counter_cols
    if not rca_df.empty:
        cols = [c for c in rca_df.columns if c not in all_counter_cols]
        # Insert NR counters first (after NR_RRC_Reest_Count)
        if 'NR_RRC_Reest_Count' in cols:
            at = cols.index('NR_RRC_Reest_Count') + 1
            for i, cc in enumerate(nr_counter_cols):
                cols.insert(at + i, cc)
        else:
            cols += nr_counter_cols
        # Insert LTE counters (after LTE_RRC_Reest_Count)
        if 'LTE_RRC_Reest_Count' in cols:
            at = cols.index('LTE_RRC_Reest_Count') + 1
            for i, cc in enumerate(lte_counter_cols):
                cols.insert(at + i, cc)
        else:
            cols += lte_counter_cols
        rca_df = rca_df[cols]
    rca_path = os.path.join(output_dir, 'RCA_Summary.csv')
    rca_df.to_csv(rca_path, index=False)
    files['RCA_Summary.csv'] = rca_path
    log.info(f"  RCA_Summary.csv: {len(rca_df)} rows")

    log.info(f"\nAggregation complete: {len(rca_rows)} calls processed")

    # Auto-run RCA Engine so RCA_Category/Subcategory/Final/Evidence columns are
    # always (re)computed and never lost after an aggregation-only run.
    try:
        import radiologs_rca_engine
        log.info("Running RCA Engine to (re)compute RCA classification columns...")
        radiologs_rca_engine.run_rca_engine(output_dir, config_path)
    except Exception as e:
        log.warning(f"  RCA Engine auto-run failed: {e}")

    # Auto-run KMZ export so per-call / per-session KMZ files for Google Earth
    # are (re)generated from the Consolidated Dataset.
    try:
        import radiologs_rca_kmz_export
        log.info("Running KMZ export (Google Earth) ...")
        radiologs_rca_kmz_export.run_kmz_export(consolidated_csv, config_path, output_dir)
    except Exception as e:
        log.warning(f"  KMZ export auto-run failed: {e}")

    # Auto-run KMZ legends slide deck into the output folder.
    try:
        import radiologs_rca_kmz_legends
        log.info("Generating KMZ legends slide deck ...")
        radiologs_rca_kmz_legends.run_kmz_legends(consolidated_csv, config_path, output_dir)
    except Exception as e:
        log.warning(f"  KMZ legends auto-run failed: {e}")

    return {'rca_summary': rca_df, 'files': files, 'config': config}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='RCA Aggregation Module v2')
    parser.add_argument('--input', '-i', default=None)
    parser.add_argument('--config', '-c', default=None)
    parser.add_argument('--output-dir', '-d', default=None)
    parser.add_argument('--verbose', '-v', action='store_true')
    args = parser.parse_args()
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    input_path = args.input or os.path.join(base_dir, 'OUTPUT', 'Consolidated_Dataset.csv')
    config_path = args.config or os.path.join(base_dir, 'radiologs_rca_config.json')
    output_dir = args.output_dir or os.path.join(base_dir, 'OUTPUT')

    result = run_aggregation(input_path, config_path, output_dir)
    print(f"\nDone! Files exported to {output_dir}")
