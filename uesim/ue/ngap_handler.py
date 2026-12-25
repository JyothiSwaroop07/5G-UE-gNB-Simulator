"""gNB-side reaction to downlink NGAP messages concerning the UE."""
import logging

from ..ngap import IE, messages, transfers

log = logging.getLogger("sim")


class NgapHandler:
    def __init__(self, ue):
        self.ue = ue

    def update_amf_id(self, m):
        self.ue.amf_id = m.ies.get(IE["AMF-UE-NGAP-ID"], self.ue.amf_id)

    def update_amf_id_from_release(self, m):
        """UE Context Release Command carries UE-NGAP-IDs, not AMF-UE-NGAP-ID."""
        ids = m.ies.get(IE["UE-NGAP-IDs"])
        if ids:
            self.ue.amf_id = ids[1]["aMF-UE-NGAP-ID"] if ids[0] == "uE-NGAP-ID-pair" else ids[1]

    def deliver_nas(self, m):
        """Pass the message's top-level NAS-PDU, if any, to the UE."""
        nas = m.ies.get(IE["NAS-PDU"])
        if nas:
            self.ue.nas.handle(bytes(nas))

    def initial_context_setup(self, m):
        ue = self.ue
        items = m.ies.get(IE["PDUSessionResourceSetupListCxtReq"])
        res = ue.gnb.setup_items_response(items, ue.scen.get("n3_ip")) if items else None
        ue.gnb.send(messages.initial_context_setup_response(ue.amf_id, ue.ran_id, res),
                    "InitialContextSetupResponse")
        ue.context_active = True
        log.info("gNB%d: Initial Context Setup Response sent", ue.gnb.id)
        for it in items or []:
            if it.get("nAS-PDU"):
                ue.nas.handle(bytes(it["nAS-PDU"]))

    def pdu_session_resource_setup(self, m):
        ue = self.ue
        items = m.ies.get(IE["PDUSessionResourceSetupListSUReq"], [])
        res = ue.gnb.setup_items_response(items, ue.scen.get("n3_ip"))
        ue.gnb.send(messages.pdu_session_resource_setup_response(ue.amf_id, ue.ran_id, res),
                    "PDUSessionResourceSetupResponse")
        log.info("gNB%d: PDU Session Resource Setup Response sent", ue.gnb.id)
        for it in items:
            if it.get("pDUSessionNAS-PDU"):
                ue.nas.handle(bytes(it["pDUSessionNAS-PDU"]))

    def pdu_session_resource_modify(self, m):
        ue = self.ue
        items = m.ies.get(IE["PDUSessionResourceModifyListModReq"], [])
        res = []
        for it in items:
            tr = it.get("pDUSessionResourceModifyRequestTransfer")
            qfis = transfers.decode_modify_qfis(tr) if tr is not None else []
            res.append({"pDUSessionID": it["pDUSessionID"],
                        "pDUSessionResourceModifyResponseTransfer": transfers.modify_response_transfer(qfis)})
        ue.gnb.send(messages.pdu_session_resource_modify_response(ue.amf_id, ue.ran_id, res),
                    "PDUSessionResourceModifyResponse")
        log.info("gNB%d: PDU Session Resource Modify Response sent", ue.gnb.id)
        for it in items:
            if it.get("nAS-PDU"):
                ue.nas.handle(bytes(it["nAS-PDU"]))

    def pdu_session_resource_release(self, m):
        """PDU Session Resource Release Command: answer for every listed session. The NAS message
        (the 5GSM Release Command) is handed to the UE by deliver_nas()."""
        ue = self.ue
        items = m.ies.get(IE["PDUSessionResourceToReleaseListRelCmd"], [])
        res = [{"pDUSessionID": it["pDUSessionID"],
                "pDUSessionResourceReleaseResponseTransfer": transfers.release_response_transfer()}
               for it in items]
        ue.gnb.send(messages.pdu_session_resource_release_response(ue.amf_id, ue.ran_id, res),
                    "PDUSessionResourceReleaseResponse")
        log.info("gNB%d: PDU Session Resource Release Response sent", ue.gnb.id)

    def release_complete(self):
        ue = self.ue
        ue.gnb.send(messages.ue_context_release_complete(ue.amf_id, ue.ran_id),
                    "UEContextReleaseComplete")
        ue.context_active = False
