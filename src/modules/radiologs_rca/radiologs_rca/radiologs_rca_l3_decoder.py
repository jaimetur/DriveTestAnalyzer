"""
RCA Automation — L3 Message Decoder
=====================================
Decodes hex payloads from L3 messages to human-readable text.
Uses pycrate for RRC/NAS ASN.1 decoding, hex→ASCII for SIP.
"""

import logging

log = logging.getLogger("radiologs_rca_l3_decoder")

# Lazy-load pycrate modules
_RRCLTE = None
_RRCNR = None
_NAS = None


def _load_decoders():
    global _RRCLTE, _RRCNR, _NAS
    if _RRCLTE is None:
        try:
            from pycrate_asn1dir import RRCLTE, RRCNR
            from pycrate_mobile import NAS
            _RRCLTE = RRCLTE
            _RRCNR = RRCNR
            _NAS = NAS
        except ImportError:
            log.warning("pycrate not available — L3 decoding disabled")


# LTE RRC PDU mapping: message name → (PDU type, direction)
LTE_RRC_PDU_MAP = {
    'SystemInformationBlockType1': ('BCCH-DL-SCH-Message', 'DL'),
    'SystemInformation': ('BCCH-DL-SCH-Message', 'DL'),
    'Paging': ('PCCH-Message', 'DL'),
    'RRCConnectionRequest': ('UL-CCCH-Message', 'UL'),
    'RRCConnectionSetup': ('DL-CCCH-Message', 'DL'),
    'RRCConnectionSetupComplete': ('UL-DCCH-Message', 'UL'),
    'RRCConnectionReconfiguration': ('DL-DCCH-Message', 'DL'),
    'RRCConnectionReconfigurationComplete': ('UL-DCCH-Message', 'UL'),
    'RRCConnectionRelease': ('DL-DCCH-Message', 'DL'),
    'SecurityModeCommand': ('DL-DCCH-Message', 'DL'),
    'SecurityModeComplete': ('UL-DCCH-Message', 'UL'),
    'MeasurementReport': ('UL-DCCH-Message', 'UL'),
    'ULInformationTransfer': ('UL-DCCH-Message', 'UL'),
    'DLInformationTransfer': ('DL-DCCH-Message', 'DL'),
    'UECapabilityEnquiry': ('DL-DCCH-Message', 'DL'),
    'UECapabilityInformation': ('UL-DCCH-Message', 'UL'),
    'RRCConnectionReestablishmentRequest': ('UL-CCCH-Message', 'UL'),
    'RRCConnectionReestablishment': ('DL-CCCH-Message', 'DL'),
    'RRCConnectionReestablishmentComplete': ('UL-DCCH-Message', 'UL'),
}

# NR RRC PDU mapping
NR_RRC_PDU_MAP = {
    'MIB': ('BCCH-BCH-Message', 'DL'),
    'SIB1': ('BCCH-DL-SCH-Message', 'DL'),
    'SIB2': ('BCCH-DL-SCH-Message', 'DL'),
    'SIB4': ('BCCH-DL-SCH-Message', 'DL'),
    'SIB5': ('BCCH-DL-SCH-Message', 'DL'),
    'SystemInformation': ('BCCH-DL-SCH-Message', 'DL'),
    'Paging': ('PCCH-Message', 'DL'),
    'RRCSetupRequest': ('UL-CCCH-Message', 'UL'),
    'RRCSetup': ('DL-CCCH-Message', 'DL'),
    'RRCSetupComplete': ('UL-DCCH-Message', 'UL'),
    'RRCReconfiguration': ('DL-DCCH-Message', 'DL'),
    'RRCReconfigurationComplete': ('UL-DCCH-Message', 'UL'),
    'RRCRelease': ('DL-DCCH-Message', 'DL'),
    'SecurityModeCommand': ('DL-DCCH-Message', 'DL'),
    'SecurityModeComplete': ('UL-DCCH-Message', 'UL'),
    'MeasurementReport': ('UL-DCCH-Message', 'UL'),
    'ULInformationTransfer': ('UL-DCCH-Message', 'UL'),
    'DLInformationTransfer': ('DL-DCCH-Message', 'DL'),
    'UECapabilityEnquiry': ('DL-DCCH-Message', 'DL'),
    'UECapabilityInformation': ('UL-DCCH-Message', 'UL'),
    'RRCReestablishmentRequest': ('UL-CCCH-Message', 'UL'),
    'RRCReestablishment': ('DL-CCCH-Message', 'DL'),
    'RRCReestablishmentComplete': ('UL-DCCH-Message', 'UL'),
    'MobilityFromNRCommand': ('DL-DCCH-Message', 'DL'),
    'RadioBearerConfig': ('DL-DCCH-Message', 'DL'),
}

