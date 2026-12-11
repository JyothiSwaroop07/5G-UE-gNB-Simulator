"""UE-initiated deregistration over 3GPP access, from CM-IDLE or CM-CONNECTED."""
import logging
import time

from ...nas import constants as c
from ...nas import encoder, identity
from ...ngap import PROC
from ...utils import parse_dur

log = logging.getLogger("sim")


def run(ue, switch_off=False):
    if not ue.registered or ue.s_tmsi is None or ue.amf_region_id is None:
        raise RuntimeError("UE must be registered before deregistration")

    mobile_id = identity.guti(ue.guti_plmn, ue.amf_region_id, ue.s_tmsi)
    plain = encoder.deregistration_request(ue.security.ksi, switch_off, mobile_id)
    ue.dereg_accepted = False
    if ue.context_active:
        ue.ul_protected(plain, c.SHT_INTEGRITY_CIPHERED)
    else:
        ue.initial_ue(ue.security.protect(plain, c.SHT_INTEGRITY), "mo-Signalling", ue.s_tmsi)
    log.info("UE: Deregistration Request sent on gNB%d (%s)", ue.gnb.id,
             "switch-off" if switch_off else "normal")

    _wait_for_release(ue)

    if not switch_off and not ue.dereg_accepted:
        raise RuntimeError("UE context released without Deregistration Accept")
    ue.registered = False
    ue.s_tmsi = None
    ue.pdu_accept = False
    ue.pdu_ip = None
    log.info("UE: deregistered")


def _wait_for_release(ue):
    deadline = time.time() + parse_dur(ue.scen.get("procedure_timeout", "60s"))
    while True:
        m = ue.gnb.wait({PROC["DownlinkNASTransport"], PROC["InitialContextSetup"],
                         PROC["UEContextRelease"]},
                        max(1.0, deadline - time.time()))
        ue.ngap.update_amf_id(m)

        if m.code == PROC["UEContextRelease"]:
            ue.ngap.update_amf_id_from_release(m)
            ue.ngap.release_complete()
            log.info("gNB%d: UE Context Release Complete sent", ue.gnb.id)
            return

        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)
        ue.ngap.deliver_nas(m)