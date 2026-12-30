"""APER encode/decode. pycrate objects are global, so every access takes ASN_LOCK."""
import collections
import threading

from pycrate_asn1dir import NGAP

from .constants import IE, PROC

PDU = NGAP.NGAP_PDU_Descriptions.NGAP_PDU
ASN_LOCK = threading.Lock()
Msg = collections.namedtuple("Msg", "kind code name ies")


def ngap_type(name):
    name = name.replace("-", "_")
    """Find an ASN.1 type (e.g. a *Transfer structure) in whichever NGAP module defines it."""
    for modname in ("NGAP_IEs", "NGAP_PDU_Contents", "NGAP_Containers",
                    "NGAP_CommonDataTypes", "NGAP_PDU_Descriptions"):
        mod = getattr(NGAP, modname, None)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    raise AttributeError("ASN.1 type %s not found in pycrate NGAP modules" % name)


def _length(buf, i):
    """APER length determinant at buf[i]: (length, bytes used)."""
    if buf[i] & 0x80 == 0:
        return buf[i], 1
    if buf[i] & 0xC0 == 0x80:
        return ((buf[i] & 0x3F) << 8) | buf[i + 1], 2
    raise ValueError("fragmented")


def _scan_ids(buf):
    """AMF-UE-NGAP-ID and RAN-UE-NGAP-ID read straight from the APER bytes of a message pycrate cannot decode.

    Walks the list of protocolIEs without decoding their contents, so a bad IE somewhere else in the message
    does not matter. Best effort: whatever was found before anything unexpected is returned."""
    found = {}
    try:
        i = 3                                     # message type, procedure code, criticality
        n, used = _length(buf, i)
        i += used + 1                             # the value, then its extension bit byte
        count = (buf[i] << 8) | buf[i + 1]
        i += 2
        for _ in range(count):
            ie_id = (buf[i] << 8) | buf[i + 1]
            i += 3                                # id (2 bytes), criticality
            n, used = _length(buf, i)
            i += used
            v = buf[i:i + n]
            i += n
            if ie_id == IE["AMF-UE-NGAP-ID"]:     # INTEGER (0..2^40-1): 3 bit length, then the octets
                found[ie_id] = int.from_bytes(v[1:1 + (v[0] >> 5) + 1], "big")
            elif ie_id == IE["RAN-UE-NGAP-ID"]:   # INTEGER (0..2^32-1): 2 bit length, then the octets
                found[ie_id] = int.from_bytes(v[1:1 + (v[0] >> 6) + 1], "big")
            if len(found) == 2:
                break
    except (IndexError, ValueError):
        pass
    return found


def dec_header(buf):
    """Kind, procedure code and the UE IDs, for a message whose body pycrate cannot decode."""
    if len(buf) < 2 or ((buf[0] >> 5) & 3) > 2:
        return None
    kind = ("initiatingMessage", "successfulOutcome", "unsuccessfulOutcome")[(buf[0] >> 5) & 3]
    return Msg(kind, buf[1], "Undecoded(procedure %d)" % buf[1], _scan_ids(buf))

def ie(key, crit, val, type_name=None):
    """One protocolIE. `key` indexes IE; `type_name` only if the ASN.1 type is named differently."""
    return {"id": IE[key], "criticality": crit, "value": (type_name or key, val)}


def enc(kind, proc, msg_name, ies, crit="reject"):
    with ASN_LOCK:
        PDU.set_val((kind, {"procedureCode": PROC[proc], "criticality": crit,
                            "value": (msg_name, {"protocolIEs": ies})}))
        return PDU.to_aper()


def dec(buf):
    with ASN_LOCK:
        PDU.from_aper(buf)
        kind, body = PDU.get_val()
    name, content = body["value"]
    ies = {}
    for i in content.get("protocolIEs", []):
        ies[i["id"]] = i["value"][1]
    return Msg(kind, body["procedureCode"], name, ies)
