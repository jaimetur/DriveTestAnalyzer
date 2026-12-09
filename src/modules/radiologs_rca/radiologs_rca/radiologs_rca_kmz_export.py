"""
RCA Automation -- KMZ Export
============================
Exports per-call / per-Data-session measurements from the Consolidated Dataset
to KMZ files for viewing in Google Earth.

- One KMZ per (JoinID, UE) for Voice (UE A / B) and per Data session (UE Data).
- Output folder: <output_dir>/KMZ_EXPORT/
- File name / Places doc name (same string, no dashes/spaces inside tokens;
  '_' only as separator):
    Voice: {CampaignNoSep}_Voice_{OperatorNoSep}_{SessionTypeNoSep}_{YYYYMMDD-HH}_{JoinID}_{UE}
    Data:  {CampaignNoSep}_Data_{OperatorNoSep}_{SessionTypeNoSep}_{YYYYMMDD-HH}_{JoinID}_D
- 38 metric layers (checkboxable Folders). Default visible: LTE_PCell_RSRP,
  NR_PCell_RSRP only. Direction is first; Event/L3_Signaling have sub-folders.
- Marker shapes per metric; NR layers add a small black centre dot.
- Categorical metrics: unique colour per value across the WHOLE dataset, with
  SHARED palettes so a cell keeps its colour across PCell/SCell/NCell layers.
- Scalar metrics coloured by legend thresholds. Semi-transparent fill.
- Popup with per-layer field set; Placemark name carries JoinID (search).
- Direction arrows: for the 1st point and every 8th point, an arrow pointing
  toward the 4th subsequent point with different coordinates.
"""

import os
import io
import math
import zipfile
import logging
import argparse
import colorsys
import html

import pandas as pd
import numpy as np

try:
    from PIL import Image, ImageDraw
    _PIL_OK = True
except ImportError:
    _PIL_OK = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("radiologs_rca_kmz_export")


LEGEND_RGB = {
    'dark_red':    (139, 0, 0),
    'red':         (255, 0, 0),
    'orange':      (255, 140, 0),
    'yellow':      (255, 230, 0),
    'light_green': (144, 238, 100),
    'cyan':        (0, 191, 255),
    'blue':        (0, 0, 255),
    'green':       (0, 176, 0),
    'purple':      (148, 0, 211),
    'grey':        (128, 128, 128),
}
FILL_ALPHA = 0xB0


# ---------------------------------------------------------------------------
# EARFCN / NR-ARFCN -> Downlink frequency (MHz) and Band, for sorting + legends
# ---------------------------------------------------------------------------
# LTE E-UTRA DL bands (TS 36.101). (band, earfcn_low, earfcn_high, f_dl_low_MHz, n_offs_dl)
_LTE_BANDS = [
    (1, 0, 599, 2110.0, 0), (2, 600, 1199, 1930.0, 600), (3, 1200, 1949, 1805.0, 1200),
    (4, 1950, 2399, 2110.0, 1950), (5, 2400, 2649, 869.0, 2400), (7, 2750, 3449, 2620.0, 2750),
    (8, 3450, 3799, 925.0, 3450), (9, 3800, 4149, 1844.9, 3800), (10, 4150, 4749, 2110.0, 4150),
    (11, 4750, 4949, 1475.9, 4750), (12, 5010, 5179, 729.0, 5010), (13, 5180, 5279, 746.0, 5180),
    (14, 5280, 5379, 758.0, 5280), (17, 5730, 5849, 734.0, 5730), (18, 5850, 5999, 860.0, 5850),
    (19, 6000, 6149, 875.0, 6000), (20, 6150, 6449, 791.0, 6150), (21, 6450, 6599, 1495.9, 6450),
    (22, 6600, 7399, 3510.0, 6600), (24, 7700, 8039, 1525.0, 7700), (25, 8040, 8689, 1930.0, 8040),
    (26, 8690, 9039, 859.0, 8690), (28, 9210, 9659, 758.0, 9210), (30, 9770, 9869, 2350.0, 9770),
    (31, 9870, 9919, 462.5, 9870), (32, 9920, 10359, 1452.0, 9920),
    (33, 36000, 36199, 1900.0, 36000), (34, 36200, 36349, 2010.0, 36200),
    (35, 36350, 36949, 1850.0, 36350), (36, 36950, 37549, 1930.0, 36950),
    (37, 37550, 37749, 1910.0, 37550), (38, 37750, 38249, 2570.0, 37750),
    (39, 38250, 38649, 1880.0, 38250), (40, 38650, 39649, 2300.0, 38650),
    (41, 39650, 41589, 2496.0, 39650), (42, 41590, 43589, 3400.0, 41590),
    (43, 43590, 45589, 3600.0, 43590),
]

def earfcn_to_dl(earfcn):
    """Return (freq_MHz, band) for an LTE EARFCN, or (None, None) if unknown."""
    try:
        e = int(float(earfcn))
    except (ValueError, TypeError):
        return (None, None)
    for band, lo, hi, f_low, n_offs in _LTE_BANDS:
        if lo <= e <= hi:
            return (round(f_low + 0.1 * (e - n_offs), 2), band)
    return (None, None)

def nrarfcn_to_dl(nrarfcn):
    """Return (freq_MHz, band_label) for an NR-ARFCN (TS 38.104 global raster)."""
    try:
        n = int(float(nrarfcn))
    except (ValueError, TypeError):
        return (None, None)
    if 0 <= n <= 599999:
        f = 0.0 + 0.005 * (n - 0)
    elif 600000 <= n <= 2016666:
        f = 3000.0 + 0.015 * (n - 600000)
    elif 2016667 <= n <= 3279165:
        f = 24250.08 + 0.06 * (n - 2016667)
    else:
        return (None, None)
    # NR band label by frequency (common FR1 n-bands, approximate assignment)
    band = _nr_band_for_freq(f)
    return (round(f, 3), band)

