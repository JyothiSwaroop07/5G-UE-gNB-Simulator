"""Parsers for downlink NAS messages. All take the plain (inner) message."""
import socket


def authentication_request(m):
    """-> (ngKSI, ABBA, RAND, AUTN)"""
    ksi = m[3] & 0x0F
    abba = bytes(m[5:5 + m[4]])
    p = 5 + m[4]
    rand = autn = None
    while p < len(m):
        if m[p] == 0x21:
            rand = bytes(m[p + 1:p + 17]); p += 17
        elif m[p] == 0x20:
            autn = bytes(m[p + 2:p + 2 + m[p + 1]]); p += 2 + m[p + 1]
        else:
            break
    return ksi, abba, rand, autn


def selected_algorithms(m):
    """Security Mode Command -> (ciphering, integrity)"""
    return m[3] >> 4, m[3] & 0x0F


def imeisv_requested(m):
    p = 6 + m[5]
    requested = False
    while p < len(m):
        if m[p] >> 4 == 0xE:
            requested = (m[p] & 0x0F) == 1; p += 1
        elif m[p] == 0x36:
            p += 2 + m[p + 1]
        else:
            break
    return requested


def registration_accept_guti(m):
    """-> (plmn, amf_region_id, s_tmsi), or None if no 5G-GUTI is present."""
    raw = bytes(m)
    i = raw.find(b"\x77\x00\x0b\xf2")
    if i < 0:
        return None
    # 5GS mobile identity: F2 | PLMN(3) | AMF Region(1) |
    # AMF Set ID(10)+Pointer(6) | 5G-TMSI(4).
    guti = raw[i + 3:i + 14]
    if len(guti) != 11 or guti[0] != 0xF2:
        raise RuntimeError("Malformed 5G-GUTI in Registration Accept")
    set_id = (guti[5] << 2) | (guti[6] >> 6)
    ptr = guti[6] & 0x3F
    return guti[1:4], guti[4], (set_id, ptr, guti[7:11])


def dl_nas_transport(m):
    """DL NAS Transport -> (payload_type, payload, pdu_session_id, 5gmm_cause).

    The last two are None when the AMF did not include them.
    """
    ptype = m[3] & 0x0F
    ln = int.from_bytes(m[4:6], "big")
    payload = bytes(m[6:6 + ln])
    psi = cause = None
    p = 6 + ln
    while p < len(m):
        iei = m[p]
        if iei == 0x12:                 # PDU session ID
            psi = m[p + 1]; p += 2
        elif iei == 0x58:               # 5GMM cause
            cause = m[p + 1]; p += 2
        elif iei in (0x24, 0x37):       # additional information, back-off timer
            p += 2 + m[p + 1]
        else:
            break
    return ptype, payload, psi, cause

def pdu_address(sm):
    """PDU Session Establishment Accept -> UE IPv4 string, or None."""
    ip = None
    try:
        p = 4 + 1
        p += 2 + int.from_bytes(sm[p:p + 2], "big")     # authorized QoS rules
        p += 1 + sm[p]                                   # session AMBR
        while p < len(sm):
            iei = sm[p]
            if iei in (0x59, 0x56):
                p += 2 if iei == 0x59 else 3
            elif iei >= 0x80:
                p += 1
            elif iei in (0x7B, 0x79, 0x7A):
                p += 3 + int.from_bytes(sm[p + 1:p + 3], "big")
            else:
                if iei == 0x29 and (sm[p + 2] & 7) == 1:
                    ip = socket.inet_ntoa(bytes(sm[p + 3:p + 7]))
                p += 2 + sm[p + 1]
    except Exception:
        pass
    return ip


def qos_flow_descriptions(sm):
    """PDU Session Modification Command -> [(QFI, operation, 5QI or None)] from the
    authorized QoS flow descriptions. Operation: 1 create, 2 delete, 3 modify."""
    out = []
    try:
        p = 4
        while p < len(sm):
            iei = sm[p]
            if iei >= 0x80:                       # half-octet IEs
                p += 1
            elif iei in (0x59, 0x56):             # 5GSM cause, RQ timer
                p += 2
            elif 0x70 <= iei <= 0x7F:             # TLV-E (QoS rules, flow descriptions, EPS bearers, PCO)
                ln = int.from_bytes(sm[p + 1:p + 3], "big")
                if iei == 0x79:
                    out.extend(_flow_descriptions(bytes(sm[p + 3:p + 3 + ln])))
                p += 3 + ln
            else:                                 # TLV (e.g. session AMBR)
                p += 2 + sm[p + 1]
    except Exception:
        pass
    return out


def _flow_descriptions(b):
    out, p = [], 0
    while p + 3 <= len(b):
        qfi, op, n, e = b[p] & 0x3F, b[p + 1] >> 5, b[p + 2] & 0x3F, b[p + 2] & 0x40
        five_qi = None
        p += 3
        if e:
            for _ in range(n):
                if b[p] == 0x01:
                    five_qi = b[p + 2]
                p += 2 + b[p + 1]
        out.append((qfi, op, five_qi))
    return out