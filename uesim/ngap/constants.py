"""Procedure codes and IE ids, resolved against pycrate's NGAP_Constants when possible."""
import logging

from pycrate_asn1dir import NGAP

log = logging.getLogger("sim")

PROC = {
    "NGSetup": 21, "InitialUEMessage": 15, "UplinkNASTransport": 46,
    "DownlinkNASTransport": 4, "InitialContextSetup": 14,
    "PDUSessionResourceSetup": 29,  "PDUSessionResourceModify": 26, "UEContextRelease": 41,
    "PDUSessionResourceSetup": 29, "PDUSessionResourceModify": 26, "PDUSessionResourceRelease": 28,
    "UEContextRelease": 41,
    "UEContextReleaseRequest": 42, "Paging": 24, 
    "HandoverPreparation": 12, "HandoverResourceAllocation": 13,
    "HandoverNotification": 11, "PathSwitchRequest": 25,
}
IE = {
    "AMF-UE-NGAP-ID": 10, "RAN-UE-NGAP-ID": 85, "NAS-PDU": 38, "Cause": 15,
    "GlobalRANNodeID": 27, "RANNodeName": 82, "SupportedTAList": 102,
    "DefaultPagingDRX": 21, "UserLocationInformation": 121,
    "RRCEstablishmentCause": 90, "UEContextRequest": 112,
    "FiveG-S-TMSI": 26, "UEPagingIdentity": 115, "UE-NGAP-IDs": 114,
    "PDUSessionResourceSetupListSUReq": 74,
    "PDUSessionResourceSetupListSURes": 75,
    "PDUSessionResourceSetupListCxtReq": 71,
    "PDUSessionResourceSetupListCxtRes": 72,
    "PDUSessionResourceModifyListModReq": 64,
    "PDUSessionResourceModifyListModRes": 65,
    "PDUSessionResourceToReleaseListRelCmd": 79,
    "PDUSessionResourceReleasedListRelRes": 70,
    "HandoverType": 29, "TargetID": 105, "PDUSessionResourceListHORqd": 61,
    "SourceToTarget-TransparentContainer": 101,
    "TargetToSource-TransparentContainer": 106,
    "PDUSessionResourceAdmittedList": 53, "PDUSessionResourceSetupListHOReq": 73,
    "SourceAMF-UE-NGAP-ID": 100, "UESecurityCapabilities": 119,
    "PDUSessionResourceToBeSwitchedDLList": 76,
    "PDUSessionResourceSwitchedList": 77,
}
QOS_SETUP_REQ_LIST_IE = 136  # QosFlowSetupRequestList (inside request transfer)
QOS_ADD_MOD_REQ_LIST_IE = 135  # QosFlowAddOrModifyRequestList (inside modify request transfer)


def resolve_constants():
    """Update PROC/IE in place so every importer sees the resolved values."""
    C = getattr(NGAP, "NGAP_Constants", None)
    if C is None:
        return
    for table in (PROC, IE):
        for n in list(table):
            try:
                v = getattr(C, "id_" + n.replace("-", "_")).get_val()
                if isinstance(v, int) and v != table[n]:
                    log.warning("constant %s: using %d from pycrate (was %d)", n, v, table[n])
                    table[n] = v
            except Exception:
                pass