def _nr_band_for_freq(f):
    """Approximate NR band label from DL frequency (MHz), common FR1 bands."""
    ranges = [
        ('n28', 758, 803), ('n20', 791, 821), ('n5', 869, 894), ('n8', 925, 960),
        ('n3', 1805, 1880), ('n1', 2110, 2170), ('n7', 2620, 2690),
        ('n38', 2570, 2620), ('n40', 2300, 2400), ('n41', 2496, 2690),
        ('n78', 3300, 3800), ('n77', 3300, 4200), ('n79', 4400, 5000),
    ]
    for b, lo, hi in ranges:
        if lo <= f <= hi:
            return b
    return None

def _earfcn_sort_key(v):
    f, _ = earfcn_to_dl(v)
    if f is None:
        try:
            return (1, float(v))
        except (ValueError, TypeError):
            return (2, 0.0)
    return (0, f)

def _nrarfcn_sort_key(v):
    f, _ = nrarfcn_to_dl(v)
    if f is None:
        try:
            return (1, float(v))
        except (ValueError, TypeError):
            return (2, 0.0)
    return (0, f)

def _pci_sort_key(v):
    try:
        return (0, float(v))
    except (ValueError, TypeError):
        return (1, 0.0)



# ---------------------------------------------------------------------------
# Popup field sets
# ---------------------------------------------------------------------------
POPUP_PCELL = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'LTE_ECI_Combined', 'Radio_CarrierIndex', 'Radio_EARFCN', 'Radio_PhyCellId',
    'Radio_RSRP', 'Radio_RSRQ', 'Radio_SINR', 'PUSCH_PuschTxPower', 'NR_NCI',
    'NRRadio_CarrierIndex', 'NRRadio_NRARFCN', 'NRRadio_PCI', 'NRRadio_RSRP',
    'NRRadio_RSRQ', 'NRRadio_SINR', 'NRPUSCH_PUSCHTxPower',
]
# SCell popup (no TxPower cols, per spec lists)
POPUP_SCELL = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'LTE_ECI_Combined', 'Radio_CarrierIndex', 'Radio_EARFCN', 'Radio_PhyCellId',
    'Radio_RSRP', 'Radio_RSRQ', 'Radio_SINR', 'NR_NCI', 'NRRadio_CarrierIndex',
    'NRRadio_NRARFCN', 'NRRadio_PCI', 'NRRadio_RSRP', 'NRRadio_RSRQ', 'NRRadio_SINR',
]
POPUP_NCELL_LTE = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'LTE_ECI_Combined', 'Neigh_DL_EARFCN', 'Neigh_PCI', 'Neigh_RSRP', 'Neigh_RSRQ',
]
POPUP_NCELL_NR = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'NR_NCI', 'NRLTENL_Technology', 'NRLTENL_ARFCN', 'NRLTENL_PCI', 'NRLTENL_RSRP',
    'NRLTENL_RSRQ',
]
POPUP_EVENT = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'LTE_ECI_Combined', 'NR_NCI', 'Event_EventGroup', 'Event_EventName',
    'Event_RadioTechnology', 'Event_EventSummary', 'ATE_EventTopGroup',
    'ATE_EventGroup', 'ATE_EventFullName', 'ATE_EventSubType', 'ATE_RadioTechnology',
    'ATE_EventSummary',
]
POPUP_L3 = [
    'JoinID', 'UE', 'EventFullDate', 'Campaign', 'Operator', 'Session_Type',
    'Session_Name', 'Call_Status', 'Latitude', 'Longitude', 'RANConfiguration',
    'LTE_ECI_Combined', 'NR_NCI', 'L3_Layer', 'L3_Direction', 'L3_SimpleMsgName',
    'L3_SIPCallId', 'L3_SIPResponse', 'L3_CombinedMsgNameSIPResponse', 'L3_ARFCN',
    'L3_PCI', 'L3_RadioTechnology',
]


# ---------------------------------------------------------------------------
# Scalar legend classifiers
# ---------------------------------------------------------------------------
def _rsrp_color(v, rsrp_low):
    if v < -120: return LEGEND_RGB['dark_red']
    if v < rsrp_low: return LEGEND_RGB['red']
    if v < -100: return LEGEND_RGB['orange']
    if v < -90: return LEGEND_RGB['yellow']
    if v < -80: return LEGEND_RGB['light_green']
    if v < -70: return LEGEND_RGB['cyan']
    return LEGEND_RGB['blue']

def _rsrq_color(v):
    if v < -24: return LEGEND_RGB['dark_red']
    if v < -20: return LEGEND_RGB['red']
    if v < -16: return LEGEND_RGB['orange']
    if v < -14: return LEGEND_RGB['yellow']
    if v < -12: return LEGEND_RGB['light_green']
    if v < -10: return LEGEND_RGB['cyan']
    return LEGEND_RGB['blue']

def _sinr_color(v):
    if v < -10: return LEGEND_RGB['dark_red']
    if v < -5: return LEGEND_RGB['red']
    if v < 0: return LEGEND_RGB['orange']
    if v < 5: return LEGEND_RGB['yellow']
    if v < 10: return LEGEND_RGB['light_green']
    if v < 20: return LEGEND_RGB['cyan']
    return LEGEND_RGB['blue']

def _tx_color(v):
    if v > 24: return LEGEND_RGB['dark_red']
    if v > 22: return LEGEND_RGB['red']
    if v > 15: return LEGEND_RGB['orange']
    if v > 5: return LEGEND_RGB['yellow']
    if v > 0: return LEGEND_RGB['light_green']
    if v >= -10: return LEGEND_RGB['cyan']
    return LEGEND_RGB['blue']

