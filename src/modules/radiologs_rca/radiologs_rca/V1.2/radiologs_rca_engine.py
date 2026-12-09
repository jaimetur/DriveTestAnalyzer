"""
RCA Automation — Phase 5: Rule-Based RCA Engine
=================================================
Applies RCA decision tree from Spec Section 4 to aggregated metrics.

Input:  RCA_Summary.csv + RCA_Aggr_Metrics_*.csv + radiologs_rca_config.json
Output: Updated RCA_Summary.csv with RCA_Category, RCA_Subcategory,
        Final_RCA_Category, Final_RCA_Subcategory, RCA_Evidence

Usage:
  python radiologs_rca_engine.py
  python radiologs_rca_engine.py --output-dir OUTPUT --config radiologs_rca_config.json
"""

import os
import json
import logging
import argparse

import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("radiologs_rca_engine")


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------

def load_config(config_path: str) -> dict:
    """Load RCA configuration parameters."""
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
            config[section][key] = val['value'] if isinstance(val, dict) and 'value' in val else val
    return config


# ---------------------------------------------------------------------------
# Priority mapping (Spec 4.5.1)
# ---------------------------------------------------------------------------

# Higher number = higher priority
RCA_PRIORITY = {
    'Poor Coverage LTE': 6,
    'Poor Coverage NR': 6,
    'Mobility Issue LTE': 5,
    'Mobility Issue NR': 5,
    'DL Interference LTE': 4,
    'DL Interference NR': 4,
    'UL Interference LTE': 3,
    'UL Interference NR': 3,
    'Other LTE': 2,
    'Other NR': 2,
    'Other GSM': 1,
    'Other UMTS': 1,
    'UNKNOWN': 0,
}

LTE_CATEGORIES = {'Poor Coverage LTE', 'Mobility Issue LTE', 'DL Interference LTE',
                   'UL Interference LTE', 'Other LTE'}
NR_CATEGORIES = {'Poor Coverage NR', 'Mobility Issue NR', 'DL Interference NR',
                  'UL Interference NR', 'Other NR'}


# ---------------------------------------------------------------------------
# Per-UE RCA Logic (Spec 4.2–4.4)
# ---------------------------------------------------------------------------

def classify_ue(row: pd.Series, lte_ncells: pd.DataFrame, lte_scells: pd.DataFrame,
                nr_ncells: pd.DataFrame, nr_lncells: pd.DataFrame, config: dict) -> dict:
    """
    Apply RCA decision tree for a single (JoinID, UE).
    Returns dict with RCA_Category, RCA_Subcategory, RCA_Evidence.
    """
    anchor = row.get('Anchor_Access')
    join_id = row.get('JoinID')
    ue = row.get('UE')

    if anchor == 'GSM':
        return _rca_gsm()
    elif anchor in ('WCDMA', 'UMTS'):
        return _rca_umts()
    elif anchor == 'LTE':
        return _rca_lte(row, join_id, ue, lte_ncells, lte_scells, config)
    elif anchor == 'NR':
        return _rca_nr(row, join_id, ue, nr_ncells, nr_lncells, config)
    else:
        # V1.2: why there is no category, as its subcategory (no logfile of the call, or a logfile without the
        # measurements that tell the access).
        source = row.get('Source_File_Name')
        no_logfile = source is None or (isinstance(source, float) and np.isnan(source)) or str(source).strip() in ('', 'None', 'nan')
        return {
            'RCA_Category': 'UNKNOWN',
            'RCA_Subcategory': 'No logfile matched' if no_logfile else 'No radio measurements',
            'RCA_Evidence': ('No logfile of the drive test matched this call/session (IMSI and time); '
                             'insufficient data to determine an RCA category.' if no_logfile else
                             'Anchor Access could not be determined or no measurements '
                             'were available in the logfile for this call/session; '
                             'insufficient data to determine an RCA category.'),
        }


def _rca_gsm() -> dict:
    """Spec 4.4.1: GSM → 'Other GSM'"""
    return {
        'RCA_Category': 'Other GSM',
        'RCA_Subcategory': 'GSM not analysed',
        'RCA_Evidence': 'Anchor Access = GSM; no radio measurements are analyzed by the current RCA logic for GSM.',
    }


