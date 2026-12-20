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


def dec_header(buf):
    """Kind and procedure code only, for a message whose body pycrate cannot decode."""
    if len(buf) < 2 or ((buf[0] >> 5) & 3) > 2:
        return None
    kind = ("initiatingMessage", "successfulOutcome", "unsuccessfulOutcome")[(buf[0] >> 5) & 3]
    return Msg(kind, buf[1], "Undecoded(procedure %d)" % buf[1], {})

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
