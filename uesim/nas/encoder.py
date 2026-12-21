"""Plain (unprotected) uplink NAS messages."""
from ..utils import snssai_bytes
from . import constants as c
from .identity import imeisv as encode_imeisv


def _mm(message_type, body=b""):
    return bytes([c.EPD_5GMM, 0x00, message_type]) + body


def _lv_e(value):
    return len(value).to_bytes(2, "big") + value


def registration_request(registration_type, ksi, mobile_id, slices):
    nssai = b"".join(
        bytes([len(x)]) + x
        for x in (snssai_bytes(s["sst"], s.get("sd")) for s in slices)
    )
    ngksi_and_type = bytes([(ksi << 4) | (registration_type & 0x07)])
    m = _mm(c.REGISTRATION_REQUEST, ngksi_and_type + _lv_e(mobile_id))
    m += bytes([0x10, 0x01, 0x00])            # 5GMM capability: nothing supported
    m += bytes([0x2E, 0x02, 0x80, 0x40])      # UE security capability: EA0, IA1
    m += bytes([0x2F, len(nssai)]) + nssai    # requested NSSAI
    m += bytes([0xB0])                        # MICO indication: none
    m += bytes([0x53, 0x01, 0x00])            # 5GS update type: no additional info
    return m


def registration_complete():
    return _mm(c.REGISTRATION_COMPLETE)


def configuration_update_complete():
    return _mm(c.CONFIGURATION_UPDATE_COMPLETE)


def deregistration_request(ksi, switch_off, mobile_id):
    # high nibble: ngKSI; low nibble: switch-off bit | access type 1 (3GPP)
    dereg_type = ((ksi & 0x07) << 4) | (0x08 if switch_off else 0) | 0x01
    return _mm(c.DEREGISTRATION_REQUEST, bytes([dereg_type]) + _lv_e(mobile_id))

def identity_response(mobile_id):
    return _mm(c.IDENTITY_RESPONSE, _lv_e(mobile_id))


def authentication_response(res_star):
    return _mm(c.AUTHENTICATION_RESPONSE, bytes([0x2D, 0x10]) + res_star)


def security_mode_complete(initial_nas, imeisv_requested, imeisv=None):
    body = b""
    if imeisv_requested and imeisv:
        ident = encode_imeisv(imeisv)
        body += bytes([0x77]) + _lv_e(ident)
    body += bytes([0x71]) + _lv_e(initial_nas)
    return _mm(c.SECURITY_MODE_COMPLETE, body)


def service_request(ksi, ident):
    return _mm(c.SERVICE_REQUEST, bytes([(0x02 << 4) | (ksi & 0x0F)]) + _lv_e(ident))


def pdu_session_establishment_request(psi, dnn, sst, sd):
    """UL NAS Transport carrying the 5GSM request."""
    sm = bytes([c.EPD_5GSM, psi, 0x01, 0xC1, 0xFF, 0xFF, 0x91, 0xA1])
    dnn_enc = b"".join(bytes([len(x)]) + x.encode() for x in dnn.split("."))
    sn = snssai_bytes(sst, sd)
    return (bytes([c.EPD_5GMM, 0x00, c.UL_NAS_TRANSPORT, 0x01]) + _lv_e(sm) +
            bytes([0x12, psi, 0x81, 0x22, len(sn)]) + sn + bytes([0x25, len(dnn_enc)]) + dnn_enc)
