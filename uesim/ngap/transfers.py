"""PDU session resource transfer structures (the N3 side of session setup)."""
import logging
import os
import struct

from .codec import ASN_LOCK, ngap_type
from .constants import QOS_SETUP_REQ_LIST_IE

log = logging.getLogger("sim")


def decode_qfis(transfer):
    try:
        obj = ngap_type("PDUSessionResourceSetupRequestTransfer")
        with ASN_LOCK:
            obj.from_aper(transfer)
            v = obj.get_val()
        for i in v["protocolIEs"]:
            if i["id"] == QOS_SETUP_REQ_LIST_IE:
                return [x["qosFlowIdentifier"] for x in i["value"][1]]
    except Exception as e:
        log.warning("could not decode request transfer (using QFI 1): %s", e)
    return [1]


def response_transfer(qfis, n3_ip):
    """n3_ip: 4 packed bytes."""
    obj = ngap_type("PDUSessionResourceSetupResponseTransfer")
    ip = struct.unpack("!I", n3_ip)[0]
    with ASN_LOCK:
        obj.set_val({"dLQosFlowPerTNLInformation": {
            "uPTransportLayerInformation": ("gTPTunnel", {
                "transportLayerAddress": (ip, 32), "gTP-TEID": os.urandom(4)}),
            "associatedQosFlowList": [{"qosFlowIdentifier": q} for q in qfis]}})
        return obj.to_aper()
