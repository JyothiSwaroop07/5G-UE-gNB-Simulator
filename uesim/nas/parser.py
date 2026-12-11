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
