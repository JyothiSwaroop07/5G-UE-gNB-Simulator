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
