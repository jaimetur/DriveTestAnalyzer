"""
RCA Automation — SQC Log File Parser
=====================================
Parses SmartBenchmarker .sqc log files → extracts radio metrics → Consolidated Dataset CSV.

Architecture:
  SQC (ZIP) → SQZ (ZIP) → .mf (SQLite) → Message table → parse by MessageType → DataFrame → CSV

Supported Fact Tables:
  1. FactL3Messages               (MsgType 6200, 6201, 6600, 6601)
  2. FactLTERadio                  (MsgType 6206 PCell, 6208 SCells)
  3. FactLTEPUSCHStatCarrier        (MsgType 6214 PCell, 6218 SCells)
  4. FactLTEPDSCHStatCarrier        (MsgType 6210)
  5. FactLTENeighbors               (MsgType 6207)
  6. FactNR5GRadio                  (MsgType 6604)
  7. FactNR5GPUSCHStatCarrier        (MsgType 6616)
  8. FactNR5GPDSCHStatCarrier        (MsgType 6611/6612)
  9. FactNR5GLTENeighborList         (MsgType 6605 NR + 6207 LTE)
 10. FactNR5GRRCState                (MsgType 6608)
 11. FactNR5GBeamReportMeasurement   (MsgType 6615, JSON)

Target operators: VDF (Vodafone UK), H3G (3UK)
Target UEs: Voice A, Voice B (MVP); Data (future)
"""

import zipfile
import sqlite3
import os
import io
import json
import datetime
import tempfile
import logging
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

OLE_EPOCH = datetime.datetime(1899, 12, 30)

# MessageType → FactTable mapping
# L3 Messages
MSGTYPE_LTE_RRC   = 6200   # FactL3Messages, Layer=LTE-RRC
MSGTYPE_LTE_NAS   = 6201   # FactL3Messages, Layer=LTE-NAS
MSGTYPE_NR_RRC    = 6600   # FactL3Messages, Layer=5GNR-RRC
MSGTYPE_NR_NAS    = 6601   # FactL3Messages, Layer=5G-NAS
MSGTYPE_SIP       = 100050 # FactL3Messages, Layer=SIP

# Call Session
MSGTYPE_CALL_STATE   = 100   # FactCallSession: IDLE/CALL/DATA
MSGTYPE_CALL_RESULT  = 102   # FactCallSession: Completed/Failed/Dropped + cause
MSGTYPE_CALL_TYPE    = 106   # FactCallSession: MOC/MTC, Intrusive, WhatsApp
MSGTYPE_CALL_NAME    = 112   # FactCallSession: session name
MSGTYPE_CALL_TECH    = 114   # FactCallSession: VoLTE/VoNR/WhatsApp

# LTE Radio
MSGTYPE_LTE_RADIO_PCELL  = 6206   # FactLTERadio, CarrierIndex=0
MSGTYPE_LTE_RADIO_SCELL  = 6208   # FactLTERadio, CarrierIndex>=1

# LTE PUSCH
MSGTYPE_LTE_PUSCH_PCELL  = 6214   # FactLTEPUSCHStatisticsCarrier, per-subframe (CarrierIndex=0)
MSGTYPE_LTE_PUSCH_SCELL  = 6218   # FactLTEPUSCHStatisticsCarrier, per-subframe (CarrierIndex>=1)
MSGTYPE_LTE_PUSCH_AGG    = 6217   # FactLTEPUSCHStatisticsCarrier, aggregated (41 fields, with modulation)

# LTE Neighbors
MSGTYPE_LTE_NEIGHBORS    = 6207   # FactLTENeighbors

# NR Radio
MSGTYPE_NR_RADIO         = 6604   # FactNR5GRadio (PCell + SCells)

# NR PUSCH
MSGTYPE_NR_PUSCH         = 6616   # FactNR5GPUSCHStatisticsCarrier

# NR Neighbor List (NR neighbors)
MSGTYPE_NR_NEIGHBORLIST  = 6605   # FactNR5GLTENeighborList (Technology=5G NR)
# LTE neighbors for NR cells reuse 6207  (Technology=LTE)

# NR RRC State
MSGTYPE_NR_RRC_STATE     = 6608   # FactNR5GRRCState

# LTE RRC State
MSGTYPE_LTE_RRC_STATE    = 6240   # FactLTERRCState

# NR Beam Report
MSGTYPE_NR_BEAM          = 6615   # FactNR5GBeamReportMeasurement (JSON)

# Events
MSGTYPE_FACT_EVENT       = 6910   # FactEvent (CSV, can have multiple events per row)
MSGTYPE_ADV_TRIGGER      = 6911   # FactAdvancedTriggerEvent (JSON)

# LTE Cell Info
MSGTYPE_LTE_CELLINFO     = 6203   # FactLTECellInfo (CSV with ECI, TAC, MCC, MNC)

# GSM / WCDMA (legacy RAT) radio measurements
MSGTYPE_GSM_RADIO        = 2030   # FactGSMRadio (GSM serving radio: RxLevel, TxPower)
MSGTYPE_CELL_INFO_COMPACT = 1000116  # compact serving cell identity (RAT code in f3:
                                     # 2=GSM, 4=LTE, 6=EN-DC); used for GSM/WCDMA identity
MSGTYPE_WCDMA_RADIO      = 2040   # FactWCDMARadio (WCDMA serving radio) - verify per market

# RAN Configuration
MSGTYPE_RAN_CONFIG_JSON  = 1000191

# Radio Technology
MSGTYPE_RADIO_TECHNOLOGY = 1043    # RadioTechnology string (e.g., "5G-NR", "LTE", "LTE-CA")

# GPS Position
MSGTYPE_GPS              = 1001    # GPS coordinates (Lat, Lon, altitude, speed, etc.)

# Future: PDSCH (now included in MVP)
MSGTYPE_LTE_PDSCH        = 6210   # FactLTEPDSCHStatisticsCarrier
MSGTYPE_NR_PDSCH_V1      = 6611   # FactNR5GPDSCHStatisticsCarrier (version 1)
MSGTYPE_NR_PDSCH_V6      = 6612   # FactNR5GPDSCHStatisticsCarrier (version 6)

# All MsgTypes we need to extract from .mf
MVP_MSGTYPES = [
    MSGTYPE_LTE_RRC, MSGTYPE_LTE_NAS, MSGTYPE_NR_RRC, MSGTYPE_NR_NAS, MSGTYPE_SIP,
    MSGTYPE_CALL_STATE, MSGTYPE_CALL_RESULT, MSGTYPE_CALL_TYPE, MSGTYPE_CALL_NAME, MSGTYPE_CALL_TECH,
    MSGTYPE_LTE_RADIO_PCELL, MSGTYPE_LTE_RADIO_SCELL,
    MSGTYPE_LTE_PUSCH_PCELL, MSGTYPE_LTE_PUSCH_SCELL, MSGTYPE_LTE_PUSCH_AGG,
    MSGTYPE_LTE_NEIGHBORS,
    MSGTYPE_NR_RADIO,
    MSGTYPE_NR_PUSCH,
    MSGTYPE_NR_NEIGHBORLIST,
    MSGTYPE_NR_RRC_STATE,
    MSGTYPE_LTE_RRC_STATE,
    MSGTYPE_NR_BEAM,
    MSGTYPE_FACT_EVENT,
    MSGTYPE_ADV_TRIGGER,
    MSGTYPE_LTE_CELLINFO,
    MSGTYPE_RAN_CONFIG_JSON,
    MSGTYPE_RADIO_TECHNOLOGY,
    MSGTYPE_GPS,
    MSGTYPE_LTE_PDSCH,
    MSGTYPE_NR_PDSCH_V1, MSGTYPE_NR_PDSCH_V6,
    MSGTYPE_GSM_RADIO, MSGTYPE_CELL_INFO_COMPACT, MSGTYPE_WCDMA_RADIO,
]

# Default target operators and test types
DEFAULT_OPERATORS = ['VDF', 'H3G']
DEFAULT_TEST_TYPES = ['Voice A', 'Voice B']

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("radiologs_rca_parser")


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------

def ole_to_datetime(ole_date: float) -> Optional[datetime.datetime]:
    """Convert OLE Automation Date to Python datetime."""
    if ole_date is None or ole_date <= 0:
        return None
    return OLE_EPOCH + datetime.timedelta(days=ole_date)


def safe_float(val: str) -> Optional[float]:
    """Convert string to float, return None if empty/invalid."""
    if val is None or val == '':
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def safe_int(val: str) -> Optional[int]:
    """Convert string to int, return None if empty/invalid."""
    if val is None or val == '':
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        # Try float → int for values like "15.0"
        try:
            return int(float(val))
        except (ValueError, TypeError):
            return None


def csv_fields(data) -> list:
    """Split MessageData (str or bytes) into CSV fields."""
    if data is None:
        return []
    if isinstance(data, bytes):
        try:
            data = data.decode('utf-8')
        except UnicodeDecodeError:
            return []
    return data.split(',')


# ---------------------------------------------------------------------------
# SQC / SQZ / MF extraction
# ---------------------------------------------------------------------------

@dataclass
class MfFile:
    """Represents an extracted .mf file with its metadata."""
    path: str                    # Path to extracted .mf file on disk
    sqz_name: str                # Original SQZ filename
    operator_folder: str         # e.g., "BM3 VDF UK Voice A"
    operator: str                # e.g., "VDF"
    test_type: str               # e.g., "Voice A", "Voice B", "Data", "VoNR A"
    leg: str                     # "A", "B", or "S" (data)
    mf_basename: str             # .mf filename without path
    temp_dir: str                # Temp directory holding the extracted file


def list_sqz_files(sqc_path: str) -> list:
    """List all .sqz files inside an SQC archive with their metadata."""
    result = []
    with zipfile.ZipFile(sqc_path, 'r') as sqc:
        for info in sqc.infolist():
            if info.filename.endswith('.sqz'):
                folder = info.filename.split('/')[0]
                parts = folder.split(' ')
                # Parse folder name: "BM3 VDF UK Voice A" → operator=VDF, test=Voice A
                if len(parts) >= 4:
                    operator = parts[1]
                    test_type = ' '.join(parts[3:])
                else:
                    operator = folder
                    test_type = "Unknown"
                # Leg from sqz filename suffix: -A.sqz, -B.sqz, -S.sqz
                sqz_basename = os.path.basename(info.filename)
                if sqz_basename.endswith('-A.sqz'):
                    leg = 'A'
                elif sqz_basename.endswith('-B.sqz'):
                    leg = 'B'
                elif sqz_basename.endswith('-S.sqz'):
                    leg = 'S'
                else:
                    leg = '?'
                result.append({
                    'sqz_name': info.filename,
                    'folder': folder,
                    'operator': operator,
                    'test_type': test_type,
                    'leg': leg,
                    'size': info.file_size,
                })
    return result


