"""UE-requested PDU session release."""
import logging

from ...nas import constants as c
from ...nas import encoder
from ...ngap import PROC

log = logging.getLogger("sim")


def run(ue, psi):
    ue.pti = ue.pti % 254 + 1
    ue.pdu_released = None
    ue.ul_protected(encoder.pdu_session_release_request(psi, ue.pti), c.SHT_INTEGRITY_CIPHERED)
    log.info("UE: PDU Session %d Release Request sent (PTI %d)", psi, ue.pti)
    while ue.pdu_released != psi:
        # the Command arrives in a PDU Session Resource Release Command, or in a plain DL NAS Transport
        m = ue.wait({PROC["PDUSessionResourceRelease"], PROC["DownlinkNASTransport"]})
        if m.code == PROC["PDUSessionResourceRelease"]:
            ue.ngap.pdu_session_resource_release(m)
        ue.ngap.deliver_nas(m)