# Container PDUs tried (in order) when decoding a stored RRC hex payload. The
# payload is a complete container PDU; we try each until one decodes. Ordered by
# expected frequency (DCCH first) for speed.
LTE_RRC_CONTAINERS = [
    'DL_DCCH_Message', 'UL_DCCH_Message',
    'BCCH_DL_SCH_Message', 'PCCH_Message',
    'UL_CCCH_Message', 'DL_CCCH_Message',
    'BCCH_BCH_Message',
]
NR_RRC_CONTAINERS = [
    'DL_DCCH_Message', 'UL_DCCH_Message',
    'BCCH_DL_SCH_Message', 'PCCH_Message',
    'UL_CCCH_Message', 'DL_CCCH_Message',
    'UL_CCCH1_Message', 'BCCH_BCH_Message',
]


def get_direction(layer: str, msg_name: str) -> str:
    """Get UL/DL direction from message name."""
    if layer == 'LTE-RRC':
        pdu_info = LTE_RRC_PDU_MAP.get(msg_name)
        return pdu_info[1] if pdu_info else None
    elif layer == '5GNR-RRC':
        pdu_info = NR_RRC_PDU_MAP.get(msg_name)
        return pdu_info[1] if pdu_info else None
    elif layer == 'LTE-NAS':
        return None  # Already set by parser (U/D)
    elif layer == '5G-NAS':
        return None  # Need more context
    elif layer == 'SIP':
        return None  # Already set by parser
    return None


def decode_l3_message(layer: str, msg_name: str, hex_payload: str) -> str:
    """Decode L3 hex payload to readable text."""
    if not hex_payload:
        return None

    try:
        if layer == 'SIP':
            return _decode_sip(hex_payload)
        elif layer == 'LTE-RRC':
            return _decode_lte_rrc(msg_name, hex_payload)
        elif layer == '5GNR-RRC':
            return _decode_nr_rrc(msg_name, hex_payload)
        elif layer == 'LTE-NAS':
            return _decode_lte_nas(hex_payload)
        elif layer == '5G-NAS':
            return _decode_5g_nas(hex_payload)
    except Exception as e:
        return f"[Decode error: {e}]"

    return None


def _decode_sip(hex_payload: str) -> str:
    """Decode SIP hex → ASCII text."""
    try:
        return bytes.fromhex(hex_payload).decode('ascii', errors='replace')
    except ValueError:
        return None


def _decode_lte_rrc(msg_name: str, hex_payload: str) -> str:
    """Decode LTE RRC using pycrate.

    The stored hex payload is a complete RRC container PDU (e.g. DL-DCCH-Message,
    UL-DCCH-Message, BCCH-DL-SCH-Message, ...). The message name does not reliably
    indicate which container it is, so we try each known container PDU and return
    the first successful decode. This decodes all LTE RRC messages regardless of
    the message-name mapping.
    """
    _load_decoders()
    if _RRCLTE is None:
        return f"[hex: {hex_payload[:60]}...]"

    try:
        payload = bytes.fromhex(hex_payload)
    except ValueError:
        return f"[LTE RRC: invalid hex: {hex_payload[:60]}...]"

    last_err = None
    for pdu_name in LTE_RRC_CONTAINERS:
        pdu = getattr(_RRCLTE.EUTRA_RRC_Definitions, pdu_name, None)
        if pdu is None:
            continue
        try:
            pdu.from_uper(payload)
            result = pdu.to_asn1()
            try:
                pdu._val = None
            except Exception:
                pass
            return result
        except Exception as e:
            last_err = e
            continue
    return f"[LTE RRC decode error ({msg_name}): {last_err}; hex: {hex_payload[:60]}...]"


