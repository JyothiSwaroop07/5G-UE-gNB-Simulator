"""gNB-initiated UE context release (user inactivity)."""
import logging

from ...ngap import PROC, messages

log = logging.getLogger("sim")


def run(ue):
    ue.gnb.send(messages.ue_context_release_request(ue.amf_id, ue.ran_id), "UEContextReleaseRequest")
    log.info("gNB%d: UE Context Release Request sent", ue.gnb.id)
    ue.gnb.wait({PROC["UEContextRelease"]})
    ue.ngap.release_complete()
    log.info("gNB%d: UE Context Release Complete sent -> UE is now CM-IDLE", ue.gnb.id)