def extract_mf_from_sqc(sqc_path: str, sqz_name: str, output_dir: str) -> MfFile:
    """
    Extract a specific .sqz from .sqc, then extract the .mf from inside the .sqz.
    Returns MfFile with path to the extracted SQLite database.
    """
    os.makedirs(output_dir, exist_ok=True)

    # Step 1: Extract .sqz from .sqc
    with zipfile.ZipFile(sqc_path, 'r') as sqc:
        sqz_data = sqc.read(sqz_name)

    # Step 2: Extract .mf from .sqz (in-memory)
    sqz_stream = io.BytesIO(sqz_data)
    mf_path = None
    mf_basename = None
    with zipfile.ZipFile(sqz_stream, 'r') as sqz:
        for info in sqz.infolist():
            if info.filename.endswith('.mf'):
                mf_basename = os.path.basename(info.filename)
                mf_path = os.path.join(output_dir, mf_basename)
                with open(mf_path, 'wb') as f:
                    f.write(sqz.read(info.filename))
                break

    if mf_path is None:
        raise FileNotFoundError(f"No .mf file found inside {sqz_name}")

    folder = sqz_name.split('/')[0]
    parts = folder.split(' ')
    operator = parts[1] if len(parts) >= 2 else folder
    test_type = ' '.join(parts[3:]) if len(parts) >= 4 else "Unknown"
    sqz_basename = os.path.basename(sqz_name)
    leg = 'A' if sqz_basename.endswith('-A.sqz') else \
          'B' if sqz_basename.endswith('-B.sqz') else \
          'S' if sqz_basename.endswith('-S.sqz') else '?'

    return MfFile(
        path=mf_path,
        sqz_name=sqz_name,
        operator_folder=folder,
        operator=operator,
        test_type=test_type,
        leg=leg,
        mf_basename=mf_basename,
        temp_dir=output_dir,
    )


# ---------------------------------------------------------------------------
# Raw message extraction from .mf SQLite
# ---------------------------------------------------------------------------

def extract_messages(mf_path: str, msg_types: list) -> pd.DataFrame:
    """
    Extract messages from .mf SQLite for the specified MessageTypes.
    Returns DataFrame with columns: MessageType, MessageData, Timestamp, MeasurementID.
    """
    placeholders = ','.join(['?'] * len(msg_types))
    sql = f"""
        SELECT MessageType, MessageData, TimeStampCreated, MeasurementID
        FROM Message
        WHERE MessageType IN ({placeholders})
        ORDER BY TimeStampCreated
    """
    conn = sqlite3.connect(mf_path)
    try:
        rows = conn.execute(sql, msg_types).fetchall()
    finally:
        conn.close()

    df = pd.DataFrame(rows, columns=['MessageType', 'MessageData', 'OleTimestamp', 'MeasurementID'])
    # Convert OLE timestamps
    df['Timestamp'] = df['OleTimestamp'].apply(ole_to_datetime)
    return df


def get_device_info(mf_path: str) -> dict:
    """Extract device information from .mf SQLite."""
    conn = sqlite3.connect(mf_path)
    try:
        row = conn.execute("SELECT ID, Config FROM Device LIMIT 1").fetchone()
        if row is None:
            return {}
        device_id = row[0]
        config_xml = row[1] or ''
        # Parse key fields from XML config
        import xml.etree.ElementTree as ET
        info = {'DeviceID': device_id}
        try:
            root = ET.fromstring(config_xml)
            mobile = root.find('.//Mobile')
            if mobile is not None:
                info['IMEI'] = mobile.findtext('Imei', '')
                info['IMSI'] = mobile.findtext('Imsi', '')
                info['MSISDN'] = mobile.findtext('Subscriber', '')
            device = root.find('.//Device')
            if device is not None:
                info['Manufacturer'] = device.findtext('Manufacturer', '')
                info['Model'] = device.findtext('Model', '')
        except ET.ParseError:
            pass
        return info
    finally:
        conn.close()


def get_pcm_info(mf_path: str) -> dict:
    """Extract PCM/Unit info from .mf."""
    conn = sqlite3.connect(mf_path)
    try:
        row = conn.execute("SELECT Configuration FROM PCM LIMIT 1").fetchone()
        if row is None:
            return {}
        import xml.etree.ElementTree as ET
        info = {}
        try:
            root = ET.fromstring(row[0])
            unit = root.find('.//Unit')
            if unit is not None:
                info['UnitName'] = unit.findtext('Name', '')
                info['SystemName'] = unit.findtext('SystemName', '')
                info['SWVersion'] = unit.findtext('SWVersion', '')
        except ET.ParseError:
            pass
        return info
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# MessageType Parsers — each returns a list of dicts (rows)
# ---------------------------------------------------------------------------

# ----- FactL3Messages -----

