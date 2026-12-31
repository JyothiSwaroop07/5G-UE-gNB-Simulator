"""PDU session resource transfer structures (the N3 side of session setup)."""
import logging
import os
import struct

from .codec import ASN_LOCK, ngap_type
from .constants import QOS_ADD_MOD_REQ_LIST_IE, QOS_SETUP_REQ_LIST_IE

log = logging.getLogger("sim")

HO_TAG = b"UEHO"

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

def _gtp_tunnel(n3_ip):
    ip = struct.unpack("!I", n3_ip)[0]
    return ("gTPTunnel", {"transportLayerAddress": (ip, 32), "gTP-TEID": os.urandom(4)})


def _encode(type_name, value):
    obj = ngap_type(type_name)
    with ASN_LOCK:
        obj.set_val(value)
        return obj.to_aper()


def handover_required_transfer():
    return _encode("HandoverRequiredTransfer", {"directForwardingPathAvailability": "direct-path-available"})


def handover_ack_transfer(qfis, n3_ip):
    """Target gNB's new N3 tunnel, answering a Handover Request."""
    return _encode("HandoverRequestAcknowledgeTransfer", {
        "dL-NGU-UP-TNLInformation": _gtp_tunnel(n3_ip),
        "qosFlowSetupResponseList": [{"qosFlowIdentifier": q} for q in qfis]})


def path_switch_transfer(qfis, n3_ip):
    """Target gNB's new N3 tunnel, sent in the Path Switch Request."""
    return _encode("PathSwitchRequestTransfer", {
        "dL-NGU-UP-TNLInformation": _gtp_tunnel(n3_ip),
        "qosFlowAcceptedList": [{"qosFlowIdentifier": q} for q in qfis]})

def _rrc_handover_preparation_information():
    """Minimal valid RRC HandoverPreparationInformation (empty UE capability list)."""
    from pycrate_asn1dir import RRCNR
    obj = RRCNR.NR_InterNodeDefinitions.HandoverPreparationInformation
    with ASN_LOCK:
        obj.set_val({"criticalExtensions": ("c1", ("handoverPreparationInformation",
                                                    {"ue-CapabilityRAT-List": []}))})
        return obj.to_uper()


def _rrc_handover_command():
    """Minimal valid RRC HandoverCommand carrying an empty RRCReconfiguration."""
    from pycrate_asn1dir import RRCNR
    with ASN_LOCK:
        rec = RRCNR.NR_RRC_Definitions.RRCReconfiguration
        rec.set_val({"rrc-TransactionIdentifier": 0,
                     "criticalExtensions": ("rrcReconfiguration", {})})
        message = rec.to_uper()
        obj = RRCNR.NR_InterNodeDefinitions.HandoverCommand
        obj.set_val({"criticalExtensions": ("c1", ("handoverCommand",
                                                    {"handoverCommandMessage": message}))})
        return obj.to_uper()

def ho_tag(gnb_id, ran_id):
    """Marks a handover as ours: the source gNB and RAN-UE-NGAP-ID. The AMF passes the container on untouched,
    so the Handover Request at the target gNB still carries it, whatever AMF-UE-NGAP-ID the target AMF chose."""
    return HO_TAG + gnb_id.to_bytes(4, "big") + ran_id.to_bytes(4, "big")


def read_ho_tag(container):
    """(source gNB ID, source RAN-UE-NGAP-ID) from a container made with `ho_tag`, else None."""
    if not isinstance(container, (bytes, bytearray)):
        return None
    i = bytes(container).find(HO_TAG)
    if i < 0 or len(container) < i + 12:
        return None
    return (int.from_bytes(container[i + 4:i + 8], "big"), int.from_bytes(container[i + 8:i + 12], "big"))


def source_to_target_container(plmn, source_cell, target_cell, tag=b""):
    """Opaque to the AMF; carries the target cell the source gNB picked and the UE history."""
    src = ("nR-CGI", {"pLMNIdentity": plmn, "nRCellIdentity": (source_cell, 36)})
    return _encode("SourceNGRANNode-ToTargetNGRANNode-TransparentContainer", {
        "rRCContainer": _rrc_handover_preparation_information() + tag,
        "targetCell-ID": ("nR-CGI", {"pLMNIdentity": plmn, "nRCellIdentity": (target_cell, 36)}),
        "uEHistoryInformation": [{"lastVisitedCellInformation": ("nGRANCell", {
            "globalCellID": src, "cellType": {"cellSize": "small"}, "timeUEStayedInCell": 10,
            "hOCauseValue": ("radioNetwork", "handover-desirable-for-radio-reason")})}]})


def target_to_source_container():
    return _encode("TargetNGRANNode-ToSourceNGRANNode-TransparentContainer",
                   {"rRCContainer": _rrc_handover_command()})

def decode_modify_qfis(transfer):
    """QFIs the AMF/SMF asks the gNB to add or modify (PDU Session Resource Modify Request).

    `transfer` is raw APER, or already decoded as ("TypeName", value) when the NGAP decoder opened it.
    """
    try:
        if isinstance(transfer, tuple):
            v = transfer[1]
        else:
            obj = ngap_type("PDUSessionResourceModifyRequestTransfer")
            with ASN_LOCK:
                obj.from_aper(transfer)
                v = obj.get_val()
        for i in v["protocolIEs"]:
            if i["id"] == QOS_ADD_MOD_REQ_LIST_IE:
                return [x["qosFlowIdentifier"] for x in i["value"][1]]
    except Exception as e:
        log.warning("could not decode modify request transfer (reporting no QoS flows): %s", e)
    return []


def modify_response_transfer(qfis):
    """Accept the added or modified QoS flows; no user-plane tunnel change."""
    value = {"qosFlowAddOrModifyResponseList": [{"qosFlowIdentifier": q} for q in qfis]} if qfis else {}
    return _encode("PDUSessionResourceModifyResponseTransfer", value)

def release_response_transfer():
    """Answer to a PDU Session Resource Release Command: nothing to report."""
    return _encode("PDUSessionResourceReleaseResponseTransfer", {})