def _event_color(egroup, ate_top):
    e = str(egroup) if pd.notna(egroup) else ''
    a = str(ate_top) if pd.notna(ate_top) else ''
    if e == '4G' or a == '_4G': return LEGEND_RGB['green']
    if e == '5G EN-DC' or a == '_5G_EN_DC': return LEGEND_RGB['cyan']
    if e == '5G NR' or a == '_5G_NR': return LEGEND_RGB['blue']
    return LEGEND_RGB['grey']

def _event_group(egroup, ate_top):
    e = str(egroup) if pd.notna(egroup) else ''
    a = str(ate_top) if pd.notna(ate_top) else ''
    if e == '4G' or a == '_4G': return '4G'
    if e == '5G EN-DC' or a == '_5G_EN_DC': return '5G EN-DC'
    if e == '5G NR' or a == '_5G_NR': return '5G NR'
    return 'Other'

# L3 layer: actual data values -> (group label, color)
L3_MAP = {
    'LTE-NAS':  ('LTE-NAS', LEGEND_RGB['yellow']),
    'LTE-RRC':  ('LTE-RRC', LEGEND_RGB['green']),
    '5G-NAS':   ('NR-NAS',  LEGEND_RGB['cyan']),
    'NR-NAS':   ('NR-NAS',  LEGEND_RGB['cyan']),
    '5GNR-RRC': ('NR-RRC',  LEGEND_RGB['blue']),
    'NR-RRC':   ('NR-RRC',  LEGEND_RGB['blue']),
    'SIP':      ('SIP',     LEGEND_RGB['purple']),
}
L3_GROUP_ORDER = ['LTE-NAS', 'LTE-RRC', 'NR-NAS', 'NR-RRC', 'SIP', 'Other']
EVENT_GROUP_ORDER = ['4G', '5G EN-DC', '5G NR', 'Other']

def _l3_group_color(layer):
    return L3_MAP.get(str(layer), ('Other', LEGEND_RGB['grey']))


def build_categorical_palette(values) -> dict:
    uniq = sorted({str(v) for v in values if pd.notna(v)})
    n = max(1, len(uniq))
    pal = {}
    for i, val in enumerate(uniq):
        h = (i / n) % 1.0
        v = 0.95 if (i % 2 == 0) else 0.75
        r, g, b = colorsys.hsv_to_rgb(h, 0.85, v)
        pal[val] = (int(r * 255), int(g * 255), int(b * 255))
    return pal