def _rca_umts() -> dict:
    """WCDMA/UMTS → 'Other UMTS'"""
    return {
        'RCA_Category': 'Other UMTS',
        'RCA_Subcategory': 'UMTS not analysed',
        'RCA_Evidence': 'Anchor Access = WCDMA/UMTS; no radio measurements are analyzed by the current RCA logic for UMTS.',
    }


def _rca_lte(row, join_id, ue, lte_ncells, lte_scells, config) -> dict:
    """Spec 4.2: LTE Anchor Access RCA logic."""
    cfg = config['LTE']
    rsrp = row.get('LTE_Avg_PCell_RSRP')
    sinr = row.get('LTE_Avg_PCell_SINR')
    tx_power = row.get('LTE_Avg_PCell_TxPower_dBm')
    reest_count = row.get('LTE_RRC_Reest_Count', 0)
    pcell_earfcn = row.get('LTE_PCell_EARFCN')

    rsrp_low = cfg['RSRP_Low_dBm']
    sinr_low = cfg['SINR_Low_dB']
    tx_high = cfg['UE_TX_Power_High_dBm']
    intra_thr = cfg['Missing_Or_Late_INTRA_HO_Thr_dB']
    inter_thr = cfg['Missing_Or_Late_INTER_HO_Thr_dB']
    reest_thr = cfg['RRC_Reestablishment_Thr']

    if rsrp is None or np.isnan(rsrp):
        return {
            'RCA_Category': 'Other LTE',
            'RCA_Subcategory': 'RSRP not available',
            'RCA_Evidence': 'LTE PCell RSRP is not available in aggregation window.',
        }

    # Filter NCell/SCell for this JoinID+UE
    my_ncells = lte_ncells[(lte_ncells['JoinID'] == join_id) & (lte_ncells['UE'] == ue)]
    my_scells = lte_scells[(lte_scells['JoinID'] == join_id) & (lte_scells['UE'] == ue)]

    # --- 4.2.1: Poor Coverage LTE / Mobility Issue LTE ---
    if rsrp < rsrp_low:
        mobility, evidence = _check_lte_mobility(
            rsrp, pcell_earfcn, my_ncells, my_scells, intra_thr, inter_thr)
        if mobility:
            return {
                'RCA_Category': 'Mobility Issue LTE',
                'RCA_Subcategory': 'Missing or Late Handover LTE',
                'RCA_Evidence': (f'LTE PCell RSRP={rsrp:.1f} dBm < RSRP_Low={rsrp_low} dBm; '
                                 f'{evidence}'),
            }
        else:
            return {
                'RCA_Category': 'Poor Coverage LTE',
                'RCA_Subcategory': None,
                'RCA_Evidence': (f'LTE PCell RSRP={rsrp:.1f} dBm < RSRP_Low={rsrp_low} dBm; '
                                 f'no significantly stronger LTE SCell/NCell found.'),
            }

    # --- 4.2.2: DL Interference LTE / Mobility Issue LTE ---
    if sinr is not None and not np.isnan(sinr) and sinr < sinr_low:
        mobility, evidence = _check_lte_mobility_intra_only(
            rsrp, pcell_earfcn, my_ncells, intra_thr)
        if mobility:
            return {
                'RCA_Category': 'Mobility Issue LTE',
                'RCA_Subcategory': 'Missing or Late Handover LTE',
                'RCA_Evidence': (f'LTE PCell RSRP={rsrp:.1f} dBm >= RSRP_Low, '
                                 f'SINR={sinr:.1f} dB < SINR_Low={sinr_low} dB; {evidence}'),
            }
        else:
            return {
                'RCA_Category': 'DL Interference LTE',
                'RCA_Subcategory': None,
                'RCA_Evidence': (f'LTE PCell RSRP={rsrp:.1f} dBm >= RSRP_Low, '
                                 f'SINR={sinr:.1f} dB < SINR_Low={sinr_low} dB; '
                                 f'no stronger intra-frequency NCell found.'),
            }

    # --- 4.2.3: UL Interference LTE ---
    if (tx_power is not None and not np.isnan(tx_power) and tx_power > tx_high and
            sinr is not None and not np.isnan(sinr) and sinr >= sinr_low and
            reest_count > reest_thr):
        return {
            'RCA_Category': 'UL Interference LTE',
            'RCA_Subcategory': None,
            'RCA_Evidence': (f'LTE PCell RSRP/SINR OK; TxPower={tx_power:.1f} dBm > '
                             f'TX_High={tx_high} dBm; RRC Reest={reest_count} > Thr={reest_thr}.'),
        }

    # --- 4.2.4: Other LTE ---
    return {
        'RCA_Category': 'Other LTE',
        'RCA_Subcategory': 'No radio rule matched',
        'RCA_Evidence': (f'LTE PCell RSRP={rsrp:.1f} dBm, SINR={sinr}, TxPower={tx_power}; '
                         f'none of the Poor Coverage / Mobility Issue / DL Interference / '
                         f'UL Interference LTE conditions matched.'),
    }


