"""Plain (unprotected) uplink NAS messages."""
import socket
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


# ---- UE-requested PDU session modification ---------------------------------
IP_PROTOCOLS = {"icmp": 1, "tcp": 6, "udp": 17}
PF_DIRECTIONS = {"dl": 1, "ul": 2, "both": 3}   # packet filter direction field


def packet_filter_components(remote_ip=None, remote_port=None, protocol=None):
    """Packet filter contents (24.501 9.11.4.13); no criteria means match-all."""
    comp = b""
    if remote_ip:
        addr, _, plen = remote_ip.partition("/")
        mask = (0xFFFFFFFF << (32 - int(plen or 32))) & 0xFFFFFFFF
        comp += bytes([0x10]) + socket.inet_aton(addr) + mask.to_bytes(4, "big")
    if protocol is not None:
        comp += bytes([0x30, protocol])
    if remote_port is not None:
        comp += bytes([0x50]) + int(remote_port).to_bytes(2, "big")
    return comp or bytes([0x01])


def _qos_rule_create(qfi, components, direction, segregation, precedence):
    """One requested QoS rule: 'create new QoS rule' with a single packet filter."""
    pf = bytes([(PF_DIRECTIONS[direction] << 4) | 1, len(components)]) + components
    body = bytes([(0x01 << 5) | 1]) + pf + bytes([precedence, (0x40 if segregation else 0) | (qfi & 0x3F)])
    return bytes([0x00]) + len(body).to_bytes(2, "big") + body   # QoS rule identifier 0 = not assigned


def _qos_flow_description_create(qfi, five_qi, gbr_kbps):
    params = bytes([0x01, 0x01, five_qi])
    n = 1
    if gbr_kbps:
        rate = bytes([0x01]) + int(gbr_kbps).to_bytes(2, "big")    # unit 1 kbit/s
        for pid in (0x02, 0x03, 0x04, 0x05):                      # GFBR UL/DL, MFBR UL/DL
            params += bytes([pid, 0x03]) + rate
            n += 1
    return bytes([qfi & 0x3F, 0x01 << 5, 0x40 | n]) + params      # operation: create, E bit set


def pdu_session_modification_request(psi, pti, qfi, components, direction="both", segregation=True,
                                     five_qi=None, gbr_kbps=None, precedence=255):
    """UL NAS Transport carrying PDU SESSION MODIFICATION REQUEST."""
    rules = _qos_rule_create(qfi, components, direction, segregation, precedence)
    sm = bytes([c.EPD_5GSM, psi, pti, c.PDU_SESSION_MODIFICATION_REQUEST])
    sm += bytes([0x7A]) + _lv_e(rules)
    if five_qi is not None:
        sm += bytes([0x79]) + _lv_e(_qos_flow_description_create(qfi, five_qi, gbr_kbps))
    return bytes([c.EPD_5GMM, 0x00, c.UL_NAS_TRANSPORT, 0x01]) + _lv_e(sm) + bytes([0x12, psi])


def pdu_session_modification_complete(psi, pti):
    sm = bytes([c.EPD_5GSM, psi, pti, c.PDU_SESSION_MODIFICATION_COMPLETE])
    return bytes([c.EPD_5GMM, 0x00, c.UL_NAS_TRANSPORT, 0x01]) + _lv_e(sm) + bytes([0x12, psi])

# ---- UE-requested PDU session release --------------------------------------
def pdu_session_release_request(psi, pti, cause=0x1A):
    """UL NAS Transport carrying PDU SESSION RELEASE REQUEST (default cause: regular deactivation)."""
    sm = bytes([c.EPD_5GSM, psi, pti, c.PDU_SESSION_RELEASE_REQUEST])
    if cause is not None:
        sm += bytes([0x59, cause])
    return bytes([c.EPD_5GMM, 0x00, c.UL_NAS_TRANSPORT, 0x01]) + _lv_e(sm) + bytes([0x12, psi])


def pdu_session_release_complete(psi, pti):
    sm = bytes([c.EPD_5GSM, psi, pti, c.PDU_SESSION_RELEASE_COMPLETE])
    return bytes([c.EPD_5GMM, 0x00, c.UL_NAS_TRANSPORT, 0x01]) + _lv_e(sm) + bytes([0x12, psi])