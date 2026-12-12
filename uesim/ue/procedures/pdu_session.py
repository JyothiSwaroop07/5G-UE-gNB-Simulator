"""PDU session establishment."""
import logging

from ...nas import constants as c
from ...nas import encoder
from ...ngap import PROC

log = logging.getLogger("sim")


def run(ue, apn=None):
    s0 = ue.gnb.cfg["snssais"][0]
    dnn = apn or ue.dnn
    psi = ue.next_psi
    if psi > 15:
        raise RuntimeError("Maximum PDU Session Identity reached (15)")

    plain = encoder.pdu_session_establishment_request(psi, dnn, s0["sst"], s0.get("sd"))
    ue.pdu_accept = False
    ue.ul_protected(plain, c.SHT_INTEGRITY_CIPHERED)
    log.info("UE: PDU Session %d Establishment Request sent (DNN %s)", psi, dnn)
    while not ue.pdu_accept:
        m = ue.gnb.wait({PROC["PDUSessionResourceSetup"], PROC["DownlinkNASTransport"],
                         PROC["InitialContextSetup"]})
        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)
        if m.code == PROC["PDUSessionResourceSetup"]:
            ue.ngap.pdu_session_resource_setup(m)
        ue.ngap.deliver_nas(m)