def _check_lte_mobility(rsrp, pcell_earfcn, ncells, scells, intra_thr, inter_thr):
    """Check for Missing/Late Handover in LTE (Spec 4.2.1).
    Checks SCells (inter-freq) + NCells (intra+inter)."""
    # Check inter-freq SCells
    if not scells.empty and 'LTE_SCell-PCell_RSRP_Difference' in scells.columns:
        inter_sc = scells[scells['LTE-LTE_Neighbor_Type'] == 'INTER']
        strong = inter_sc[inter_sc['LTE_SCell-PCell_RSRP_Difference'] > inter_thr]
        if not strong.empty:
            sc = strong.iloc[0]
            return True, (f'stronger inter-freq LTE SCell found: '
                          f'EARFCN={sc.get("SCell_EARFCN")}, PCI={sc.get("SCell_PCI")}, '
                          f'RSRP diff={sc["LTE_SCell-PCell_RSRP_Difference"]:.1f} dB > thr={inter_thr} dB.')

    # Check NCells
    if not ncells.empty and 'LTE_NCell-PCell_RSRP_Difference' in ncells.columns:
        for _, nc in ncells.iterrows():
            diff = nc.get('LTE_NCell-PCell_RSRP_Difference')
            ntype = nc.get('LTE-LTE_Neighbor_Type')
            if diff is None or np.isnan(diff):
                continue
            if ntype == 'INTRA' and diff > intra_thr:
                return True, (f'stronger intra-freq LTE NCell: EARFCN={nc.get("NCell_EARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={intra_thr} dB.')
            if ntype == 'INTER' and diff > inter_thr:
                return True, (f'stronger inter-freq LTE NCell: EARFCN={nc.get("NCell_EARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={inter_thr} dB.')

    return False, ''


def _check_lte_mobility_intra_only(rsrp, pcell_earfcn, ncells, intra_thr):
    """Check for Missing/Late Handover — intra-frequency NCells only (Spec 4.2.2)."""
    if not ncells.empty and 'LTE_NCell-PCell_RSRP_Difference' in ncells.columns:
        intra = ncells[ncells['LTE-LTE_Neighbor_Type'] == 'INTRA']
        for _, nc in intra.iterrows():
            diff = nc.get('LTE_NCell-PCell_RSRP_Difference')
            if diff is not None and not np.isnan(diff) and diff > intra_thr:
                return True, (f'stronger intra-freq LTE NCell: EARFCN={nc.get("NCell_EARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={intra_thr} dB.')
    return False, ''


