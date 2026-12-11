"""Builders for every NGAP message the gNB sends. Each returns encoded bytes."""
from .codec import enc, ie


def _ue_ids(amf_id, ran_id, crit):
    return [ie("AMF-UE-NGAP-ID", crit, amf_id), ie("RAN-UE-NGAP-ID", crit, ran_id)]


def ng_setup_request(plmn, gnb_id, gnb_id_bits, tacs, slices):
    snssais = [{"s-NSSAI": {"sST": bytes([s["sst"]]), "sD": bytes.fromhex(s["sd"])}}
               if s.get("sd") else {"s-NSSAI": {"sST": bytes([s["sst"]])}}
               for s in slices]
    tas = [{"tAC": tac, "broadcastPLMNList": [
                {"pLMNIdentity": plmn, "tAISliceSupportList": snssais}]}
           for tac in tacs]
    ies = [
        ie("GlobalRANNodeID", "reject",
           ("globalGNB-ID", {"pLMNIdentity": plmn, "gNB-ID": ("gNB-ID", (gnb_id, gnb_id_bits))})),
        ie("RANNodeName", "ignore", "gnb%d" % gnb_id),
        ie("SupportedTAList", "reject", tas),
        ie("DefaultPagingDRX", "ignore", "v256", type_name="PagingDRX"),
    ]
    return enc("initiatingMessage", "NGSetup", "NGSetupRequest", ies)


def initial_ue_message(ran_id, nas, uli, cause, s_tmsi=None):
    ies = [ie("RAN-UE-NGAP-ID", "reject", ran_id),
           ie("NAS-PDU", "reject", nas),
           ie("UserLocationInformation", "reject", uli),
           ie("RRCEstablishmentCause", "ignore", cause)]
    if s_tmsi:
        ies.append(ie("FiveG-S-TMSI", "reject", {
            "aMFSetID": (s_tmsi[0], 10), "aMFPointer": (s_tmsi[1], 6), "fiveG-TMSI": s_tmsi[2]}))
    ies.append(ie("UEContextRequest", "ignore", "requested"))
    return enc("initiatingMessage", "InitialUEMessage", "InitialUEMessage", ies, "ignore")


def uplink_nas_transport(amf_id, ran_id, nas, uli):
    ies = _ue_ids(amf_id, ran_id, "reject") + [
        ie("NAS-PDU", "reject", nas),
        ie("UserLocationInformation", "ignore", uli)]
    return enc("initiatingMessage", "UplinkNASTransport", "UplinkNASTransport", ies, "ignore")


def initial_context_setup_response(amf_id, ran_id, session_items):
    ies = _ue_ids(amf_id, ran_id, "ignore")
    if session_items:
        ies.append(ie("PDUSessionResourceSetupListCxtRes", "ignore", session_items))
    return enc("successfulOutcome", "InitialContextSetup", "InitialContextSetupResponse", ies)


def pdu_session_resource_setup_response(amf_id, ran_id, session_items):
    ies = _ue_ids(amf_id, ran_id, "ignore")
    if session_items:
        ies.append(ie("PDUSessionResourceSetupListSURes", "ignore", session_items))
    return enc("successfulOutcome", "PDUSessionResourceSetup", "PDUSessionResourceSetupResponse", ies)


def ue_context_release_request(amf_id, ran_id):
    ies = _ue_ids(amf_id, ran_id, "reject") + [
        ie("Cause", "ignore", ("radioNetwork", "user-inactivity"))]
    return enc("initiatingMessage", "UEContextReleaseRequest", "UEContextReleaseRequest", ies, "ignore")


def ue_context_release_complete(amf_id, ran_id):
    return enc("successfulOutcome", "UEContextRelease", "UEContextReleaseComplete",
               _ue_ids(amf_id, ran_id, "ignore"))