def parse_l3_lte_rrc(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6200 -> FactL3Messages (Layer=LTE-RRC).
    f[3]=PCI, f[4]=EARFCN, f[8]=SimpleMsgName, f[9]=HexPayload"""
    msg_name = fields[8] if len(fields) > 8 else None
    # Direction from message name (Request/Complete = UL, Setup/Command/Release = DL)
    ul_msgs = {'RRCConnectionRequest','RRCConnectionSetupComplete','RRCConnectionReconfigurationComplete',
               'SecurityModeComplete','MeasurementReport','ULInformationTransfer','UECapabilityInformation',
               'RRCConnectionReestablishmentRequest','RRCConnectionReestablishmentComplete'}
    dl_msgs = {'RRCConnectionSetup','RRCConnectionReconfiguration','RRCConnectionRelease',
               'SecurityModeCommand','DLInformationTransfer','UECapabilityEnquiry','Paging',
               'SystemInformationBlockType1','SystemInformation',
               'RRCConnectionReestablishment'}
    direction = 'UL' if msg_name in ul_msgs else 'DL' if msg_name in dl_msgs else None
    return {
        'L3_FullDate': ts,
        'L3_Layer': 'LTE-RRC',
        'L3_Direction': direction,
        'L3_SimpleMsgName': msg_name,
        'L3_ARFCN': safe_int(fields[4]) if len(fields) > 4 else None,
        'L3_PCI': safe_int(fields[3]) if len(fields) > 3 else None,
        'L3_HexPayload': fields[9] if len(fields) > 9 else None,
    }


def parse_l3_lte_nas(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6201 -> FactL3Messages (Layer=LTE-NAS).
    f[0]=Direction(U/D), f[4]=Protocol, f[6]=SimpleMsgName, f[7]=HexPayload"""
    return {
        'L3_FullDate': ts,
        'L3_Layer': 'LTE-NAS',
        'L3_Direction': fields[0] if len(fields) > 0 else None,
        'L3_SimpleMsgName': fields[6] if len(fields) > 6 else None,
        'L3_HexPayload': fields[7] if len(fields) > 7 else None,
    }


def parse_l3_nr_rrc(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6600 -> FactL3Messages (Layer=5GNR-RRC).
    f[5]=PCI, f[6]=NRARFCN, f[10]=SimpleMsgName, f[12]=HexPayload"""
    msg_name = fields[10] if len(fields) > 10 else None
    ul_msgs = {'RRCSetupRequest','RRCSetupComplete','RRCReconfigurationComplete',
               'SecurityModeComplete','MeasurementReport','ULInformationTransfer',
               'UECapabilityInformation','RRCReestablishmentRequest','RRCReestablishmentComplete'}
    dl_msgs = {'RRCSetup','RRCReconfiguration','RRCRelease','SecurityModeCommand',
               'DLInformationTransfer','UECapabilityEnquiry','Paging','MIB','SIB1','SIB2',
               'SIB4','SIB5','SystemInformation','MobilityFromNRCommand','RadioBearerConfig',
               'RRCReestablishment'}
    direction = 'UL' if msg_name in ul_msgs else 'DL' if msg_name in dl_msgs else None
    return {
        'L3_FullDate': ts,
        'L3_Layer': '5GNR-RRC',
        'L3_Direction': direction,
        'L3_SimpleMsgName': msg_name,
        'L3_ARFCN': safe_int(fields[6]) if len(fields) > 6 else None,
        'L3_PCI': safe_int(fields[5]) if len(fields) > 5 else None,
        'L3_HexPayload': fields[12] if len(fields) > 12 else None,
    }


def parse_l3_nr_nas(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6601 -> FactL3Messages (Layer=5G-NAS).
    f[4]=direction(1=DL,2=UL), f[8]=SimpleMsgName, f[9]=HexPayload"""
    msg_name = fields[8] if len(fields) > 8 else None
    # Direction from field or message name
    dir_code = safe_int(fields[4]) if len(fields) > 4 else None
    if dir_code == 1:
        direction = 'DL'
    elif dir_code == 2:
        direction = 'UL'
    else:
        # Fallback: determine by message name
        ul_msgs = {'Service request', 'Registration request', 'Registration complete',
                    'Authentication response', 'Security mode complete', 'Identity response',
                    'Configuration update complete', 'Deregistration request (UE originating)',
                    'UL NAS transport', 'PDU session establishment request',
                    'PDU session modification request', 'PDU session release request',
                    'PDU session release complete'}
        dl_msgs = {'Service accept', 'Registration accept', 'Authentication request',
                   'Security mode command', 'Identity request', 'Configuration update command',
                   'DL NAS transport', 'PDU session establishment accept',
                   'PDU session establishment reject', 'PDU session modification command',
                   'PDU session modification complete', 'PDU session release command'}
        direction = 'UL' if msg_name in ul_msgs else 'DL' if msg_name in dl_msgs else None
    return {
        'L3_FullDate': ts,
        'L3_Layer': '5G-NAS',
        'L3_Direction': direction,
        'L3_SimpleMsgName': msg_name,
        'L3_HexPayload': fields[9] if len(fields) > 9 else None,
    }


def parse_l3_sip(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 100050 -> FactL3Messages (Layer=SIP).
    f[0]=Direction(1=UL,0=DL), f[3]=ResponseCode, f[5]=hex(CallID), f[6]=hex(SIPText)"""
    direction = 'UL' if fields[0] == '1' else 'DL' if fields[0] == '0' else fields[0] if len(fields) > 0 else None
    response_code = safe_int(fields[3]) if len(fields) > 3 else None

    # Decode hex Call-ID to ASCII
    sip_call_id = None
    if len(fields) > 5 and fields[5]:
        try:
            sip_call_id = bytes.fromhex(fields[5]).decode('ascii', errors='replace')
        except (ValueError, UnicodeDecodeError):
            sip_call_id = fields[5]

    # Decode hex SIP text to extract SimpleMsgName
    simple_msg_name = None
    sip_response = None
    hex_payload = fields[6] if len(fields) > 6 else None
    if hex_payload:
        try:
            sip_text = bytes.fromhex(hex_payload).decode('ascii', errors='replace')
            first_line = sip_text.split('\r\n')[0] if '\r\n' in sip_text else sip_text.split('\n')[0]
            # SIP request: "INVITE sip:..." or response: "SIP/2.0 200 OK"
            if first_line.startswith('SIP/'):
                parts = first_line.split(' ', 2)
                if len(parts) >= 3:
                    sip_response = parts[1]
                    simple_msg_name = f"{parts[1]} {parts[2]}"
                else:
                    simple_msg_name = first_line
            else:
                method = first_line.split(' ')[0]
                simple_msg_name = method
        except (ValueError, UnicodeDecodeError):
            pass

    combined = None
    if simple_msg_name and sip_response:
        combined = f"{simple_msg_name}"
    elif simple_msg_name:
        combined = simple_msg_name

    return {
        'L3_FullDate': ts,
        'L3_Layer': 'SIP',
        'L3_Direction': direction,
        'L3_SimpleMsgName': simple_msg_name,
        'L3_SIPCallId': sip_call_id,
        'L3_SIPResponse': str(response_code) if response_code and response_code > 0 else None,
        'L3_CombinedMsgNameSIPResponse': combined,
        'L3_HexPayload': hex_payload,
    }


# ----- FactCallSession -----

def parse_call_state(data: str, ts: datetime.datetime) -> dict:
    """Parse MsgType 100 -> FactCallSession state (IDLE/CALL/DATA)."""
    return {'CallSession_FullDate': ts, 'CallSession_State': data.strip() if data else None}


def parse_call_result(data, ts: datetime.datetime) -> dict:
    """Parse MsgType 102 -> FactCallSession result (binary: two length-prefixed strings)."""
    if isinstance(data, str):
        try:
            data = data.encode('latin-1')
        except (UnicodeEncodeError, AttributeError):
            return {'CallSession_FullDate': ts}
    if not data or len(data) < 40:
        return {'CallSession_FullDate': ts}
    try:
        # Field 1: length byte at offset 4, string follows
        len1 = data[4]
        result_str = data[5:5+len1].decode('ascii', errors='replace').strip('\x00')
        # Field 2: length byte at offset 37, string follows
        len2 = data[37]
        cause_str = data[38:38+len2].decode('ascii', errors='replace').strip('\x00')
        return {
            'CallSession_FullDate': ts,
            'CallSession_Result': result_str if result_str else None,
            'CallSession_Cause': cause_str if cause_str else None,
        }
    except (IndexError, UnicodeDecodeError):
        return {'CallSession_FullDate': ts}


def parse_call_type(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 106 -> FactCallSession type (MOC/MTC, Intrusive, WhatsApp)."""
    return {
        'CallSession_FullDate': ts,
        'CallSession_Direction': fields[0] if len(fields) > 0 else None,
        'CallSession_TestMode': fields[1] if len(fields) > 1 else None,
        'CallSession_App': fields[2] if len(fields) > 2 else None,
    }


def parse_call_name(data: str, ts: datetime.datetime) -> dict:
    """Parse MsgType 112 -> FactCallSession name."""
    return {'CallSession_FullDate': ts, 'CallSession_SessionName': data.strip() if data else None}


def parse_call_tech(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 114 -> FactCallSession technology (VoLTE/VoNR/WhatsApp)."""
    return {
        'CallSession_FullDate': ts,
        'CallSession_Technology': fields[1] if len(fields) > 1 else None,
    }


# ----- FactLTERadio -----

def parse_lte_radio_pcell(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6206 -> FactLTERadio (PCell, CarrierIndex=0).
    25 fields: f[0]=CI(empty), f[1]=EARFCN, f[2]=PCI, f[3]=RSRP, f[4]=RSRQ,
    f[5]=RSSI, f[6]=DLBandWidth, f[7]=ULBandWidth, ..., f[9]=SCCIndex"""
    return {
        'Radio_FullDate': ts,
        'Radio_CarrierIndex': 0,
        'Radio_SCCIndex': safe_int(fields[9]) if len(fields) > 9 else 0,
        'Radio_EARFCN': safe_int(fields[1]) if len(fields) > 1 else None,
        'Radio_PhyCellId': safe_int(fields[2]) if len(fields) > 2 else None,
        'Radio_RSRP': safe_float(fields[3]) if len(fields) > 3 else None,
        'Radio_RSRQ': safe_float(fields[4]) if len(fields) > 4 else None,
        'Radio_RSSI': safe_float(fields[5]) if len(fields) > 5 else None,
        'Radio_SINR': safe_float(fields[6]) if len(fields) > 6 else None,
        'Radio_DLBandWidth': safe_float(fields[6]) if len(fields) > 6 else None,
        'Radio_ULBandWidth': safe_float(fields[7]) if len(fields) > 7 else None,
    }


def parse_lte_radio_scell(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6208 → FactLTERadio (SCell, CarrierIndex>=1)."""
    # Fields: f[0]=CarrierIndex, f[1]=?, f[2]=EARFCN, f[3]=PCI, f[4]=RSRP,
    #         f[5]=RSRQ, f[6]=RSSI, f[7]=SINR, ...
    return {
        'Radio_FullDate': ts,
        'Radio_CarrierIndex': safe_int(fields[0]) if len(fields) > 0 else None,
        'Radio_EARFCN': safe_int(fields[2]) if len(fields) > 2 else None,
        'Radio_PhyCellId': safe_int(fields[3]) if len(fields) > 3 else None,
        'Radio_RSRP': safe_float(fields[4]) if len(fields) > 4 else None,
        'Radio_RSRQ': safe_float(fields[5]) if len(fields) > 5 else None,
        'Radio_RSSI': safe_float(fields[6]) if len(fields) > 6 else None,
        'Radio_SINR': safe_float(fields[7]) if len(fields) > 7 else None,
    }


# ----- FactLTEPUSCHStatisticsCarrier -----

def parse_lte_pusch_pcell(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6214 -> FactLTEPUSCHStatisticsCarrier (PCell, 13 fields).
    Verified from raw data ranges:
    f[0]=NumRBs, f[1]=MCS(0-14), f[2]=NumLayers, f[3]=TBSize,
    f[9]=? , f[10]=PHR, f[11]=TxPower(-41..23 dBm), f[12]=PathLoss(75-142)."""
    return {
        'PUSCH_FullDate': ts,
        'PUSCH_CarrierIndex': 0,
        'PUSCH_NumRBs': safe_int(fields[0]) if len(fields) > 0 else None,
        'PUSCH_AvgMCS': safe_float(fields[1]) if len(fields) > 1 else None,
        'PUSCH_NumTBs': safe_int(fields[8]) if len(fields) > 8 else None,
        'PUSCH_PuschTxPower': safe_float(fields[11]) if len(fields) > 11 else None,
    }


def parse_lte_pusch_scell(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6218 -> FactLTEPUSCHStatisticsCarrier (SCell).
    Layout = CarrierIndex + 6214-style (f0=CarrierIndex, f2=MCS).
    NOTE: SCell 6218 has no reliable per-sample TxPower field, so
    PUSCH_PuschTxPower is intentionally NOT set here (PCell 6214 provides it)."""
    return {
        'PUSCH_FullDate': ts,
        'PUSCH_CarrierIndex': safe_int(fields[0]) if len(fields) > 0 else None,
        'PUSCH_AvgMCS': safe_float(fields[2]) if len(fields) > 2 else None,
    }


def parse_lte_pusch_agg(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6217 -> FactLTEPUSCHStatisticsCarrier aggregated (41 fields).
    Verified from raw data ranges (f0=CarrierIndex):
    f[4]=NumRBs(1-100), f[25]=AvgMCS(0-28),
    f[27]=NumQPSK, f[28]=Num16QAM, f[29]=Num64QAM, f[33]=Num256QAM.
    NOTE: aggregated 6217 has NO per-sample TxPower (that comes from 6214)."""
    num_qpsk = safe_int(fields[27]) if len(fields) > 27 else None
    num_16qam = safe_int(fields[28]) if len(fields) > 28 else None
    num_64qam = safe_int(fields[29]) if len(fields) > 29 else None
    num_256qam = safe_int(fields[33]) if len(fields) > 33 else None

    total_mod = sum(x for x in [num_qpsk, num_16qam, num_64qam, num_256qam] if x is not None)

    def rate(count):
        if count is not None and total_mod and total_mod > 0:
            return round(count / total_mod * 100.0, 4)
        return None

    return {
        'PUSCH_FullDate': ts,
        'PUSCH_CarrierIndex': safe_int(fields[0]) if len(fields) > 0 else None,
        'PUSCH_BytesTransferred': safe_int(fields[6]) if len(fields) > 6 else None,
        'PUSCH_NumRBs': safe_int(fields[4]) if len(fields) > 4 else None,
        'PUSCH_AvgMCS': safe_float(fields[25]) if len(fields) > 25 else None,
        'PUSCH_NumTBs': safe_int(fields[1]) if len(fields) > 1 else None,
        'PUSCH_NumQPSK': num_qpsk,
        'PUSCH_Num16QAM': num_16qam,
        'PUSCH_Num64QAM': num_64qam,
        'PUSCH_Num256QAM': num_256qam,
        'PUSCH_QPSKRate': rate(num_qpsk),
        'PUSCH_QAM16Rate': rate(num_16qam),
        'PUSCH_QAM64Rate': rate(num_64qam),
        'PUSCH_QAM256Rate': rate(num_256qam),
    }


# ----- FactLTENeighbors -----

def parse_lte_neighbors(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6207 -> FactLTENeighbors (10 fields).
    f[0]=PCI, f[1]=CellType, f[2]=MeasIndex, f[3]=NumMeas, f[4]=RSRP,
    f[5]=RSRQ, f[6]=RSSI, f[7]=DL_EARFCN, f[8]=CarrierIndex, f[9]=SCCIndex"""
    return {
        'Neigh_FullDate': ts,
        'Neigh_PCI': safe_int(fields[0]) if len(fields) > 0 else None,
        'Neigh_RSRP': safe_float(fields[4]) if len(fields) > 4 else None,
        'Neigh_RSRQ': safe_float(fields[5]) if len(fields) > 5 else None,
        'Neigh_RSSI': safe_float(fields[6]) if len(fields) > 6 else None,
        'Neigh_DL_EARFCN': safe_int(fields[7]) if len(fields) > 7 else None,
        'Neigh_CarrierIndex': safe_int(fields[8]) if len(fields) > 8 else None,
        'Neigh_SCCIndex': safe_int(fields[9]) if len(fields) > 9 else None,
    }


# ----- FactNR5GRadio -----

def parse_nr_radio(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6604 -> FactNR5GRadio (22 fields).
    f[0]=?, f[1]=Interval, f[2]=PCI, f[3]=NRARFCN, f[4-5]=extra,
    f[6]=RSRP, f[7]=RSRQ, f[8]=SINR, f[9]=TimingAdvance,
    f[10]=CellType, f[11]=DetectedBeams, f[12]=NumNeighbors,
    f[13]=ServingBeamSSBIndex, f[14]=CSI_RSRP, f[15]=CSI_RSRQ, f[16]=CSI_SINR"""
    return {
        'NRRadio_FullDate': ts,
        'NRRadio_PCI': safe_int(fields[2]) if len(fields) > 2 else None,
        'NRRadio_NRARFCN': safe_int(fields[3]) if len(fields) > 3 else None,
        'NRRadio_CarrierIndex': safe_int(fields[13]) if len(fields) > 13 else None,
        'NRRadio_RSRP': safe_float(fields[6]) if len(fields) > 6 else None,
        'NRRadio_RSRQ': safe_float(fields[7]) if len(fields) > 7 else None,
        'NRRadio_SINR': safe_float(fields[8]) if len(fields) > 8 else None,
        'NRRadio_TimingAdvance': safe_float(fields[9]) if len(fields) > 9 else None,
        'NRRadio_CellType': safe_int(fields[10]) if len(fields) > 10 else None,
        'NRRadio_DetectedBeams': safe_int(fields[11]) if len(fields) > 11 else None,
        'NRRadio_NumNeighbors': safe_int(fields[12]) if len(fields) > 12 else None,
        'NRRadio_ServingBeamSSBIndex': safe_int(fields[13]) if len(fields) > 13 else None,
        'NRRadio_CSI_RSRP': safe_float(fields[14]) if len(fields) > 14 else None,
        'NRRadio_CSI_RSRQ': safe_float(fields[15]) if len(fields) > 15 else None,
        'NRRadio_CSI_SINR': safe_float(fields[16]) if len(fields) > 16 else None,
    }


# ----- FactNR5GPUSCHStatisticsCarrier -----

def parse_nr_pusch(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6616 -> FactNR5GPUSCHStatisticsCarrier (25 fields).
    Verified from raw data ranges:
    f[1]=BytesTransferred, f[2]=NumSlots(1-26), f[6]=SCS(15/30),
    f[7]=TxPower(-30..30 dBm), f[8]=Pathloss(73-140), f[10]=NumLayers(1-6),
    f[18]=AvgMCSIndex(0-31), f[5]=NumRBs."""
    return {
        'NRPUSCH_FullDate': ts,
        'NRPUSCH_CarrierIndex': 0,
        'NRPUSCH_BytesTransferred': safe_int(fields[1]) if len(fields) > 1 else None,
        'NRPUSCH_NumSlots': safe_int(fields[2]) if len(fields) > 2 else None,
        'NRPUSCH_PUSCHTxPower': safe_float(fields[7]) if len(fields) > 7 else None,
        'NRPUSCH_Pathloss': safe_float(fields[8]) if len(fields) > 8 else None,
        'NRPUSCH_AvgMCSIndex': safe_float(fields[18]) if len(fields) > 18 else None,
        'NRPUSCH_NumRBs': safe_int(fields[5]) if len(fields) > 5 else None,
        'NRPUSCH_NumTBs': safe_int(fields[2]) if len(fields) > 2 else None,
    }


# ----- FactNR5GLTENeighborList -----

def parse_nr_neighborlist(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6605 -> FactNR5GLTENeighborList (Technology=5G NR, 17 fields).
    f[0]=CellGroup, f[1]=PCI, ..., f[4]=NR_CellID, f[5]=NRARFCN,
    f[7]=SSBIndex, f[8]=Count, ..., f[14]=RSRP, f[15]=RSRQ"""
    return {
        'NRLTENL_FullDate': ts,
        'NRLTENL_Technology': '5G NR',
        'NRLTENL_PCI': safe_int(fields[4]) if len(fields) > 4 else None,
        'NRLTENL_ARFCN': safe_int(fields[5]) if len(fields) > 5 else None,
        'NRLTENL_RSRP': safe_float(fields[14]) if len(fields) > 14 else None,
        'NRLTENL_RSRQ': safe_float(fields[15]) if len(fields) > 15 else None,
        'NRLTENL_CarrierIndex': safe_int(fields[0]) if len(fields) > 0 else None,
        'NRLTENL_SSBIndex': safe_int(fields[7]) if len(fields) > 7 else None,
        'NRLTENL_Count': safe_int(fields[8]) if len(fields) > 8 else None,
    }


def parse_lte_neighbor_as_nrltenl(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6207 → FactNR5GLTENeighborList (Technology=LTE).
    Reuses the same LTE neighbor data but labeled as Technology=LTE for the
    NR5GLTENeighborList combined table."""
    return {
        'NRLTENL_FullDate': ts,
        'NRLTENL_Technology': 'LTE',
        'NRLTENL_PCI': safe_int(fields[0]) if len(fields) > 0 else None,
        'NRLTENL_ARFCN': safe_int(fields[7]) if len(fields) > 7 else None,
        'NRLTENL_RSRP': safe_float(fields[4]) if len(fields) > 4 else None,
        'NRLTENL_RSRQ': safe_float(fields[5]) if len(fields) > 5 else None,
    }


# ----- FactNR5GRRCState -----

def parse_nr_rrc_state(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6608 -> FactNR5GRRCState (4 fields).
    f[0]=CellGroup, f[1]=RRCState(0=IDLE,3=CONNECTED), f[2]=ConfigStatus, f[3]=ConnectivityMode"""
    rrc_state_map = {0: 'RRC_IDLE', 3: 'RRC_CONNECTED', 1: 'RRC_INACTIVE'}
    state_code = safe_int(fields[1]) if len(fields) > 1 else None
    return {
        'NRRRC_FullDate': ts,
        'NRRRC_State': rrc_state_map.get(state_code, f'UNKNOWN({state_code})'),
        'NRRRC_ConfigStatus': safe_int(fields[2]) if len(fields) > 2 else None,
        'NRRRC_ConnectivityMode': safe_int(fields[3]) if len(fields) > 3 else None,
    }


# ----- FactLTERRCState (MsgType 6240) -----

def parse_lte_rrc_state(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6240 -> FactLTERRCState (4 fields).
    Same structure as NR RRC State (6608):
    f[0]=CellGroup/CarrierType, f[1]=RRCState(0=IDLE), f[2]=ConfigStatus, f[3]=ConnectivityMode"""
    rrc_state_map = {0: 'RRC_IDLE', 3: 'RRC_CONNECTED', 1: 'RRC_INACTIVE'}
    state_code = safe_int(fields[1]) if len(fields) > 1 else None
    return {
        'LTERRC_FullDate': ts,
        'LTERRC_State': rrc_state_map.get(state_code, f'UNKNOWN({state_code})'),
        'LTERRC_ConfigStatus': safe_int(fields[2]) if len(fields) > 2 else None,
        'LTERRC_ConnectivityMode': safe_int(fields[3]) if len(fields) > 3 else None,
    }


# ----- FactNR5GBeamReportMeasurement -----

def parse_nr_beam(data: str, ts: datetime.datetime) -> list:
    """Parse MsgType 6615 -> FactNR5GBeamReportMeasurement (JSON).
    Returns multiple rows (one per carrier beam measurement)."""
    try:
        j = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return []

    rows = []
    for carrier in j.get('Carriers', []):
        # Get antenna from BeamReports if available
        antenna = None
        beam_reports = carrier.get('BeamReports', [])
        if beam_reports:
            for br in beam_reports:
                for beam in br.get('Beams', []):
                    for meas in beam.get('Measurement', []):
                        antenna = meas.get('Antenna')
                        break
                    if antenna:
                        break
                if antenna:
                    break

        rows.append({
            'NRBeam_FullDate': ts,
            'NRBeam_Antenna': antenna,
            'NRBeam_RSRP': carrier.get('RSRP'),
            'NRBeam_RSRQ': carrier.get('RSRQ'),
            'NRBeam_SINR': carrier.get('SINR'),
        })
    return rows


# ----- FactLTECellInfo (MsgType 6203, CSV) -----

def parse_lte_cellinfo(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6203 -> FactLTECellInfo (25 fields).
    f[0]=PCI, f[1]=EARFCN, f[2]=TAC, f[3]=MNC, f[4]=MCC_digits,
    f[5]=CellIdentity(ECI), f[6]=TAC_2, f[7]=NumCarriers,
    f[8]=MCC, f[9]=MNC, ..."""
    eci = safe_int(fields[5]) if len(fields) > 5 else None
    return {
        'CellInfo_FullDate': ts,
        'CellInfo_PCI': safe_int(fields[0]) if len(fields) > 0 else None,
        'CellInfo_EARFCN': safe_int(fields[1]) if len(fields) > 1 else None,
        'CellInfo_TAC': safe_int(fields[2]) if len(fields) > 2 else None,
        'CellInfo_MNC': safe_int(fields[3]) if len(fields) > 3 else None,
        'CellInfo_MCC': safe_int(fields[4]) if len(fields) > 4 else None,
        'CellInfo_ECI': eci,
        'CellInfo_eNodeB_ID': (int(eci) >> 8) if eci else None,
        'CellInfo_Sector_ID': (int(eci) & 0xFF) if eci else None,
        'MsgType': 6203,
    }


# ----- FactGSMRadio (MsgType 2030 = GSM serving radio / GPRS) -----

def parse_gsm_radio(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 2030 -> FactGSMRadio (GSM serving radio).
    Verified from raw data + physical limits:
      f[8]=TxPower (dBm, ~33 max), f[16]=RxLevel (dBm, -110..-47), f[17]=C/I-like.
    Cell identity (ARFCN, BSIC, LAC, CID) is enriched separately from the
    RANConfiguration JSON / compact cell-info (RAT=GSM). RANConfiguration is set
    to 'GSM' so the combined column and anchor detection classify it correctly."""
    return {
        'GSMRadio_FullDate': ts,
        'GSMRadio_RxLevel': safe_float(fields[16]) if len(fields) > 16 else None,
        'GSMRadio_TxPower': safe_float(fields[8]) if len(fields) > 8 else None,
        'GSMRadio_CI': safe_float(fields[17]) if len(fields) > 17 else None,
        'GSMRadio_RANConfiguration': 'GSM',
        'MsgType': MSGTYPE_GSM_RADIO,
    }


def parse_gsm_cellinfo(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 1000116 (RAT code f[3]==2 -> GSM) into FactGSMRadio identity.
    Layout (GSM): f1=MCC, f2=MNC, f3=RAT(2), f6=BSIC?, f7=LAC, f9=CID,
                  f10=ARFCN(BCCH), f11=BSIC.
    Only the cell-identity fields are populated here; radio levels come from 2030."""
    return {
        'GSMRadio_FullDate': ts,
        'GSMRadio_MCC': safe_int(fields[1]) if len(fields) > 1 else None,
        'GSMRadio_MNC': safe_int(fields[2]) if len(fields) > 2 else None,
        'GSMRadio_LAC': safe_int(fields[7]) if len(fields) > 7 else None,
        'GSMRadio_CID': safe_int(fields[9]) if len(fields) > 9 else None,
        'GSMRadio_ARFCN': safe_int(fields[10]) if len(fields) > 10 else None,
        'GSMRadio_BSIC': safe_int(fields[11]) if len(fields) > 11 else None,
        'GSMRadio_RANConfiguration': 'GSM',
        'MsgType': MSGTYPE_CELL_INFO_COMPACT,
    }


# ----- FactWCDMARadio (WCDMA serving radio) -----

def parse_wcdma_radio(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 2040 -> FactWCDMARadio (WCDMA/UMTS serving radio).
    NOTE: field indices are provisional and must be verified against real
    WCDMA/UMTS data when available (no UMTS in the current UK market data).
    Expected metrics: RSCP (dBm), EcNo (dB), UARFCN, PSC, RSSI, TxPower.
    RANConfiguration is set to 'WCDMA'."""
    def g(i):
        return safe_float(fields[i]) if len(fields) > i else None
    return {
        'WCDMARadio_FullDate': ts,
        'WCDMARadio_UARFCN': safe_int(fields[1]) if len(fields) > 1 else None,
        'WCDMARadio_PSC': safe_int(fields[2]) if len(fields) > 2 else None,
        'WCDMARadio_RSCP': g(3),
        'WCDMARadio_EcNo': g(4),
        'WCDMARadio_RSSI': g(5),
        'WCDMARadio_TxPower': g(6),
        'WCDMARadio_RANConfiguration': 'WCDMA',
        'MsgType': MSGTYPE_WCDMA_RADIO,
    }


def parse_wcdma_cellinfo(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 1000116 (RAT code f[3] indicates WCDMA/UMTS) into
    FactWCDMARadio identity. Field layout provisional; verify per market."""
    return {
        'WCDMARadio_FullDate': ts,
        'WCDMARadio_MCC': safe_int(fields[1]) if len(fields) > 1 else None,
        'WCDMARadio_MNC': safe_int(fields[2]) if len(fields) > 2 else None,
        'WCDMARadio_LAC': safe_int(fields[7]) if len(fields) > 7 else None,
        'WCDMARadio_CID': safe_int(fields[9]) if len(fields) > 9 else None,
        'WCDMARadio_UARFCN': safe_int(fields[10]) if len(fields) > 10 else None,
        'WCDMARadio_PSC': safe_int(fields[11]) if len(fields) > 11 else None,
        'WCDMARadio_RANConfiguration': 'WCDMA',
        'MsgType': MSGTYPE_CELL_INFO_COMPACT,
    }


# ----- FactEvent (MsgType 6910, CSV with multiple events per row) -----

def parse_fact_event(data: str, ts: datetime.datetime) -> list:
    """Parse MsgType 6910 -> FactEvent.
    CSV format: Version, NumEvents, then repeating 7 fields per event:
    EventID, GroupCode, TypeCode, SubTypeCode, SourceID, FullName, EventSummary"""
    fields = data.split(',')
    if len(fields) < 2:
        return []

    num_events = safe_int(fields[1])
    if num_events is None or num_events < 1:
        return []

    # Group code mapping
    group_map = {0: '4G', 1: '5G EN-DC', 2: '5G NR'}

    rows = []
    idx = 2  # Start after Version, NumEvents
    for _ in range(num_events):
        if idx + 6 > len(fields):
            break
        event_id = fields[idx]
        group_code = safe_int(fields[idx + 1])
        type_code = safe_int(fields[idx + 2])
        subtype_code = safe_int(fields[idx + 3])
        source_id = fields[idx + 4]
        full_name = fields[idx + 5]
        event_summary = fields[idx + 6] if idx + 6 < len(fields) else ''

        rows.append({
            'Event_FullDate': ts,
            'Event_EventName': full_name,
            'Event_EventGroup': group_map.get(group_code, str(group_code)),
            'Event_EventType': type_code,
            'Event_EventSubType': subtype_code,
            'Event_SourceID': source_id,
            'Event_EventSummary': event_summary,
        })
        idx += 7

    return rows


# ----- FactAdvancedTriggerEvent (MsgType 6911, JSON) -----

def parse_adv_trigger_event(data: str, ts: datetime.datetime) -> list:
    """Parse MsgType 6911 -> FactAdvancedTriggerEvent.
    JSON with RrcEvent array containing ID, Group, Type, SubType, SourceID, FullName, EventSummary."""
    try:
        j = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return []

    rows = []
    for evt in j.get('RrcEvent', []):
        rows.append({
            'ATE_FullDate': ts,
            'ATE_EventID': evt.get('ID'),
            'ATE_EventTopGroup': evt.get('Group'),
            'ATE_EventGroup': evt.get('Type'),
            'ATE_EventSubType': evt.get('SubType'),
            'ATE_SourceID': evt.get('SourceID'),
            'ATE_EventFullName': evt.get('FullName'),
            'ATE_EventSummary': evt.get('EventSummary', ''),
        })
    return rows


# ----- RAN Configuration -----

def parse_ran_config(data: str, ts: datetime.datetime) -> dict:
    """Parse MsgType 1000191 -> RAN Configuration (JSON).
    Also extracts ECI (LTE Cell Identity) and NCI (NR Cell Identity)."""
    try:
        j = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return {}
    connectivity = j.get('Connectivity', None)
    ran_config_map = {
        'NR_SA': '5G SA',
        'EN_DC': '5G EN-DC',
        'LTE_only': 'LTE',
        'UNKNOWN': 'UNKNOWN',
    }
    rat = j.get('RATParameter', {})
    rat_type = rat.get('Type', '')

    # Determine RANConfiguration. For legacy RATs (GSM/WCDMA/UMTS) there is no
    # Connectivity field; the RATParameter.Type carries the technology.
    if connectivity in ran_config_map:
        ran_configuration = ran_config_map[connectivity]
    elif rat_type == 'GSM':
        ran_configuration = 'GSM'
    elif rat_type in ('WCDMA', 'UMTS', 'HSPA', 'HSPA+'):
        ran_configuration = 'WCDMA'
    elif connectivity:
        ran_configuration = ran_config_map.get(connectivity, connectivity)
    else:
        ran_configuration = 'UNKNOWN'

    # Extract LTE ECI
    lte = rat.get('LTE', {})
    lte_eci = lte.get('CID')
    lte_enodeb = (int(lte_eci) >> 8) if lte_eci else None
    lte_sector = (int(lte_eci) & 0xFF) if lte_eci else None

    # Extract NR NCI (from PrimaryNode for NR SA, or NR.Node for EN-DC)
    nr_node = rat.get('PrimaryNode', {})
    nr_endc = rat.get('NR', {}).get('Node', {})
    nr_nci = nr_node.get('CID') or nr_endc.get('CID')

    return {
        'Timestamp': ts,
        'RANConfiguration': ran_configuration,
        'Connectivity': connectivity if connectivity else '',
        'RATType': rat_type,
        'LTE_ECI': lte_eci,
        'LTE_eNodeB_ID': lte_enodeb,
        'LTE_Sector_ID': lte_sector,
        'NR_NCI': nr_nci,
    }


# ----- RadioTechnology -----

def parse_radio_technology(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 1043 -> RadioTechnology (3 fields).
    f[0]=family(0/5/7), f[1]=subtype(0/12/18/21/22/24), f[2]=name string"""
    return {
        'Timestamp': ts,
        'RadioTechnology': fields[2] if len(fields) > 2 else None,
    }


# ----- GPS Position -----

def parse_gps(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 1001 -> GPS position.
    f[0]=Latitude, f[1]=Longitude, f[2]=Altitude, f[3]=Fix, f[4]=Speed,
    f[5]=SpeedUnit, f[6]=NumSatellites, ..., f[9]=Accuracy, f[10]=AccuracyUnit"""
    return {
        'Timestamp': ts,
        'Latitude': safe_float(fields[0]) if len(fields) > 0 else None,
        'Longitude': safe_float(fields[1]) if len(fields) > 1 else None,
    }


# ---------------------------------------------------------------------------
# Enrichment: RANConfiguration + RadioTechnology (as-of merge by timestamp)
# ---------------------------------------------------------------------------

def enrich_with_context(parsed_tables: dict) -> dict:
    """
    Enrich all parsed tables with RANConfiguration, RadioTechnology, and GPS
    using as-of merge (forward-fill) from context time series.
    """
    # Build RANConfiguration time series
    ran_df = parsed_tables.get('_RANConfiguration', pd.DataFrame())
    if not ran_df.empty and 'Timestamp' in ran_df.columns:
        ran_ts = ran_df[['Timestamp', 'RANConfiguration']].dropna(subset=['Timestamp'])
        ran_ts = ran_ts.sort_values('Timestamp').reset_index(drop=True)
        # ECI/NCI time series
        eci_ts = ran_df[['Timestamp', 'LTE_ECI', 'LTE_eNodeB_ID', 'LTE_Sector_ID', 'NR_NCI']].dropna(subset=['Timestamp'])
        eci_ts = eci_ts.sort_values('Timestamp').reset_index(drop=True)
    else:
        ran_ts = pd.DataFrame(columns=['Timestamp', 'RANConfiguration'])
        eci_ts = pd.DataFrame(columns=['Timestamp', 'LTE_ECI', 'LTE_eNodeB_ID', 'LTE_Sector_ID', 'NR_NCI'])

    # Build RadioTechnology time series
    rt_df = parsed_tables.get('_RadioTechnology', pd.DataFrame())
    if not rt_df.empty and 'Timestamp' in rt_df.columns:
        rt_ts = rt_df[['Timestamp', 'RadioTechnology']].dropna(subset=['Timestamp'])
        rt_ts = rt_ts.sort_values('Timestamp').reset_index(drop=True)
    else:
        rt_ts = pd.DataFrame(columns=['Timestamp', 'RadioTechnology'])

    # Build GPS time series
    gps_df = parsed_tables.get('_GPS', pd.DataFrame())
    if not gps_df.empty and 'Timestamp' in gps_df.columns:
        gps_ts = gps_df[['Timestamp', 'Latitude', 'Longitude']].dropna(subset=['Timestamp'])
        gps_ts = gps_ts.sort_values('Timestamp').reset_index(drop=True)
    else:
        gps_ts = pd.DataFrame(columns=['Timestamp', 'Latitude', 'Longitude'])

    # Map of table -> (fulldate_col, ran_col, rt_col, rtb_col)
    enrichment_map = {
        'FactCallSession':                ('CallSession_FullDate','CallSession_RANConfiguration','CallSession_RadioTechnology','CallSession_RadioTechnologyBand'),
        'FactEvent':                      ('Event_FullDate',   'Event_RANConfiguration',   'Event_RadioTechnology',   'Event_RadioTechnologyBand'),
        'FactAdvancedTriggerEvent':       ('ATE_FullDate',     'ATE_RANConfiguration',     'ATE_RadioTechnology',     'ATE_RadioTechnologyBand'),
        'FactLTECellInfo':                ('CellInfo_FullDate','CellInfo_RANConfiguration','CellInfo_RadioTechnology','CellInfo_RadioTechnologyBand'),
        'FactLTERRCState':                ('LTERRC_FullDate',  'LTERRC_RANConfiguration',  'LTERRC_RadioTechnology',  'LTERRC_RadioTechnologyBand'),
        'FactL3Messages':                 ('L3_FullDate',      'L3_RANConfiguration',      'L3_RadioTechnology',      'L3_RadioTechnologyBand'),
        'FactLTERadio':                   ('Radio_FullDate',   'Radio_RANConfiguration',   'Radio_RadioTechnology',   'Radio_RadioTechnologyBand'),
        'FactLTENeighbors':               ('Neigh_FullDate',   'Neigh_RANConfiguration',   'Neigh_RadioTechnology',   'Neigh_RadioTechnologyBand'),
        'FactLTEPUSCHStatisticsCarrier':  ('PUSCH_FullDate',   'PUSCH_RANConfiguration',   'PUSCH_RadioTechnology',   'PUSCH_RadioTechnologyBand'),
        'FactLTEPDSCHStatisticsCarrier':  ('PDSCH_FullDate',   'PDSCH_RANConfiguration',   'PDSCH_RadioTechnology',   'PDSCH_RadioTechnologyBand'),
        'FactNR5GRadio':                  ('NRRadio_FullDate', 'NRRadio_RANConfiguration', 'NRRadio_RadioTechnology', 'NRRadio_RadioTechnologyBand'),
        'FactNR5GBeamReportMeasurement':  ('NRBeam_FullDate',  'NRBeam_RANConfiguration',  'NRBeam_RadioTechnology',  'NRBeam_RadioTechnologyBand'),
        'FactNR5GPUSCHStatisticsCarrier': ('NRPUSCH_FullDate', 'NRPUSCH_RANConfiguration', 'NRPUSCH_RadioTechnology', 'NRPUSCH_RadioTechnologyBand'),
        'FactNR5GPDSCHStatisticsCarrier': ('NRPDSCH_FullDate', 'NRPDSCH_RANConfiguration', 'NRPDSCH_RadioTechnology', 'NRPDSCH_RadioTechnologyBand'),
        'FactNR5GRRCState':               ('NRRRC_FullDate',   'NRRRC_RANConfiguration',   'NRRRC_RadioTechnology',   'NRRRC_RadioTechnologyBand'),
        'FactNR5GLTENeighborList':        ('NRLTENL_FullDate', 'NRLTENL_RANConfiguration', 'NRLTENL_RadioTechnology', 'NRLTENL_RadioTechnologyBand'),
        'FactGSMRadio':                   ('GSMRadio_FullDate','GSMRadio_RANConfiguration','GSMRadio_RadioTechnology','GSMRadio_RadioTechnologyBand'),
        'FactWCDMARadio':                 ('WCDMARadio_FullDate','WCDMARadio_RANConfiguration','WCDMARadio_RadioTechnology','WCDMARadio_RadioTechnologyBand'),
    }

    for table_name, (ts_col, ran_col, rt_col, rtb_col) in enrichment_map.items():
        df = parsed_tables.get(table_name)
        if df is None or df.empty or ts_col not in df.columns:
            continue

        # As-of merge for RANConfiguration
        if not ran_ts.empty:
            merged = pd.merge_asof(
                df.sort_values(ts_col),
                ran_ts.rename(columns={'Timestamp': ts_col}),
                on=ts_col,
                direction='backward'
            )
            df[ran_col] = merged['RANConfiguration'].values
        else:
            df[ran_col] = None

        # As-of merge for RadioTechnology
        if not rt_ts.empty:
            merged = pd.merge_asof(
                df.sort_values(ts_col),
                rt_ts.rename(columns={'Timestamp': ts_col}),
                on=ts_col,
                direction='backward'
            )
            df[rt_col] = merged['RadioTechnology'].values
        else:
            df[rt_col] = None

        # RadioTechnologyBand = RadioTechnology for now (band derivation TBD)
        df[rtb_col] = df[rt_col]

        # As-of merge for GPS
        if not gps_ts.empty:
            merged = pd.merge_asof(
                df.sort_values(ts_col),
                gps_ts.rename(columns={'Timestamp': ts_col}),
                on=ts_col,
                direction='backward'
            )
            df['Latitude'] = merged['Latitude'].values
            df['Longitude'] = merged['Longitude'].values
        else:
            df['Latitude'] = None
            df['Longitude'] = None

        # As-of merge for ECI/NCI
        if not eci_ts.empty:
            merged = pd.merge_asof(
                df.sort_values(ts_col),
                eci_ts.rename(columns={'Timestamp': ts_col}),
                on=ts_col,
                direction='backward'
            )
            df['LTE_ECI'] = merged['LTE_ECI'].values
            df['LTE_eNodeB_ID'] = merged['LTE_eNodeB_ID'].values
            df['LTE_Sector_ID'] = merged['LTE_Sector_ID'].values
            df['NR_NCI'] = merged['NR_NCI'].values
        else:
            df['LTE_ECI'] = None
            df['LTE_eNodeB_ID'] = None
            df['LTE_Sector_ID'] = None
            df['NR_NCI'] = None

        parsed_tables[table_name] = df

    return parsed_tables


# ----- FactLTEPDSCHStatisticsCarrier -----

def parse_lte_pdsch(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6210 -> FactLTEPDSCHStatisticsCarrier (39 fields).
    Field mapping verified against SmartAnalytics docs:
      [0]=NumRecords, [1]=CarrierIndex, [2]=NumRank2, [3]=MaxNumLayer,
      [4]=MaxRBsFrame, [5]=MinRBsFrame, [6]=BytesTransferred,
      [7]=RequestedPDSCHThroughput(empty), [8]=ScheduledPDSCHThroughputKbps,
      [9]=NetPDSCHThroughputKbps, [10]=BLERDecimal, [11]=FERDecimal,
      [12]=TBRate, [13]=MaxTBSize, [14]=MinTBSize, [15]=AvgTBSize,
      [16]=NumTBs, [17]=NumNewData, [18]=NumCRCPass, [19]=NumPassOnFirstAttempt,
      [20]=NumRecombining, [21]=NumDiscardedRetransmissions,
      [22]=NumNotTransmittedTBs, [23]=NumRBs, [24]=AvgMCS,
      [25]=TransmissionMode, [26]=NumQPSK, [27]=Num16QAM, [28]=Num64QAM,
      [29]=NumRetrans1, [30]=NumRetrans2, [31]=NumRetrans3orMore,
      [32]=Enabled256QAM(flag!), [33]=Num256QAM, [34]=NumRank3, [35]=NumRank4,
      [36]=AvgTBSIndex, [37]=AvgCQI, [38]=Interval(ms)
    """
    num_tbs = safe_int(fields[16]) if len(fields) > 16 else None
    num_qpsk = safe_int(fields[26]) if len(fields) > 26 else None
    num_16qam = safe_int(fields[27]) if len(fields) > 27 else None
    num_64qam = safe_int(fields[28]) if len(fields) > 28 else None
    num_256qam = safe_int(fields[33]) if len(fields) > 33 else None

    # Compute modulation rates as percentages
    def rate(count, total):
        if count is not None and total and total > 0:
            return round(count / total * 100.0, 2)
        return None

    return {
        'PDSCH_FullDate': ts,
        'PDSCH_CarrierIndex': safe_int(fields[1]) if len(fields) > 1 else None,
        'PDSCH_NumRecords': safe_int(fields[0]) if len(fields) > 0 else None,
        'PDSCH_BytesTransferred': safe_int(fields[6]) if len(fields) > 6 else None,
        'PDSCH_ScheduledPDSCHThroughputKbps': safe_float(fields[8]) if len(fields) > 8 else None,
        'PDSCH_NetPDSCHThroughputKbps': safe_float(fields[9]) if len(fields) > 9 else None,
        'PDSCH_BLERDecimal': safe_float(fields[10]) if len(fields) > 10 else None,
        'PDSCH_FERDecimal': safe_float(fields[11]) if len(fields) > 11 else None,
        'PDSCH_TBRate': safe_float(fields[12]) if len(fields) > 12 else None,
        'PDSCH_MaxTBSize': safe_int(fields[13]) if len(fields) > 13 else None,
        'PDSCH_MinTBSize': safe_int(fields[14]) if len(fields) > 14 else None,
        'PDSCH_AvgTBSize': safe_float(fields[15]) if len(fields) > 15 else None,
        'PDSCH_NumTBs': num_tbs,
        'PDSCH_NumRBs': safe_int(fields[5]) if len(fields) > 5 else None,
        'PDSCH_AvgMCS': safe_float(fields[24]) if len(fields) > 24 else None,
        'PDSCH_MaxNumLayer': safe_int(fields[3]) if len(fields) > 3 else None,
        'PDSCH_NumQPSK': num_qpsk,
        'PDSCH_Num16QAM': num_16qam,
        'PDSCH_Num64QAM': num_64qam,
        'PDSCH_Num256QAM': num_256qam,
        'PDSCH_QPSKRate': rate(num_qpsk, num_tbs),
        'PDSCH_QAM16Rate': rate(num_16qam, num_tbs),
        'PDSCH_QAM64Rate': rate(num_64qam, num_tbs),
        'PDSCH_QAM256Rate': rate(num_256qam, num_tbs),
        'PDSCH_AvgCQI': safe_float(fields[37]) if len(fields) > 37 else None,
        'PDSCH_Interval': safe_int(fields[38]) if len(fields) > 38 else None,
    }


# ----- FactNR5GPDSCHStatisticsCarrier -----

def parse_nr_pdsch(fields: list, ts: datetime.datetime) -> dict:
    """Parse MsgType 6611/6612 -> FactNR5GPDSCHStatisticsCarrier.
    6611 = 39 fields (base), 6612 = 44 fields (extended).
    Field mapping:
      [0]=CarrierIndex, [1]=Interval, [2]=SCSNumerology, [3]=NumSlots,
      [4]=BytesTransferred, [5]=ScheduledThroughput, [6]=NetThroughput,
      [7]=NetPDSCHThroughputKbps, [8]=BLERDecimal, [9]=ResidualBLERDecimal,
      [10]=TBRate, [11]=MaxTBSize, [12]=MinTBSize, [13]=AvgTBSize,
      [14]=NumTBs, [15-17]=MaxRBs/MinRBs/AvgRBs, [18]=NumRBs,
      [19-22]=MaxREs/MinREs/AvgREs/NumREs, [23]=MaxMCS, [24]=MinMCS,
      [25]=AvgMCSIndex, [26]=AvgCodeRate, [27]=NumNewData, [28]=NumCRCPass,
      [29]=NumPassOnFirstAttempt, [30]=NumDiscarded, [31]=NumNotTransmitted,
      [32]=NumRetrans1, [33]=NumRetrans2, [34]=NumRetrans3+,
      [35]=NumAckAsNack, [36]=NumNackAsAck, [37]=SINR, [38]=MaxAggLevel
    Extended (6612): [39]=ScheduledKbps, [40]=NumRecombining, [41]=TXMode,
      [42]=MaxNumLayer, [43]=DLCellBandWidth"""
    num_tbs = safe_int(fields[14]) if len(fields) > 14 else None
    num_new = safe_int(fields[27]) if len(fields) > 27 else None
    num_pass1 = safe_int(fields[29]) if len(fields) > 29 else None
    num_retx1 = safe_int(fields[32]) if len(fields) > 32 else None
    num_retx2 = safe_int(fields[33]) if len(fields) > 33 else None
    num_retx3 = safe_int(fields[34]) if len(fields) > 34 else None

    # Rank rates - from f[38] MaxNumLayer and NumTBs
    max_layers = safe_int(fields[38]) if len(fields) > 38 else None

    return {
        'NRPDSCH_FullDate': ts,
        'NRPDSCH_CarrierIndex': safe_int(fields[0]) if len(fields) > 0 else None,
        'NRPDSCH_Interval': safe_float(fields[1]) if len(fields) > 1 else None,
        'NRPDSCH_SCSNumerology': safe_int(fields[2]) if len(fields) > 2 else None,
        'NRPDSCH_NumSlots': safe_int(fields[3]) if len(fields) > 3 else None,
        'NRPDSCH_BytesTransferred': safe_int(fields[4]) if len(fields) > 4 else None,
        'NRPDSCH_ScheduledThroughput': safe_float(fields[5]) if len(fields) > 5 else None,
        'NRPDSCH_NetThroughput': safe_float(fields[6]) if len(fields) > 6 else None,
        'NRPDSCH_NetPDSCHThroughputKbps': safe_float(fields[7]) if len(fields) > 7 else None,
        'NRPDSCH_BLERDecimal': safe_float(fields[8]) if len(fields) > 8 else None,
        'NRPDSCH_ResidualBLERDecimal': safe_float(fields[9]) if len(fields) > 9 else None,
        'NRPDSCH_TBRate': safe_float(fields[10]) if len(fields) > 10 else None,
        'NRPDSCH_MaxTBSize': safe_int(fields[11]) if len(fields) > 11 else None,
        'NRPDSCH_MinTBSize': safe_int(fields[12]) if len(fields) > 12 else None,
        'NRPDSCH_AvgTBSize': safe_float(fields[13]) if len(fields) > 13 else None,
        'NRPDSCH_NumTBs': num_tbs,
        'NRPDSCH_NumRBs': safe_int(fields[15]) if len(fields) > 15 else None,
        'NRPDSCH_AvgMCSIndex': safe_float(fields[23]) if len(fields) > 23 else None,
        'NRPDSCH_NumNewData': num_new,
        'NRPDSCH_NumCRCPass': safe_int(fields[28]) if len(fields) > 28 else None,
        'NRPDSCH_NumPassOnFirstAttempt': num_pass1,
        'NRPDSCH_NumRetrans1': num_retx1,
        'NRPDSCH_NumRetrans2': num_retx2,
        'NRPDSCH_NumRetrans3orMore': num_retx3,
        'NRPDSCH_SINR': safe_float(fields[37]) if len(fields) > 37 else None,
        'NRPDSCH_MaxNumLayer': safe_int(fields[42]) if len(fields) > 42 else None,
        'NRPDSCH_DLCellBandWidth': safe_int(fields[43]) if len(fields) > 43 else None,
        'NRPDSCH_ScheduledPDSCHThroughputKbps': safe_float(fields[39]) if len(fields) > 39 else None,
    }


# ---------------------------------------------------------------------------
# Main parsing pipeline
# ---------------------------------------------------------------------------

def parse_mf_messages(mf_path: str) -> dict:
    """
    Parse all relevant messages from an .mf file.
    Returns dict of {SourceTable: DataFrame} with parsed columns.
    """
    msg_types = list(MVP_MSGTYPES)

    log.info(f"Extracting messages from {os.path.basename(mf_path)} ...")
    raw_df = extract_messages(mf_path, msg_types)
    log.info(f"  Extracted {len(raw_df):,} messages across {raw_df['MessageType'].nunique()} types")

    # Parse each message type into rows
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
        '_RANConfiguration': [],   # Internal: used for enrichment
        '_RadioTechnology': [],    # Internal: used for enrichment
        '_GPS': [],                # Internal: used for enrichment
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
            """Append row to results, adding MsgType."""
            row['MsgType'] = mt
            results[table].append(row)

        def _extend(table, rows):
            """Extend results with rows, adding MsgType to each."""
            for row in rows:
                row['MsgType'] = mt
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
                row_nrltenl = parse_lte_neighbor_as_nrltenl(fields, ts)
                row_nrltenl['MsgType'] = mt
                results['FactNR5GLTENeighborList'].append(row_nrltenl)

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

            elif mt == MSGTYPE_LTE_PDSCH:
                results['FactLTEPDSCHStatisticsCarrier'].append(parse_lte_pdsch(fields, ts))

            elif mt in (MSGTYPE_NR_PDSCH_V1, MSGTYPE_NR_PDSCH_V6):
                results['FactNR5GPDSCHStatisticsCarrier'].append(parse_nr_pdsch(fields, ts))

            elif mt == MSGTYPE_RADIO_TECHNOLOGY:
                results['_RadioTechnology'].append(parse_radio_technology(fields, ts))

            elif mt == MSGTYPE_GPS:
                results['_GPS'].append(parse_gps(fields, ts))

        except Exception as e:
            log.warning(f"  Error parsing MsgType {mt}: {e}")
            continue

    # Convert to DataFrames
    dfs = {}
    for table_name, rows in results.items():
        if rows:
            dfs[table_name] = pd.DataFrame(rows)
            log.info(f"  {table_name}: {len(rows):,} rows, {len(dfs[table_name].columns)} columns")
        else:
            dfs[table_name] = pd.DataFrame()
            log.info(f"  {table_name}: 0 rows")

    # Enrich with RANConfiguration and RadioTechnology
    log.info("  Enriching with RANConfiguration and RadioTechnology...")
    dfs = enrich_with_context(dfs)

    return dfs


# ---------------------------------------------------------------------------
# Consolidated Dataset builder
# ---------------------------------------------------------------------------

# Column definitions per source table (matching the example Consolidated Dataset)
CONSOLIDATED_COLUMNS = {
    'common_pre': [
        'Campaign', 'Operator', 'Session_Type', 'Session_Name', 'Call_Status',
        'JoinID', 'IMSI', 'Call_Start_Time', 'Call_End_Time', 'Session_Duration',
        'UE', 'Source_File_Name', 'SourceTable', 'MsgType', 'DmnIdFile', 'EventFullDate',
        'Latitude', 'Longitude',
    ],
    'FactCallSession': [
        'CallSession_FullDate', 'CallSession_SessionId', 'CallSession_VirtualTestId',
        'CallSession_State', 'CallSession_Result', 'CallSession_Cause',
        'CallSession_Direction', 'CallSession_TestMode', 'CallSession_App',
        'CallSession_SessionName', 'CallSession_Technology',
        'CallSession_RadioTechnology', 'CallSession_RadioTechnologyBand', 'CallSession_RANConfiguration',
    ],
    'FactEvent': [
        'Event_FullDate', 'Event_SessionId', 'Event_VirtualTestId',
        'Event_EventName', 'Event_EventGroup', 'Event_EventType',
        'Event_EventSubType', 'Event_SourceID', 'Event_EventSummary',
        'Event_RadioTechnology', 'Event_RadioTechnologyBand', 'Event_RANConfiguration',
    ],
    'FactAdvancedTriggerEvent': [
        'ATE_FullDate', 'ATE_SessionId', 'ATE_VirtualTestId',
        'ATE_EventID', 'ATE_EventTopGroup', 'ATE_EventGroup',
        'ATE_EventSubType', 'ATE_SourceID', 'ATE_EventFullName',
        'ATE_EventSummary',
        'ATE_RadioTechnology', 'ATE_RadioTechnologyBand', 'ATE_RANConfiguration',
    ],
    'FactLTERRCState': [
        'LTERRC_FullDate', 'LTERRC_SessionId', 'LTERRC_VirtualTestId',
        'LTERRC_State', 'LTERRC_ConfigStatus', 'LTERRC_ConnectivityMode',
        'LTERRC_RadioTechnology', 'LTERRC_RadioTechnologyBand', 'LTERRC_RANConfiguration',
    ],
    'FactLTECellInfo': [
        'CellInfo_FullDate', 'CellInfo_SessionId', 'CellInfo_VirtualTestId',
        'CellInfo_PCI', 'CellInfo_EARFCN', 'CellInfo_ECI',
        'CellInfo_eNodeB_ID', 'CellInfo_Sector_ID',
        'CellInfo_TAC', 'CellInfo_MCC', 'CellInfo_MNC',
        'CellInfo_RadioTechnology', 'CellInfo_RadioTechnologyBand', 'CellInfo_RANConfiguration',
    ],
    'FactL3Messages': [
        'L3_FullDate', 'L3_SessionId', 'L3_VirtualTestId',
        'L3_Technology', 'L3_Direction', 'L3_Layer', 'L3_MsgName',
        'L3_SimpleMsgName', 'L3_SIPCallId', 'L3_SIPResponse',
        'L3_CombinedMsgNameSIPResponse', 'L3_ARFCN', 'L3_PCI',
        'L3_RadioTechnology', 'L3_RadioTechnologyBand', 'L3_RANConfiguration',
    ],
    'FactLTERadio': [
        'Radio_FullDate', 'Radio_SessionId', 'Radio_VirtualTestId',
        'Radio_CGI', 'Radio_LTEServingCellInfoId', 'Radio_SCCIndex',
        'Radio_EARFCN', 'Radio_CarrierIndex', 'Radio_DLBandWidth',
        'Radio_ULBandWidth', 'Radio_MaxRBsFrameBW', 'Radio_PhyCellId',
        'Radio_RSRP', 'Radio_RSRQ', 'Radio_RSSI', 'Radio_SINR',
        'Radio_DistanceToBTS', 'Radio_RadioTechnology',
        'Radio_RadioTechnologyBand', 'Radio_RANConfiguration',
    ],
    'FactLTENeighbors': [
        'Neigh_FullDate', 'Neigh_SessionId', 'Neigh_VirtualTestId',
        'Neigh_RFBand', 'Neigh_BandIndicator', 'Neigh_CarrierIndex',
        'Neigh_SCCIndex', 'Neigh_DL_EARFCN', 'Neigh_UL_EARFCN',
        'Neigh_PCI', 'Neigh_RSRP', 'Neigh_RSRQ', 'Neigh_RSSI',
        'Neigh_TopNCarrier', 'Neigh_TopNInterFrequency',
        'Neigh_DistanceToBTS', 'Neigh_RadioTechnology',
        'Neigh_RadioTechnologyBand', 'Neigh_RANConfiguration',
    ],
    'FactLTEPUSCHStatisticsCarrier': [
        'PUSCH_FullDate', 'PUSCH_SessionId', 'PUSCH_LTEServingCellInfoId',
        'PUSCH_CarrierIndex', 'PUSCH_BytesTransferred',
        'PUSCH_GrantedPUSCHThroughput', 'PUSCH_ScheduledPUSCHThroughput',
        'PUSCH_NetPUSCHThroughput', 'PUSCH_RetransmissionRate',
        'PUSCH_PuschTxPower', 'PUSCH_TBRate', 'PUSCH_MaxTBSize',
        'PUSCH_MinTBSize', 'PUSCH_AvgTBSize', 'PUSCH_NumTBs',
        'PUSCH_NumRBs', 'PUSCH_AvgMCS', 'PUSCH_QPSKRate',
        'PUSCH_QAM16Rate', 'PUSCH_QAM64Rate', 'PUSCH_QAM256Rate',
        'PUSCH_NumQPSK', 'PUSCH_Num16QAM', 'PUSCH_Num64QAM', 'PUSCH_Num256QAM',
        'PUSCH_DLCellBandWidth', 'PUSCH_ULCellBandWidth',
        'PUSCH_DLCellBandWidthAggregated', 'PUSCH_ULCellBandWidthAggregated',
        'PUSCH_RadioTechnology', 'PUSCH_RadioTechnologyBand',
        'PUSCH_RANConfiguration',
    ],
    'FactLTEPDSCHStatisticsCarrier': [
        'PDSCH_FullDate', 'PDSCH_SessionId', 'PDSCH_VirtualTestId',
        'PDSCH_CarrierIndex', 'PDSCH_NumRecords',
        'PDSCH_BytesTransferred',
        'PDSCH_ScheduledPDSCHThroughputKbps', 'PDSCH_NetPDSCHThroughputKbps',
        'PDSCH_BLERDecimal', 'PDSCH_FERDecimal',
        'PDSCH_TBRate', 'PDSCH_MaxTBSize', 'PDSCH_MinTBSize',
        'PDSCH_AvgTBSize', 'PDSCH_NumTBs', 'PDSCH_NumRBs',
        'PDSCH_AvgMCS', 'PDSCH_MaxNumLayer',
        'PDSCH_NumQPSK', 'PDSCH_Num16QAM', 'PDSCH_Num64QAM', 'PDSCH_Num256QAM',
        'PDSCH_QPSKRate', 'PDSCH_QAM16Rate', 'PDSCH_QAM64Rate', 'PDSCH_QAM256Rate',
        'PDSCH_AvgCQI', 'PDSCH_Interval',
        'PDSCH_RadioTechnology', 'PDSCH_RadioTechnologyBand',
        'PDSCH_RANConfiguration',
    ],
    'FactNR5GRadio': [
        'NRRadio_FullDate', 'NRRadio_SessionId', 'NRRadio_VirtualTestId',
        'NRRadio_PCI', 'NRRadio_NRARFCN', 'NRRadio_CarrierIndex',
        'NRRadio_RSRP', 'NRRadio_RSRQ', 'NRRadio_SINR',
        'NRRadio_DMRS_SNR', 'NRRadio_DetectedBeams', 'NRRadio_NumNeighbors',
        'NRRadio_CellType', 'NRRadio_ServingBeamSSBIndex',
        'NRRadio_CSI_RSRP', 'NRRadio_CSI_RSRQ', 'NRRadio_CSI_SINR',
        'NRRadio_CSI_RSSI', 'NRRadio_TimingAdvance', 'NRRadio_DistanceToBTS',
        'NRRadio_RadioTechnology', 'NRRadio_RadioTechnologyBand',
        'NRRadio_RANConfiguration',
    ],
    'FactNR5GBeamReportMeasurement': [
        'NRBeam_FullDate', 'NRBeam_SessionId', 'NRBeam_VirtualTestId',
        'NRBeam_Antenna', 'NRBeam_RSRP', 'NRBeam_RSRQ', 'NRBeam_SINR',
        'NRBeam_TopNCarrier', 'NRBeam_TopNInterFrequency',
        'NRBeam_DistanceToBTS', 'NRBeam_RadioTechnology',
        'NRBeam_RadioTechnologyBand', 'NRBeam_RANConfiguration',
    ],
    'FactNR5GPUSCHStatisticsCarrier': [
        'NRPUSCH_FullDate', 'NRPUSCH_SessionId', 'NRPUSCH_VirtualTestId',
        'NRPUSCH_CarrierIndex', 'NRPUSCH_NumSlots',
        'NRPUSCH_BytesTransferred', 'NRPUSCH_ScheduledThroughput',
        'NRPUSCH_NetThroughput', 'NRPUSCH_Retransmissionrate',
        'NRPUSCH_TBRate', 'NRPUSCH_MaxTBSize', 'NRPUSCH_MinTBSize',
        'NRPUSCH_AvgTBSize', 'NRPUSCH_NumTBs', 'NRPUSCH_NumRBs',
        'NRPUSCH_AvgMCSIndex', 'NRPUSCH_PUSCHTxPower', 'NRPUSCH_Pathloss',
        'NRPUSCH_NetPUSCHThroughputKbps', 'NRPUSCH_ScheduledPUSCHThroughputKbps',
        'NRPUSCH_RetransmissionrateDecimal', 'NRPUSCH_QPSKRate',
        'NRPUSCH_QAM16Rate', 'NRPUSCH_QAM64Rate', 'NRPUSCH_QAM256Rate',
        'NRPUSCH_DLCellBandWidth', 'NRPUSCH_ULCellBandWidth',
        'NRPUSCH_DLCellBandWidthAggregated', 'NRPUSCH_ULCellBandWidthAggregated',
        'NRPUSCH_AvgNumLayer', 'NRPUSCH_MaxNumLayer',
        'NRPUSCH_DistanceToBTS', 'NRPUSCH_RadioTechnology',
        'NRPUSCH_RadioTechnologyBand', 'NRPUSCH_RANConfiguration',
    ],
    'FactNR5GPDSCHStatisticsCarrier': [
        'NRPDSCH_FullDate', 'NRPDSCH_SessionId', 'NRPDSCH_VirtualTestId',
        'NRPDSCH_CarrierIndex', 'NRPDSCH_Interval',
        'NRPDSCH_SCSNumerology', 'NRPDSCH_NumSlots',
        'NRPDSCH_BytesTransferred',
        'NRPDSCH_ScheduledThroughput', 'NRPDSCH_NetThroughput',
        'NRPDSCH_NetPDSCHThroughputKbps', 'NRPDSCH_ScheduledPDSCHThroughputKbps',
        'NRPDSCH_BLERDecimal', 'NRPDSCH_ResidualBLERDecimal',
        'NRPDSCH_TBRate', 'NRPDSCH_MaxTBSize', 'NRPDSCH_MinTBSize',
        'NRPDSCH_AvgTBSize', 'NRPDSCH_NumTBs', 'NRPDSCH_NumRBs',
        'NRPDSCH_AvgMCSIndex', 'NRPDSCH_NumNewData', 'NRPDSCH_NumCRCPass',
        'NRPDSCH_NumPassOnFirstAttempt',
        'NRPDSCH_NumRetrans1', 'NRPDSCH_NumRetrans2', 'NRPDSCH_NumRetrans3orMore',
        'NRPDSCH_SINR', 'NRPDSCH_MaxNumLayer', 'NRPDSCH_DLCellBandWidth',
        'NRPDSCH_RadioTechnology', 'NRPDSCH_RadioTechnologyBand',
        'NRPDSCH_RANConfiguration',
    ],
    'FactNR5GRRCState': [
        'NRRRC_FullDate', 'NRRRC_SessionId', 'NRRRC_VirtualTestId',
        'NRRRC_State', 'NRRRC_ConfigStatus', 'NRRRC_ConnectivityMode',
        'NRRRC_DistanceToBTS', 'NRRRC_RadioTechnology',
        'NRRRC_RadioTechnologyBand', 'NRRRC_RANConfiguration',
    ],
    'FactNR5GLTENeighborList': [
        'NRLTENL_FullDate', 'NRLTENL_SessionId', 'NRLTENL_VirtualTestId',
        'NRLTENL_Count', 'NRLTENL_Technology', 'NRLTENL_ARFCN',
        'NRLTENL_CarrierIndex', 'NRLTENL_PCI', 'NRLTENL_SSBIndex',
        'NRLTENL_RSRP', 'NRLTENL_RSRQ', 'NRLTENL_RadioTechnology',
        'NRLTENL_RadioTechnologyBand', 'NRLTENL_RANConfiguration',
    ],
    'FactGSMRadio': [
        'GSMRadio_FullDate', 'GSMRadio_MCC', 'GSMRadio_MNC', 'GSMRadio_LAC',
        'GSMRadio_CID', 'GSMRadio_ARFCN', 'GSMRadio_BSIC',
        'GSMRadio_RxLevel', 'GSMRadio_TxPower', 'GSMRadio_CI',
        'GSMRadio_RANConfiguration',
    ],
    'FactWCDMARadio': [
        'WCDMARadio_FullDate', 'WCDMARadio_MCC', 'WCDMARadio_MNC', 'WCDMARadio_LAC',
        'WCDMARadio_CID', 'WCDMARadio_UARFCN', 'WCDMARadio_PSC',
        'WCDMARadio_RSCP', 'WCDMARadio_EcNo', 'WCDMARadio_RSSI', 'WCDMARadio_TxPower',
        'WCDMARadio_RANConfiguration',
    ],
    'tail': [
        'FullDate', 'SessionId', 'VirtualTestId', 'Is_Placeholder',
    ],
}


def build_consolidated_dataset(
    parsed_tables: dict,
    mf_file: MfFile,
    join_id: str = None,
) -> pd.DataFrame:
    """
    Build a Consolidated Dataset from parsed table DataFrames.
    Matches the sparse wide format from the example files.
    """
    source_file_name = mf_file.mf_basename
    leg = mf_file.leg

    if join_id is None:
        # Generate a placeholder JoinID based on mf filename
        import hashlib
        h = hashlib.md5(source_file_name.encode()).hexdigest().upper()
        join_id = f"0x{h}"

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
    ]:
        all_columns.extend(CONSOLIDATED_COLUMNS[table_name])
    all_columns.extend(CONSOLIDATED_COLUMNS['tail'])

    all_rows = []
    # Map each table to its FullDate column for EventFullDate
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
    }

    for table_name, df in parsed_tables.items():
        if table_name.startswith('_') or df is None or df.empty:
            continue
        if table_name not in CONSOLIDATED_COLUMNS:
            continue

        fulldate_col = fulldate_col_map.get(table_name, None)

        for _, row in df.iterrows():
            record = {col: None for col in all_columns}
            # Common columns
            record['JoinID'] = join_id
            record['Leg'] = leg
            record['Source_File_Name'] = source_file_name
            record['SourceTable'] = table_name
            record['DmnIdFile'] = None
            record['Is_Placeholder'] = False

            # Set EventFullDate and FullDate from the table's timestamp
            event_ts = row.get(fulldate_col) if fulldate_col else None
            record['EventFullDate'] = event_ts
            record['FullDate'] = event_ts

            # Copy table-specific columns
            for col in CONSOLIDATED_COLUMNS[table_name]:
                if col in row.index:
                    record[col] = row[col]

            all_rows.append(record)

    result = pd.DataFrame(all_rows, columns=all_columns)
    result.sort_values('EventFullDate', inplace=True, ignore_index=True)
    log.info(f"Consolidated Dataset: {len(result):,} rows x {len(all_columns)} columns")
    return result


# ---------------------------------------------------------------------------
# High-level API
# ---------------------------------------------------------------------------

def parse_sqc_for_operator(
    sqc_path: str,
    operator: str,
    test_type_filter: str = None,
    output_dir: str = None,
) -> dict:
    """
    Parse an SQC file for a specific operator.

    Args:
        sqc_path: Path to .sqc file
        operator: Operator code (e.g., "VDF", "EE", "H3G", "o2")
        test_type_filter: Optional filter (e.g., "Voice A", "Voice B", "Data")
        output_dir: Output directory for CSV files

    Returns:
        dict with parsed DataFrames and consolidated dataset.
    """
    if output_dir is None:
        output_dir = os.path.join(os.path.dirname(sqc_path), 'OUTPUT')
    os.makedirs(output_dir, exist_ok=True)

    temp_dir = os.path.join(output_dir, '_temp')
    os.makedirs(temp_dir, exist_ok=True)

    # List SQZ files and filter by operator
    sqz_list = list_sqz_files(sqc_path)
    log.info(f"SQC: {os.path.basename(sqc_path)}")
    log.info(f"  Total SQZ files: {len(sqz_list)}")

    filtered = [s for s in sqz_list if s['operator'] == operator]
    if test_type_filter:
        filtered = [s for s in filtered if test_type_filter in s['test_type']]

    log.info(f"  Filtered for operator={operator}: {len(filtered)} files")
    for s in filtered:
        log.info(f"    {s['folder']} [{s['leg']}] ({s['size']:,} bytes)")

    results = {}
    for sqz_info in filtered:
        log.info(f"\nProcessing: {sqz_info['folder']} ...")

        # Extract .mf
        mf_file = extract_mf_from_sqc(sqc_path, sqz_info['sqz_name'], temp_dir)
        log.info(f"  Extracted: {mf_file.mf_basename} ({os.path.getsize(mf_file.path):,} bytes)")

        # Get device info
        device_info = get_device_info(mf_file.path)
        log.info(f"  Device: {device_info.get('Model', 'Unknown')}, IMEI={device_info.get('IMEI', 'N/A')}")

        # Parse messages
        parsed = parse_mf_messages(mf_file.path)

        # Build consolidated dataset
        consolidated = build_consolidated_dataset(parsed, mf_file)

        # Export CSV
        csv_filename = f"Consolidated_{mf_file.operator}_{mf_file.test_type.replace(' ', '_')}_{os.path.splitext(mf_file.mf_basename)[0]}.csv"
        csv_path = os.path.join(output_dir, csv_filename)
        consolidated.to_csv(csv_path, index=False)
        log.info(f"  Exported: {csv_path}")

        results[sqz_info['sqz_name']] = {
            'mf_file': mf_file,
            'device_info': device_info,
            'parsed_tables': parsed,
            'consolidated': consolidated,
            'csv_path': csv_path,
        }

        # Clean up temp .mf file
        try:
            os.remove(mf_file.path)
        except OSError:
            pass

    # Clean up temp dir
    try:
        os.rmdir(temp_dir)
    except OSError:
        pass

    return results


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(
        description='RCA Automation -- SQC Log File Parser',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  # Parse VDF + H3G Voice A/B (default MVP mode):
  python radiologs_rca_parser.py logfile.sqc

  # Parse specific operator:
  python radiologs_rca_parser.py logfile.sqc --operators VDF

  # Parse specific test type:
  python radiologs_rca_parser.py logfile.sqc --operators VDF H3G --test-types "Voice A"

  # Custom output directory:
  python radiologs_rca_parser.py logfile.sqc -d ./my_output
""",
    )
    parser.add_argument('sqc_path', help='Path to .sqc log file')
    parser.add_argument('--operators', '-o', nargs='+', default=DEFAULT_OPERATORS,
                        help=f'Operator codes (default: {DEFAULT_OPERATORS})')
    parser.add_argument('--test-types', '-t', nargs='+', default=DEFAULT_TEST_TYPES,
                        help=f'Test types (default: {DEFAULT_TEST_TYPES})')
    parser.add_argument('--output-dir', '-d', default=None,
                        help='Output directory (default: ./OUTPUT next to SQC)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Enable debug logging')

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    all_results = {}
    for operator in args.operators:
        for test_type in args.test_types:
            log.info(f"\n{'='*60}")
            log.info(f"Processing: operator={operator}, test_type={test_type}")
            log.info(f"{'='*60}")
            results = parse_sqc_for_operator(
                sqc_path=args.sqc_path,
                operator=operator,
                test_type_filter=test_type,
                output_dir=args.output_dir,
            )
            all_results.update(results)

    print(f"\nDone! Processed {len(all_results)} file(s).")
    for key, val in all_results.items():
        print(f"  {key}: {len(val['consolidated']):,} rows -> {val['csv_path']}")