def _rca_nr(row, join_id, ue, nr_ncells, nr_lncells, config) -> dict:
    """Spec 4.3: NR Anchor Access RCA logic."""
    cfg = config['NR']
    rsrp = row.get('NR_Avg_PCell_RSRP')
    sinr = row.get('NR_Avg_PCell_SINR')
    tx_power = row.get('NR_Avg_PCell_TxPower_dBm')
    reest_count = row.get('NR_RRC_Reest_Count', 0)
    pcell_nrarfcn = row.get('NR_PCell_NRARFCN')

    rsrp_low = cfg['RSRP_Low_dBm']
    sinr_low = cfg['SINR_Low_dB']
    tx_high = cfg['UE_TX_Power_High_dBm']
    intra_thr = cfg['Missing_Or_Late_INTRA_HO_Thr_dB']
    inter_thr = cfg['Missing_Or_Late_INTER_HO_Thr_dB']
    irat_thr = cfg['Missing_Or_Late_IRAT_HO_Thr_dB']
    reest_thr = cfg['RRC_Reestablishment_Thr']

    if rsrp is None or np.isnan(rsrp):
        return {
            'RCA_Category': 'Other NR',
            'RCA_Subcategory': 'RSRP not available',
            'RCA_Evidence': 'NR PCell RSRP is not available in aggregation window.',
        }

    my_ncells = nr_ncells[(nr_ncells['JoinID'] == join_id) & (nr_ncells['UE'] == ue)]
    my_lncells = nr_lncells[(nr_lncells['JoinID'] == join_id) & (nr_lncells['UE'] == ue)]

    # --- 4.3.1: Poor Coverage NR / Mobility Issue NR ---
    if rsrp < rsrp_low:
        mobility, evidence = _check_nr_mobility(
            rsrp, pcell_nrarfcn, my_ncells, my_lncells, intra_thr, inter_thr, irat_thr)
        if mobility:
            return {
                'RCA_Category': 'Mobility Issue NR',
                'RCA_Subcategory': 'Missing or Late Handover NR',
                'RCA_Evidence': (f'NR PCell RSRP={rsrp:.1f} dBm < RSRP_Low={rsrp_low} dBm; '
                                 f'{evidence}'),
            }
        else:
            return {
                'RCA_Category': 'Poor Coverage NR',
                'RCA_Subcategory': None,
                'RCA_Evidence': (f'NR PCell RSRP={rsrp:.1f} dBm < RSRP_Low={rsrp_low} dBm; '
                                 f'no significantly stronger NR NCell/SCell or LTE LNCell found.'),
            }

    # --- 4.3.2: DL Interference NR / Mobility Issue NR ---
    if sinr is not None and not np.isnan(sinr) and sinr < sinr_low:
        mobility, evidence = _check_nr_mobility_intra_only(
            rsrp, pcell_nrarfcn, my_ncells, intra_thr)
        if mobility:
            return {
                'RCA_Category': 'Mobility Issue NR',
                'RCA_Subcategory': 'Missing or Late Handover NR',
                'RCA_Evidence': (f'NR PCell RSRP={rsrp:.1f} dBm >= RSRP_Low, '
                                 f'SINR={sinr:.1f} dB < SINR_Low={sinr_low} dB; {evidence}'),
            }
        else:
            return {
                'RCA_Category': 'DL Interference NR',
                'RCA_Subcategory': None,
                'RCA_Evidence': (f'NR PCell RSRP={rsrp:.1f} dBm >= RSRP_Low, '
                                 f'SINR={sinr:.1f} dB < SINR_Low={sinr_low} dB; '
                                 f'no stronger intra-frequency NR NCell found.'),
            }

    # --- 4.3.3: UL Interference NR ---
    if (tx_power is not None and not np.isnan(tx_power) and tx_power > tx_high and
            sinr is not None and not np.isnan(sinr) and sinr >= sinr_low and
            reest_count > reest_thr):
        return {
            'RCA_Category': 'UL Interference NR',
            'RCA_Subcategory': None,
            'RCA_Evidence': (f'NR PCell RSRP/SINR OK; TxPower={tx_power:.1f} dBm > '
                             f'TX_High={tx_high} dBm; RRC Reest={reest_count} > Thr={reest_thr}.'),
        }

    # --- 4.3.4: Other NR ---
    return {
        'RCA_Category': 'Other NR',
        'RCA_Subcategory': 'No radio rule matched',
        'RCA_Evidence': (f'NR PCell RSRP={rsrp:.1f} dBm, SINR={sinr}, TxPower={tx_power}; '
                         f'none of the Poor Coverage / Mobility Issue / DL Interference / '
                         f'UL Interference NR conditions matched.'),
    }