def _decode_nr_rrc(msg_name: str, hex_payload: str) -> str:
    """Decode NR RRC using pycrate.

    The stored hex payload is a complete NR RRC container PDU. The message name
    does not reliably indicate which container it is, so we try each known
    container PDU and return the first successful decode. This decodes all NR RRC
    messages regardless of the message-name mapping.
    """
    _load_decoders()
    if _RRCNR is None:
        return f"[hex: {hex_payload[:60]}...]"

    try:
        payload = bytes.fromhex(hex_payload)
    except ValueError:
        return f"[NR RRC: invalid hex: {hex_payload[:60]}...]"

    last_err = None
    for pdu_name in NR_RRC_CONTAINERS:
        pdu = getattr(_RRCNR.NR_RRC_Definitions, pdu_name, None)
        if pdu is None:
            continue
        try:
            pdu.from_uper(payload)
            result = pdu.to_asn1()
            try:
                pdu._val = None
            except Exception:
                pass
            return result
        except Exception as e:
            last_err = e
            continue
    return f"[NR RRC decode error ({msg_name}): {last_err}; hex: {hex_payload[:60]}...]"


def _decode_lte_nas(hex_payload: str) -> str:
    """Decode LTE NAS using pycrate.

    Tries EMM MO then MT (which also carry ESM piggybacked). If both fail, tries
    to decode the payload as a standalone ESM message (some traces log the ESM
    PDU on its own, e.g. Activate default EPS bearer context request).
    """
    _load_decoders()
    if _NAS is None:
        return f"[hex: {hex_payload[:60]}...]"
    try:
        nas_bytes = bytes.fromhex(hex_payload)
    except ValueError:
        return f"[LTE NAS: invalid hex: {hex_payload[:60]}...]"
    try:
        # Try EMM MO first, then MT
        msg, err = _NAS.parse_NASLTE_MO(nas_bytes)
        if err != 0:
            msg, err = _NAS.parse_NASLTE_MT(nas_bytes)
        if err == 0:
            return msg.show()
        # Fallback: standalone ESM PDU dispatched by message type
        esm = _decode_lte_esm(nas_bytes)
        if esm is not None:
            return esm
        return f"[LTE NAS parse error, hex: {hex_payload[:60]}...]"
    except Exception as e:
        return f"[LTE NAS decode error: {e}; hex: {hex_payload[:60]}...]"


def _decode_lte_esm(nas_bytes: bytes) -> str:
    """Try to decode a standalone LTE ESM PDU. Returns text or None."""
    try:
        import pycrate_mobile.TS24301_ESM as ESM
    except Exception:
        return None
    # ESM message type is the 3rd byte (after PD+EBI and PTI). Map to class.
    if len(nas_bytes) < 3:
        return None
    msg_type = nas_bytes[2]
    esm_map = {
        0xC1: 'ESMActDefaultEPSBearerCtxtRequest',
        0xC2: 'ESMActDefaultEPSBearerCtxtAccept',
        0xC3: 'ESMActDefaultEPSBearerCtxtReject',
        0xC5: 'ESMActDediEPSBearerCtxtRequest',
        0xC6: 'ESMActDediEPSBearerCtxtAccept',
        0xC7: 'ESMActDediEPSBearerCtxtReject',
        0xC9: 'ESMModifyEPSBearerCtxtRequest',
        0xCA: 'ESMModifyEPSBearerCtxtAccept',
        0xCB: 'ESMModifyEPSBearerCtxtReject',
        0xCD: 'ESMDeactEPSBearerCtxtRequest',
        0xCE: 'ESMDeactEPSBearerCtxtAccept',
        0xD0: 'ESMPDNConnectivityRequest',
        0xD1: 'ESMPDNConnectivityReject',
        0xE8: 'ESMStatus',
    }
    cls_name = esm_map.get(msg_type)
    if cls_name is None or not hasattr(ESM, cls_name):
        return None
    try:
        m = getattr(ESM, cls_name)()
        m.from_bytes(nas_bytes)
        return m.show()
    except Exception:
        return None


def _decode_5g_nas(hex_payload: str) -> str:
    """Decode 5G NAS using pycrate."""
    _load_decoders()
    if _NAS is None:
        return f"[hex: {hex_payload[:60]}...]"
    try:
        nas_bytes = bytes.fromhex(hex_payload)
        msg, err = _NAS.parse_NAS5G(nas_bytes)
        if err == 0:
            return msg.show()
        return f"[5G NAS parse error, hex: {hex_payload[:60]}...]"
    except Exception as e:
        return f"[5G NAS decode error: {e}]"
