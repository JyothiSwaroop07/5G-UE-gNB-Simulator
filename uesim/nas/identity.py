"""5GS mobile identities. s_tmsi is (amf_set_id, amf_pointer, tmsi_bytes)."""
from ..utils import bcd, plmn_bytes


def suci(mcc, mnc, msin):
    """SUCI with the null protection scheme."""
    return bytes([0x01]) + plmn_bytes(mcc, mnc) + bytes([0xF0, 0xFF, 0x00, 0x00]) + bcd(msin)


def _set_and_pointer(set_id, ptr):
    return bytes([(set_id >> 2) & 0xFF, ((set_id & 0x03) << 6) | (ptr & 0x3F)])


def guti(guti_plmn, amf_region_id, s_tmsi):
    set_id, ptr, tmsi = s_tmsi
    return b"\xF2" + guti_plmn + bytes([amf_region_id]) + _set_and_pointer(set_id, ptr) + tmsi


def s_tmsi_identity(s_tmsi):
    set_id, ptr, tmsi = s_tmsi
    return bytes([0xF4]) + _set_and_pointer(set_id, ptr) + tmsi


def imeisv(value):
    """Encode a 15- or 16-digit IMEISV as a 5GS Mobile Identity."""
    digits = "".join(str(value).split())
    if len(digits) == 15:
        digits += "0"
    if len(digits) != 16 or not digits.isdigit():
        raise ValueError("IMEISV must contain 15 or 16 digits")

    ident = bytes([(int(digits[0]) << 4) | 0x05])
    ident += bcd(digits[1:])
    return ident