def _check_nr_mobility(rsrp, pcell_nrarfcn, ncells, lncells, intra_thr, inter_thr, irat_thr):
    """Check for Missing/Late Handover in NR (Spec 4.3.1).
    Checks NR NCells (intra+inter) + LTE LNCells (IRAT)."""
    # NR NCells
    if not ncells.empty and 'NR_NCell-PCell_RSRP_Difference' in ncells.columns:
        for _, nc in ncells.iterrows():
            diff = nc.get('NR_NCell-PCell_RSRP_Difference')
            ntype = nc.get('NR-NR_Neighbor_Type')
            if diff is None or np.isnan(diff):
                continue
            if ntype == 'INTRA' and diff > intra_thr:
                return True, (f'stronger intra-freq NR NCell: NRARFCN={nc.get("NCell_NRARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={intra_thr} dB.')
            if ntype == 'INTER' and diff > inter_thr:
                return True, (f'stronger inter-freq NR NCell: NRARFCN={nc.get("NCell_NRARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={inter_thr} dB.')

    # LTE LNCells (IRAT)
    if not lncells.empty and 'NR_LNCell-PCell_RSRP_Difference' in lncells.columns:
        for _, lnc in lncells.iterrows():
            diff = lnc.get('NR_LNCell-PCell_RSRP_Difference')
            if diff is not None and not np.isnan(diff) and diff > irat_thr:
                return True, (f'stronger IRAT LTE LNCell: EARFCN={lnc.get("LNCell_EARFCN")}, '
                              f'PCI={lnc.get("LNCell_PCI")}, RSRP diff={diff:.1f} dB > thr={irat_thr} dB.')

    return False, ''


def _check_nr_mobility_intra_only(rsrp, pcell_nrarfcn, ncells, intra_thr):
    """Check for Missing/Late Handover — intra-freq NR NCells only (Spec 4.3.2)."""
    if not ncells.empty and 'NR_NCell-PCell_RSRP_Difference' in ncells.columns:
        intra = ncells[ncells['NR-NR_Neighbor_Type'] == 'INTRA']
        for _, nc in intra.iterrows():
            diff = nc.get('NR_NCell-PCell_RSRP_Difference')
            if diff is not None and not np.isnan(diff) and diff > intra_thr:
                return True, (f'stronger intra-freq NR NCell: NRARFCN={nc.get("NCell_NRARFCN")}, '
                              f'PCI={nc.get("NCell_PCI")}, RSRP diff={diff:.1f} dB > thr={intra_thr} dB.')
    return False, ''


# ---------------------------------------------------------------------------
# Final RCA Category (Spec 4.5)
# ---------------------------------------------------------------------------

def determine_final_category(cat_a: str, cat_b: str, nr_preferred: bool) -> tuple:
    """
    Determine Final RCA Category for a voice call (Spec 4.5.1).
    Returns (Final_Category, Final_Subcategory).
    """
    if cat_a is None and cat_b is not None:
        return cat_b, None
    if cat_b is None and cat_a is not None:
        return cat_a, None
    if cat_a is None and cat_b is None:
        return None, None

    a_is_lte = cat_a in LTE_CATEGORIES or cat_a == 'Other GSM'
    a_is_nr = cat_a in NR_CATEGORIES
    b_is_lte = cat_b in LTE_CATEGORIES or cat_b == 'Other GSM'
    b_is_nr = cat_b in NR_CATEGORIES

    # Different RAT → use NR_PREFERRED
    if a_is_lte and b_is_nr:
        final = cat_b if nr_preferred else cat_a
    elif a_is_nr and b_is_lte:
        final = cat_a if nr_preferred else cat_b
    else:
        # Same RAT → use priority
        pri_a = RCA_PRIORITY.get(cat_a, 0)
        pri_b = RCA_PRIORITY.get(cat_b, 0)
        final = cat_a if pri_a >= pri_b else cat_b

    # Determine subcategory
    subcategory = None
    if 'Mobility Issue' in final:
        subcategory = 'Missing or Late Handover LTE' if 'LTE' in final else 'Missing or Late Handover NR'

    return final, subcategory