# ---------------------------------------------------------------------------
# Icon drawing
# ---------------------------------------------------------------------------
def _draw_shape(draw, shape, box, rgba):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w = x1 - x0
    outline = (0, 0, 0, 255)
    if shape == 'circle':
        draw.ellipse(box, fill=rgba, outline=outline)
    elif shape == 'square':
        draw.rectangle(box, fill=rgba, outline=outline)
    elif shape == 'diamond':
        draw.polygon([(cx, y0), (x1, cy), (cx, y1), (x0, cy)], fill=rgba, outline=outline)
    elif shape == 'triangle':
        draw.polygon([(cx, y0), (x1, y1), (x0, y1)], fill=rgba, outline=outline)
    elif shape == 'inv_triangle':
        draw.polygon([(x0, y0), (x1, y0), (cx, y1)], fill=rgba, outline=outline)
    elif shape == 'pentagon':
        pts = []
        r = w / 2
        for k in range(5):
            ang = -math.pi / 2 + k * 2 * math.pi / 5
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        draw.polygon(pts, fill=rgba, outline=outline)
    elif shape == 'hexagon':
        pts = []
        r = w / 2
        for k in range(6):
            ang = -math.pi / 2 + k * 2 * math.pi / 6
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        draw.polygon(pts, fill=rgba, outline=outline)
    elif shape == 'arrow':
        # thin arrow pointing UP (north); rotation handled by KML <heading>
        draw.line([(cx, y1), (cx, y0)], fill=(rgba[0], rgba[1], rgba[2], 255), width=max(2, w // 12))
        head = w * 0.28
        draw.polygon([(cx, y0), (cx - head / 2, y0 + head), (cx + head / 2, y0 + head)],
                     fill=(rgba[0], rgba[1], rgba[2], 255), outline=outline)


def make_icon_png(shape, rgb, center_dot=False, size=64) -> bytes:
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = int(size * 0.12)
    box = (m, m, size - m, size - m)
    rgba = (rgb[0], rgb[1], rgb[2], FILL_ALPHA)
    _draw_shape(d, shape, box, rgba)
    if center_dot:
        r = int(size * 0.09)
        cx, cy = size // 2, size // 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(0, 0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _kml_color(rgb, alpha=FILL_ALPHA):
    r, g, b = rgb
    return f"{alpha:02x}{b:02x}{g:02x}{r:02x}"


def _num(v):
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return float(v)
    except (ValueError, TypeError):
        return None


def _fmt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return html.escape(str(v))


def _nosep(s):
    """Strip separators inside a token: remove '-', ' ', '_'."""
    return str(s).replace('-', '').replace(' ', '').replace('_', '')


def _bearing(lat1, lon1, lat2, lon2):
    """Initial bearing (deg, 0=N, clockwise) from point1 to point2."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


# ---------------------------------------------------------------------------
# Layer definitions. Order = Places tree order (top->bottom).
# fields: key, name, shape, nr_dot, val_col, ci_mode, color_mode, palette_key,
#         popup_set, default_vis, group_cols
#   ci_mode: 'lte0'|'lten0'|'nr0'|'nrn0'|'nrnl_nr'|'nrnl_lte'|None
#   color_mode: 'cat'|'rsrp'|'rsrq'|'sinr'|'tx'
#   group_cols: list of columns for nested sub-folders (0, 1 or 2 levels);
#               sort mode inferred from column name (earfcn/nrarfcn -> freq, pci -> numeric)
# Special layers handled separately: 'direction','event','l3'
# ---------------------------------------------------------------------------
def get_layer_defs():
    return [
        ('direction',  'Direction',          'arrow',        False, None,               None,   'dir',  None,       None,          0, []),
        ('ran',        'RAN_Configuration',  'square',       False, 'RANConfiguration', None,   'cat', 'ran',       POPUP_PCELL,   0, ['RANConfiguration']),
        ('event',      'Event',              'hexagon',      False, None,               None,   'event',None,       POPUP_EVENT,   0, []),
        ('l3',         'L3_Signaling',       'diamond',      False, 'L3_Layer',         None,   'l3',  None,        POPUP_L3,      0, []),
        ('lte_p_earfcn','LTE_PCell_EARFCN',  'square',       False, 'Radio_EARFCN',     'lte0', 'cat', 'earfcn',    POPUP_PCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_p_pci',  'LTE_PCell_PCI',      'diamond',      False, 'Radio_PhyCellId',  'lte0', 'cat', 'pci',       POPUP_PCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_p_rsrp', 'LTE_PCell_RSRP',     'circle',       False, 'Radio_RSRP',       'lte0', 'rsrp','',          POPUP_PCELL,   1, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_p_rsrq', 'LTE_PCell_RSRQ',     'triangle',     False, 'Radio_RSRQ',       'lte0', 'rsrq','',          POPUP_PCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_p_sinr', 'LTE_PCell_SINR',     'inv_triangle', False, 'Radio_SINR',       'lte0', 'sinr','',          POPUP_PCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_p_tx',   'LTE_PCell_UE_Tx_Power','pentagon',   False, 'PUSCH_PuschTxPower',None,  'tx',  '',          POPUP_PCELL,   0, []),
        ('lte_s_earfcn','LTE_SCell_EARFCN',  'square',       False, 'Radio_EARFCN',     'lten0','cat', 'earfcn',    POPUP_SCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_s_pci',  'LTE_SCell_PCI',      'diamond',      False, 'Radio_PhyCellId',  'lten0','cat', 'pci',       POPUP_SCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_s_rsrp', 'LTE_SCell_RSRP',     'circle',       False, 'Radio_RSRP',       'lten0','rsrp','',          POPUP_SCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_s_rsrq', 'LTE_SCell_RSRQ',     'triangle',     False, 'Radio_RSRQ',       'lten0','rsrq','',          POPUP_SCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_s_sinr', 'LTE_SCell_SINR',     'inv_triangle', False, 'Radio_SINR',       'lten0','sinr','',          POPUP_SCELL,   0, ['Radio_EARFCN','Radio_PhyCellId']),
        ('lte_n_earfcn','LTE_NCell_EARFCN',  'square',       False, 'Neigh_DL_EARFCN',  None,   'cat', 'earfcn',    POPUP_NCELL_LTE,0, ['Neigh_DL_EARFCN','Neigh_PCI']),
        ('lte_n_pci',  'LTE_NCell_PCI',      'diamond',      False, 'Neigh_PCI',        None,   'cat', 'pci',       POPUP_NCELL_LTE,0, ['Neigh_DL_EARFCN','Neigh_PCI']),
        ('lte_n_rsrp', 'LTE_NCell_RSRP',     'circle',       False, 'Neigh_RSRP',       None,   'rsrp','',          POPUP_NCELL_LTE,0, ['Neigh_DL_EARFCN','Neigh_PCI']),
        ('lte_n_rsrq', 'LTE_NCell_RSRQ',     'triangle',     False, 'Neigh_RSRQ',       None,   'rsrq','',          POPUP_NCELL_LTE,0, ['Neigh_DL_EARFCN','Neigh_PCI']),
        ('nr_p_arfcn', 'NR_PCell_NRARFCN',   'square',       True,  'NRRadio_NRARFCN',  'nr0',  'cat', 'nrarfcn',   POPUP_PCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_p_pci',   'NR_PCell_PCI',       'diamond',      True,  'NRRadio_PCI',      'nr0',  'cat', 'nrpci',     POPUP_PCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_p_rsrp',  'NR_PCell_RSRP',      'circle',       True,  'NRRadio_RSRP',     'nr0',  'rsrp','',          POPUP_PCELL,   1, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_p_rsrq',  'NR_PCell_RSRQ',      'triangle',     True,  'NRRadio_RSRQ',     'nr0',  'rsrq','',          POPUP_PCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_p_sinr',  'NR_PCell_SINR',      'inv_triangle', True,  'NRRadio_SINR',     'nr0',  'sinr','',          POPUP_PCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_p_tx',    'NR_PCell_UE_Tx_Power','pentagon',    True,  'NRPUSCH_PUSCHTxPower',None,'tx', '',           POPUP_PCELL,   0, []),
        ('nr_s_arfcn', 'NR_SCell_NRARFCN',   'square',       True,  'NRRadio_NRARFCN',  'nrn0', 'cat', 'nrarfcn',   POPUP_SCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_s_pci',   'NR_SCell_PCI',       'diamond',      True,  'NRRadio_PCI',      'nrn0', 'cat', 'nrpci',     POPUP_SCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_s_rsrp',  'NR_SCell_RSRP',      'circle',       True,  'NRRadio_RSRP',     'nrn0', 'rsrp','',          POPUP_SCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_s_rsrq',  'NR_SCell_RSRQ',      'triangle',     True,  'NRRadio_RSRQ',     'nrn0', 'rsrq','',          POPUP_SCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        ('nr_s_sinr',  'NR_SCell_SINR',      'inv_triangle', True,  'NRRadio_SINR',     'nrn0', 'sinr','',          POPUP_SCELL,   0, ['NRRadio_NRARFCN','NRRadio_PCI']),
        # NR NCell: NRLTENL with Technology == '5G NR'
        ('nr_n_arfcn', 'NR_NCell_NRARFCN',   'square',       True,  'NRLTENL_ARFCN',    'nrnl_nr','cat','nrarfcn',  POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_n_pci',   'NR_NCell_PCI',       'diamond',      True,  'NRLTENL_PCI',      'nrnl_nr','cat','nrpci',    POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_n_rsrp',  'NR_NCell_RSRP',      'circle',       True,  'NRLTENL_RSRP',     'nrnl_nr','rsrp','',        POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_n_rsrq',  'NR_NCell_RSRQ',      'triangle',     True,  'NRLTENL_RSRQ',     'nrnl_nr','rsrq','',        POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        # NR LNCell: NRLTENL with Technology == 'LTE' AND RAN in {5G EN-DC,5G SA}
        ('nr_ln_earfcn','NR_LNCell_EARFCN',  'square',       True,  'NRLTENL_ARFCN',    'nrnl_lte','cat','earfcn',  POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_ln_pci',  'NR_LNCell_PCI',      'diamond',      True,  'NRLTENL_PCI',      'nrnl_lte','cat','pci',     POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_ln_rsrp', 'NR_LNCell_RSRP',     'circle',       True,  'NRLTENL_RSRP',     'nrnl_lte','rsrp','',       POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
        ('nr_ln_rsrq', 'NR_LNCell_RSRQ',     'triangle',     True,  'NRLTENL_RSRQ',     'nrnl_lte','rsrq','',       POPUP_NCELL_NR,0, ['NRLTENL_ARFCN','NRLTENL_PCI']),
    ]

RAN_SUBGROUP_ORDER = ['LTE', '5G EN-DC', '5G SA', 'GSM', 'UMTS', 'UNKNOWN']


def _safe(s):
    return str(s).replace(' ', '_').replace('/', '_').replace('\\', '_')


class KmzExporter:
    def __init__(self, df, rsrp_low_lte, rsrp_low_nr):
        self.df = df
        self.rsrp_low_lte = rsrp_low_lte
        self.rsrp_low_nr = rsrp_low_nr
        self.layers = get_layer_defs()
        self.icons = {}
        self._icon_names = {}
        self._build_shared_palettes()

    def _col(self, name):
        return self.df[name] if name in self.df.columns else pd.Series(dtype=object)

    def _build_shared_palettes(self):
        df = self.df
        def vals_where(col, mask):
            if col not in df.columns:
                return pd.Series(dtype=object)
            return df.loc[mask & df[col].notna(), col] if mask is not None else df[col].dropna()
        # masks
        lte0 = (df['Radio_CarrierIndex'] == 0) if 'Radio_CarrierIndex' in df.columns else None
        nr0 = (df['NRRadio_CarrierIndex'] == 0) if 'NRRadio_CarrierIndex' in df.columns else None
        nrnl_nr = (df['NRLTENL_Technology'] == '5G NR') if 'NRLTENL_Technology' in df.columns else None
        nrnl_lte = (df['NRLTENL_Technology'] == 'LTE') if 'NRLTENL_Technology' in df.columns else None

        # EARFCN shared: Radio_EARFCN(all CI) U Neigh_DL_EARFCN U NRLTENL_ARFCN@LTE
        earfcn_vals = []
        earfcn_vals += list(self._col('Radio_EARFCN').dropna())
        earfcn_vals += list(self._col('Neigh_DL_EARFCN').dropna())
        if nrnl_lte is not None:
            earfcn_vals += list(vals_where('NRLTENL_ARFCN', nrnl_lte))
        # PCI shared
        pci_vals = []
        pci_vals += list(self._col('Radio_PhyCellId').dropna())
        pci_vals += list(self._col('Neigh_PCI').dropna())
        if nrnl_lte is not None:
            pci_vals += list(vals_where('NRLTENL_PCI', nrnl_lte))
        # NRARFCN shared
        nrarfcn_vals = []
        nrarfcn_vals += list(self._col('NRRadio_NRARFCN').dropna())
        if nrnl_nr is not None:
            nrarfcn_vals += list(vals_where('NRLTENL_ARFCN', nrnl_nr))
        # NR PCI shared
        nrpci_vals = []
        nrpci_vals += list(self._col('NRRadio_PCI').dropna())
        if nrnl_nr is not None:
            nrpci_vals += list(vals_where('NRLTENL_PCI', nrnl_nr))

        self.palettes = {
            'ran': build_categorical_palette(self._col('RANConfiguration').dropna()),
            'earfcn': build_categorical_palette(earfcn_vals),
            'pci': build_categorical_palette(pci_vals),
            'nrarfcn': build_categorical_palette(nrarfcn_vals),
            'nrpci': build_categorical_palette(nrpci_vals),
        }

    def _color(self, layer, value, egroup=None, ate=None):
        key, name, shape, nr_dot, val_col, ci, mode, pal_key, popup, vis, gcols = layer
        if mode == 'cat':
            return self.palettes.get(pal_key, {}).get(str(value), LEGEND_RGB['grey'])
        if mode == 'event':
            return _event_color(egroup, ate)
        if mode == 'l3':
            return _l3_group_color(value)[1]
        v = _num(value)
        if v is None:
            return LEGEND_RGB['grey']
        if mode == 'rsrp':
            return _rsrp_color(v, self.rsrp_low_nr if nr_dot else self.rsrp_low_lte)
        if mode == 'rsrq':
            return _rsrq_color(v)
        if mode == 'sinr':
            return _sinr_color(v)
        if mode == 'tx':
            return _tx_color(v)
        return LEGEND_RGB['grey']

    def _icon_ref(self, shape, rgb, nr_dot):
        ikey = (shape, rgb, nr_dot)
        if ikey not in self._icon_names:
            idx = len(self._icon_names)
            fname = f"icons/icon_{idx:04d}.png"
            self._icon_names[ikey] = fname
            self.icons[fname] = make_icon_png(shape, rgb, center_dot=nr_dot)
        return self._icon_names[ikey]

    def _popup(self, row, fields):
        rows = []
        for f in fields:
            val = row.get(f) if f in row else ''
            rows.append(f"<tr><td><b>{html.escape(f)}</b></td><td>{_fmt(val)}</td></tr>")
        return "<![CDATA[<table border='1' cellpadding='2'>" + "".join(rows) + "</table>]]>"

    def _mask_ci(self, sub, ci_mode):
        if ci_mode is None:
            return sub
        if ci_mode == 'lte0':
            return sub[sub['Radio_CarrierIndex'] == 0] if 'Radio_CarrierIndex' in sub.columns else sub.iloc[0:0]
        if ci_mode == 'lten0':
            return sub[sub['Radio_CarrierIndex'] != 0] if 'Radio_CarrierIndex' in sub.columns else sub.iloc[0:0]
        if ci_mode == 'nr0':
            return sub[sub['NRRadio_CarrierIndex'] == 0] if 'NRRadio_CarrierIndex' in sub.columns else sub.iloc[0:0]
        if ci_mode == 'nrn0':
            return sub[sub['NRRadio_CarrierIndex'] != 0] if 'NRRadio_CarrierIndex' in sub.columns else sub.iloc[0:0]
        if ci_mode == 'nrnl_nr':
            return sub[sub['NRLTENL_Technology'] == '5G NR'] if 'NRLTENL_Technology' in sub.columns else sub.iloc[0:0]
        if ci_mode == 'nrnl_lte':
            if 'NRLTENL_Technology' not in sub.columns or 'RANConfiguration' not in sub.columns:
                return sub.iloc[0:0]
            return sub[(sub['NRLTENL_Technology'] == 'LTE') &
                       (sub['RANConfiguration'].isin(['5G EN-DC', '5G SA']))]
        return sub

    def _style_block(self, style_id, icon, heading=None):
        h = f"<heading>{heading:.0f}</heading>" if heading is not None else ""
        return (f'<Style id="{style_id}"><IconStyle><scale>1.1</scale>{h}'
                f'<Icon><href>{icon}</href></Icon></IconStyle>'
                f'<LabelStyle><scale>0</scale></LabelStyle></Style>')

    def _placemark(self, row, style_id, popup_fields, order=None, altitude=None):
        lat = row['Latitude']; lon = row['Longitude']
        do = f"<gx:drawOrder>{order}</gx:drawOrder>" if order is not None else ""
        if altitude is not None:
            pt = (f'<Point><altitudeMode>relativeToGround</altitudeMode>'
                  f'<coordinates>{lon},{lat},{altitude}</coordinates></Point>')
        else:
            pt = f'<Point><coordinates>{lon},{lat},0</coordinates></Point>'
        return (f'<Placemark><name>{html.escape(str(row.get("JoinID","")))}</name>'
                f'<styleUrl>#{style_id}</styleUrl>'
                f'<description>{self._popup(row, popup_fields)}</description>'
                f'{do}{pt}</Placemark>')

    def build_kml(self, group_df, doc_name):
        style_defs = []
        style_seen = set()
        folder_blocks = []

        # rows with coordinates, sorted by time (for Direction ordering)
        gc = group_df[group_df['Latitude'].notna() & group_df['Longitude'].notna()].copy()
        gc['_ts'] = pd.to_datetime(gc['EventFullDate'], errors='coerce')

        for layer in self.layers:
            key, name, shape, nr_dot, val_col, ci_mode, mode, pal_key, popup, vis, gcols = layer

            if key == 'direction':
                folder_blocks.append(self._build_direction(gc, style_defs, style_seen))
                continue
            if key == 'event':
                folder_blocks.append(self._build_event(gc, style_defs, style_seen))
                continue
            if key == 'l3':
                folder_blocks.append(self._build_l3(gc, style_defs, style_seen))
                continue

            sub = self._mask_ci(gc, ci_mode)
            if val_col not in sub.columns:
                folder_blocks.append(f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility></Folder>')
                continue
            sub = sub[sub[val_col].notna()]

            if key == 'ran':
                sub = self._ran_filter(sub)
                folder_blocks.append(self._build_ran(sub, layer, style_defs, style_seen, vis))
                continue

            # child visibility: for shown layers everything=1; for hidden layers
            # parent=0 but children(sub-folders/placemarks)=1 so toggling parent shows all
            child_vis = 1
            folder_blocks.append(
                self._build_grouped(sub, layer, gcols, style_defs, style_seen, vis, child_vis))

        parts = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">',
                 f'<Document><name>{html.escape(doc_name)}</name>']
        parts.extend(style_defs)
        parts.extend(folder_blocks)
        parts.append('</Document></kml>')
        return "\n".join(parts)

    def _ran_filter(self, sub):
        """RAN_Configuration points: RANConfiguration non-null AND at least one of
        the 14 measurement columns non-null."""
        cols = ['Radio_EARFCN', 'Radio_CarrierIndex', 'Radio_PhyCellId', 'Radio_RSRP',
                'PUSCH_PuschTxPower', 'NRRadio_NRARFCN', 'NRRadio_PCI', 'NRRadio_CarrierIndex',
                'NRRadio_RSRP', 'NRPUSCH_PUSCHTxPower', 'GSMRadio_ARFCN', 'GSMRadio_RxLevel',
                'WCDMARadio_UARFCN', 'WCDMARadio_RSCP']
        cond = pd.Series(False, index=sub.index)
        for c in cols:
            if c in sub.columns:
                cond = cond | sub[c].notna()
        return sub[cond]

    def _placemarks_for(self, rows, layer, style_defs, style_seen):
        key, name, shape, nr_dot, val_col, ci_mode, mode, pal_key, popup, vis, gcols = layer
        out = []
        for _, row in rows.iterrows():
            rgb = self._color(layer, row[val_col])
            icon = self._icon_ref(shape, rgb, nr_dot)
            sid = f"s_{_safe(icon)}"
            if sid not in style_seen:
                style_seen.add(sid); style_defs.append(self._style_block(sid, icon))
            out.append(self._placemark(row, sid, popup))
        return "".join(out)

    def _sorted_group_values(self, sub, col, layer=None):
        vals = [v for v in sub[col].dropna().unique()]
        if col in ('Radio_EARFCN', 'Neigh_DL_EARFCN'):
            key = _earfcn_sort_key
        elif col == 'NRRadio_NRARFCN':
            key = _nrarfcn_sort_key
        elif col == 'NRLTENL_ARFCN':
            # NR NCell layers use 5G NR raster; LN cell layers use LTE raster
            if layer is not None and str(layer[0]).startswith('nr_n_'):
                key = _nrarfcn_sort_key
            else:
                key = _earfcn_sort_key
        else:
            key = _pci_sort_key
        return sorted(vals, key=key)

    def _group_label(self, col, val):
        """Sub-folder label. For EARFCN/NRARFCN append band + frequency."""
        vv = int(float(val)) if str(val).replace('.', '').replace('-', '').isdigit() else val
        if col in ('Radio_EARFCN', 'Neigh_DL_EARFCN'):
            f, b = earfcn_to_dl(val)
            return f"EARFCN {vv} (B{b}, {f} MHz)" if f is not None else f"EARFCN {vv}"
        if col == 'NRRadio_NRARFCN':
            f, b = nrarfcn_to_dl(val)
            return f"NRARFCN {vv} ({b + ', ' if b else ''}{f} MHz)" if f is not None else f"NRARFCN {vv}"
        # PCI-like
        return f"PCI {vv}"

    def _build_grouped(self, sub, layer, gcols, style_defs, style_seen, vis, child_vis):
        name = layer[1]
        if sub.empty:
            return f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility></Folder>'
        if not gcols:
            body = self._placemarks_for(sub, layer, style_defs, style_seen)
            return f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility>{body}</Folder>'
        # NRLTENL_ARFCN band/freq: choose NR vs LTE by layer key
        inner = self._build_group_level(sub, layer, gcols, 0, style_defs, style_seen, child_vis)
        return f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility>{inner}</Folder>'

    def _build_group_level(self, sub, layer, gcols, lvl, style_defs, style_seen, child_vis):
        col = gcols[lvl]
        if col not in sub.columns:
            return self._placemarks_for(sub, layer, style_defs, style_seen)
        blocks = []
        for val in self._sorted_group_values(sub, col, layer):
            part = sub[sub[col] == val]
            if part.empty:
                continue
            label = self._group_level_label(layer, col, val)
            if lvl + 1 < len(gcols):
                inner = self._build_group_level(part, layer, gcols, lvl + 1,
                                                style_defs, style_seen, child_vis)
            else:
                inner = self._placemarks_for(part, layer, style_defs, style_seen)
            blocks.append(f'<Folder><name>{html.escape(label)}</name>'
                          f'<visibility>{child_vis}</visibility>{inner}</Folder>')
        return "".join(blocks)

    def _group_level_label(self, layer, col, val):
        # NRLTENL_ARFCN: NR NCell layers are 5G NR raster, LN cell layers are LTE raster
        if col == 'NRLTENL_ARFCN':
            key = layer[0]
            vv = int(float(val)) if str(val).replace('.', '').replace('-', '').isdigit() else val
            if key.startswith('nr_n_'):
                f, b = nrarfcn_to_dl(val)
                return f"NRARFCN {vv} ({b + ', ' if b else ''}{f} MHz)" if f is not None else f"NRARFCN {vv}"
            else:
                f, b = earfcn_to_dl(val)
                return f"EARFCN {vv} (B{b}, {f} MHz)" if f is not None else f"EARFCN {vv}"
        return self._group_label(col, val)

    def _build_ran(self, sub, layer, style_defs, style_seen, vis):
        name = layer[1]
        if sub.empty:
            return f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility></Folder>'
        blocks = []
        present = [g for g in RAN_SUBGROUP_ORDER if (sub['RANConfiguration'] == g).any()]
        # include any RAN values not in the fixed list, appended at the end
        extra = [v for v in sub['RANConfiguration'].dropna().unique() if v not in RAN_SUBGROUP_ORDER]
        for g in present + sorted(extra):
            part = sub[sub['RANConfiguration'] == g]
            if part.empty:
                continue
            body = self._placemarks_for(part, layer, style_defs, style_seen)
            blocks.append(f'<Folder><name>{html.escape(str(g))}</name>'
                          f'<visibility>1</visibility>{body}</Folder>')
        return f'<Folder><name>{html.escape(name)}</name><visibility>{vis}</visibility>{"".join(blocks)}</Folder>'

    def _build_event(self, gc, style_defs, style_seen):
        has_e = 'Event_EventGroup' in gc.columns
        has_a = 'ATE_EventTopGroup' in gc.columns
        if not has_e and not has_a:
            return '<Folder><name>Event</name><visibility>0</visibility></Folder>'
        eg = gc['Event_EventGroup'] if has_e else pd.Series([None] * len(gc), index=gc.index)
        ag = gc['ATE_EventTopGroup'] if has_a else pd.Series([None] * len(gc), index=gc.index)
        keep = gc[eg.notna() | ag.notna()]
        # group by resolved group name
        subfolders = {g: [] for g in EVENT_GROUP_ORDER}
        for idx, row in keep.iterrows():
            grp = _event_group(row.get('Event_EventGroup'), row.get('ATE_EventTopGroup'))
            rgb = _event_color(row.get('Event_EventGroup'), row.get('ATE_EventTopGroup'))
            icon = self._icon_ref('hexagon', rgb, False)
            sid = f"s_{_safe(icon)}"
            if sid not in style_seen:
                style_seen.add(sid); style_defs.append(self._style_block(sid, icon))
            subfolders[grp].append(self._placemark(row, sid, POPUP_EVENT))
        inner = []
        for g in EVENT_GROUP_ORDER:
            inner.append(f'<Folder><name>{g}</name><visibility>0</visibility>'
                         + "".join(subfolders[g]) + '</Folder>')
        return '<Folder><name>Event</name><visibility>0</visibility>' + "".join(inner) + '</Folder>'

    def _build_l3(self, gc, style_defs, style_seen):
        if 'L3_Layer' not in gc.columns:
            return '<Folder><name>L3_Signaling</name><visibility>0</visibility></Folder>'
        keep = gc[gc['L3_Layer'].notna()]
        subfolders = {g: [] for g in L3_GROUP_ORDER}
        for idx, row in keep.iterrows():
            grp, rgb = _l3_group_color(row['L3_Layer'])
            icon = self._icon_ref('diamond', rgb, False)
            sid = f"s_{_safe(icon)}"
            if sid not in style_seen:
                style_seen.add(sid); style_defs.append(self._style_block(sid, icon))
            subfolders[grp].append(self._placemark(row, sid, POPUP_L3))
        inner = []
        for g in L3_GROUP_ORDER:
            inner.append(f'<Folder><name>{g}</name><visibility>0</visibility>'
                         + "".join(subfolders[g]) + '</Folder>')
        return '<Folder><name>L3_Signaling</name><visibility>0</visibility>' + "".join(inner) + '</Folder>'

    def _build_direction(self, gc, style_defs, style_seen):
        pts = gc.dropna(subset=['_ts']).sort_values('_ts')
        if pts.empty:
            return '<Folder><name>Direction</name><visibility>0</visibility></Folder>'
        # unique ordered list of rows (keep all, but track coordinates)
        rows = pts.to_dict('records')
        n = len(rows)
        coords = [(r['Latitude'], r['Longitude']) for r in rows]
        pms = []
        i = 0
        while i < n:
            if i == 0 or i % 8 == 0:
                # find 4th subsequent point with different coordinates
                base = coords[i]
                diff_count = 0
                target = None
                j = i + 1
                while j < n:
                    if coords[j] != base:
                        diff_count += 1
                        if diff_count == 4:
                            target = coords[j]
                            break
                    j += 1
                if target is not None:
                    hdg = _bearing(base[0], base[1], target[0], target[1])
                    rgb = (0, 0, 0)
                    icon = self._icon_ref('arrow', rgb, False)
                    sid = f"s_dir_{int(hdg)}_{_safe(icon)}"
                    if sid not in style_seen:
                        style_seen.add(sid)
                        style_defs.append(self._style_block(sid, icon, heading=hdg))
                    # drawOrder high so arrows render on top
                    pms.append(self._placemark(rows[i], sid, POPUP_PCELL, order=1000, altitude=3))
            i += 1
        return ('<Folder><name>Direction</name><visibility>0</visibility>'
                + "".join(pms) + '</Folder>')

    def write_kmz(self, kml_str, path):
        used = {name for name in self.icons if f"<href>{name}</href>" in kml_str}
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('doc.kml', kml_str)
            for fname in used:
                z.writestr(fname, self.icons[fname])


def run_kmz_export(consolidated_csv, config_path, output_dir):
    if not _PIL_OK:
        log.error("Pillow not available; cannot generate KMZ icons.")
        return
    from radiologs_rca_aggregation import load_config
    cfg = load_config(config_path)
    rsrp_low_lte = cfg['LTE']['RSRP_Low_dBm']
    rsrp_low_nr = cfg['NR']['RSRP_Low_dBm']

    log.info(f"Reading Consolidated: {consolidated_csv}")
    df = pd.read_csv(consolidated_csv, low_memory=False)
    log.info(f"  Shape: {df.shape}")

    kmz_dir = os.path.join(output_dir, 'KMZ_EXPORT')
    os.makedirs(kmz_dir, exist_ok=True)

    exp = KmzExporter(df, rsrp_low_lte, rsrp_low_nr)

    n_written = 0
    n_skipped = 0
    for (join_id, ue), g in df.groupby(['JoinID', 'UE']):
        gc = g[g['Latitude'].notna() & g['Longitude'].notna()]
        if gc.empty:
            n_skipped += 1
            continue
        campaign = _nosep(g['Campaign'].dropna().iloc[0]) if g['Campaign'].notna().any() else 'NA'
        operator = _nosep(g['Operator'].dropna().iloc[0]) if g['Operator'].notna().any() else 'NA'
        stype = _nosep(g['Session_Type'].dropna().iloc[0]) if g['Session_Type'].notna().any() else 'NA'
        # date+hour from File_Name: YYYY-MM-DD-HH -> YYYYMMDD-HH
        dh = 'NA'
        fn = g['File_Name'].dropna()
        if not fn.empty:
            s = str(fn.iloc[0])
            dh = f"{s[0:4]}{s[5:7]}{s[8:10]}-{s[11:13]}"
        if str(ue) == 'Data':
            name = f"{campaign}_Data_{operator}_{stype}_{dh}_{join_id}_D"
        else:
            name = f"{campaign}_Voice_{operator}_{stype}_{dh}_{join_id}_{ue}"
        kml_str = exp.build_kml(g, name)
        exp.write_kmz(kml_str, os.path.join(kmz_dir, name + '.kmz'))
        n_written += 1

    log.info(f"KMZ export complete: {n_written} files in {kmz_dir} "
             f"({n_skipped} groups skipped - no coordinates)")
    return kmz_dir


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='RCA KMZ Export')
    ap.add_argument('--input', required=True)
    ap.add_argument('--config', default=None)
    ap.add_argument('--output-dir', '-d', required=True)
    args = ap.parse_args()
    base = os.path.dirname(os.path.abspath(__file__))
    cfg = args.config or os.path.join(base, 'radiologs_rca_config.json')
    run_kmz_export(args.input, cfg, args.output_dir)