# ---------------------------------------------------------------------------
# Main RCA pipeline
# ---------------------------------------------------------------------------

def run_rca_engine(output_dir: str, config_path: str) -> pd.DataFrame:
    """Run the full RCA Engine."""
    config = load_config(config_path)
    nr_preferred = config['General']['NR_PREFERRED']
    log.info(f"Config: NR_PREFERRED={nr_preferred}")

    # Load aggregated data
    rca = pd.read_csv(os.path.join(output_dir, 'RCA_Summary.csv'))
    log.info(f"RCA_Summary: {len(rca)} rows")

    # Load NCell/SCell aggregation files
    def _load(name):
        path = os.path.join(output_dir, name)
        if os.path.exists(path):
            df = pd.read_csv(path)
            # Keep the dataframe (with its columns) even when it has 0 rows, so
            # downstream column-based filtering (e.g. df['JoinID']) stays valid.
            return df
        return pd.DataFrame()

    lte_ncells = _load('RCA_Aggr_Metrics_LTE_NCell.csv')
    lte_scells = _load('RCA_Aggr_Metrics_LTE_SCell.csv')
    nr_ncells = _load('RCA_Aggr_Metrics_NR_NCell.csv')
    nr_lncells = _load('RCA_Aggr_Metrics_NR_LNCell.csv')

    log.info(f"  LTE NCells: {len(lte_ncells)}, SCells: {len(lte_scells)}")
    log.info(f"  NR NCells: {len(nr_ncells)}, LNCells: {len(nr_lncells)}")

    # Step 1: Per-UE RCA classification
    log.info("\nStep 1: Per-UE RCA classification...")
    categories = []
    for _, row in rca.iterrows():
        result = classify_ue(row, lte_ncells, lte_scells, nr_ncells, nr_lncells, config)
        categories.append(result)

    rca['RCA_Category'] = [c['RCA_Category'] for c in categories]
    rca['RCA_Subcategory'] = [c['RCA_Subcategory'] for c in categories]
    rca['RCA_Evidence'] = [c['RCA_Evidence'] for c in categories]

    log.info("  Per-UE RCA distribution:")
    for cat, count in rca['RCA_Category'].value_counts().items():
        log.info(f"    {cat}: {count}")

    # Step 2: Final RCA Category (group by JoinID)
    log.info("\nStep 2: Final RCA Category for voice calls...")
    rca['Final_RCA_Category'] = None
    rca['Final_RCA_Subcategory'] = None

    for join_id, grp in rca.groupby('JoinID'):
        ue_a = grp[grp['UE'] == 'A']
        ue_b = grp[grp['UE'] == 'B']
        ue_data = grp[grp['UE'] == 'Data']

        if not ue_data.empty:
            # Data session: single UE. Final = that UE's own category.
            cat_data = ue_data['RCA_Category'].iloc[0]
            sub_data = ue_data['RCA_Subcategory'].iloc[0]
            rca.loc[grp.index, 'Final_RCA_Category'] = cat_data
            rca.loc[grp.index, 'Final_RCA_Subcategory'] = sub_data
            continue

        cat_a = ue_a['RCA_Category'].iloc[0] if not ue_a.empty else None
        cat_b = ue_b['RCA_Category'].iloc[0] if not ue_b.empty else None

        final_cat, final_sub = determine_final_category(cat_a, cat_b, nr_preferred)
        if final_sub is None and final_cat is not None:
            # V1.2: the final category keeps the subcategory of the side it comes from (why UNKNOWN or Other...).
            for side in (ue_a, ue_b):
                if not side.empty and side['RCA_Category'].iloc[0] == final_cat:
                    sub = side['RCA_Subcategory'].iloc[0]
                    if sub is not None and not (isinstance(sub, float) and np.isnan(sub)):
                        final_sub = sub
                        break

        rca.loc[grp.index, 'Final_RCA_Category'] = final_cat
        rca.loc[grp.index, 'Final_RCA_Subcategory'] = final_sub

    log.info("  Final RCA distribution:")
    for cat, count in rca['Final_RCA_Category'].value_counts().items():
        log.info(f"    {cat}: {count}")

    # Enforce the EXACT RCA_Summary column order (per specification).
    RCA_SUMMARY_ORDER = [
        'Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
        'JoinID', 'UE',
        'Start_Latitude', 'Start_Longitude', 'End_Latitude', 'End_Longitude',
        'Source_File_Name', 'Session_Duration',
        'Connection_Type', 'Anchor_Access',
        'LTE_Aggregation_Window_s', 'NR_Aggregation_Window_s',
        'Aggregation_Window_Extension',
        'RCA_Category', 'RCA_Subcategory', 'Final_RCA_Category', 'Final_RCA_Subcategory',
        'LTE_PCell_ECI', 'LTE_PCell_EARFCN', 'LTE_PCell_PCI',
        'LTE_Avg_PCell_RSRP', 'LTE_Avg_PCell_RSRQ', 'LTE_Avg_PCell_SINR',
        'LTE_Avg_PCell_TxPower_dBm', 'LTE_RRC_Reest_Count',
        'COUNT_LTE_MISS_OR_LATE_INTRA_HO', 'COUNT_LTE_MISS_OR_LATE_INTER_HO',
        'LTE_Avg_PCell_PUSCH_MCS', 'LTE_Avg_PCell_PUSCH_QPSKRate', 'LTE_Avg_PCell_PUSCH_RBs',
        'LTE_Avg_PCell_PDSCH_BLER', 'LTE_Avg_PCell_PDSCH_MCS', 'LTE_Avg_PCell_PDSCH_QPSKRate',
        'LTE_Avg_PCell_PDSCH_CQI', 'LTE_Avg_PCell_PDSCH_RBs',
        'NR_PCell_NCI', 'NR_PCell_NRARFCN', 'NR_PCell_PCI',
        'NR_Avg_PCell_RSRP', 'NR_Avg_PCell_RSRQ', 'NR_Avg_PCell_SINR',
        'NR_Avg_PCell_TxPower_dBm', 'NR_RRC_Reest_Count',
        'COUNT_NR_MISS_OR_LATE_INTRA_HO', 'COUNT_NR_MISS_OR_LATE_INTER_HO',
        'COUNT_NRLTE_MISS_OR_LATE_IRAT_HO',
        'NR_Avg_PCell_PUSCH_MCS', 'NR_Avg_PCell_PUSCH_RBs',
        'NR_Avg_PCell_PDSCH_BLER', 'NR_Avg_PCell_PDSCH_MCS', 'NR_Avg_PCell_PDSCH_RBs',
        'RCA_Evidence',
    ]
    # Keep only columns that exist, in the specified order; append any extras at the end
    ordered = [c for c in RCA_SUMMARY_ORDER if c in rca.columns]
    extras = [c for c in rca.columns if c not in RCA_SUMMARY_ORDER]
    rca = rca[ordered + extras]

    # Export
    csv_path = os.path.join(output_dir, 'RCA_Summary.csv')
    rca.to_csv(csv_path, index=False)
    log.info(f"\nExported: {csv_path}")

    return rca


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='RCA Engine — Rule-Based RCA Classification')
    parser.add_argument('--output-dir', '-d', default=None)
    parser.add_argument('--config', '-c', default=None)
    parser.add_argument('--verbose', '-v', action='store_true')
    args = parser.parse_args()
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = args.output_dir or os.path.join(base_dir, 'OUTPUT')
    config_path = args.config or os.path.join(base_dir, 'radiologs_rca_config.json')

    result = run_rca_engine(output_dir, config_path)

    print(f"\nDone! {len(result)} rows classified.")
    print(f"\nPer-UE RCA:")
    print(result['RCA_Category'].value_counts().to_string())
    print(f"\nFinal RCA:")
    print(result['Final_RCA_Category'].value_counts().to_string())
