"""Registration update from CM-IDLE: mobility (new gNB), periodic, or re-registration with GUTI."""
import logging
import time

from ...nas import constants as c
from ...ngap import PROC
from ...utils import parse_dur
from . import registration

log = logging.getLogger("sim")

NAMES = {
    c.REGISTRATION_INITIAL: "Initial Registration (5G-GUTI)",
    c.REGISTRATION_MOBILITY: "Mobility Registration Update",
    c.REGISTRATION_PERIODIC: "Periodic Registration Update",
}


def run(ue, target_gnb, tac=None, registration_type=c.REGISTRATION_MOBILITY):
    name = NAMES[registration_type]

    if not ue.registered or ue.s_tmsi is None:
        raise RuntimeError("UE must be initially registered")
    if ue.context_active:
        raise RuntimeError("Release the current UE context first (CM-IDLE required)")

    # If the UE is moving to a new gNB or a new TAC is specified, update the UE's TAC and gNB.
    if target_gnb is not ue.gnb or tac is not None:
        ue.tac = target_gnb.select_tac(tac)
    ue.gnb = target_gnb          # initial_ue() below moves the UE's routing entries to it
    ue.registered = False

    # also kept for the Security Mode Complete NAS container
    ue.reg_req = registration.build_request(ue, registration_type, use_guti=True)
    ue.initial_ue(ue.security.protect(ue.reg_req, c.SHT_INTEGRITY), "mo-Signalling", ue.s_tmsi)
    log.info("UE: %s sent via gNB%d TAC=%s", name, ue.gnb.id, (ue.tac or ue.gnb.active_tac).hex())

    deadline = time.time() + parse_dur(ue.scen.get("procedure_timeout", "60s"))
    while not ue.registered:
        m = ue.wait({PROC["DownlinkNASTransport"], PROC["InitialContextSetup"],
                         PROC["UEContextRelease"]},
                        max(1.0, deadline - time.time()))
        ue.ngap.update_amf_id(m)

        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)
            # fall through: ICS can carry Registration Accept in NAS-PDU

        if m.code == PROC["UEContextRelease"] and m.kind == "initiatingMessage":
            log.info("gNB%d: UE Context Release Command received", ue.gnb.id)
            ue.ngap.release_complete()
            log.info("gNB%d: UE Context Release Complete sent", ue.gnb.id)
            continue

        ue.ngap.deliver_nas(m)

    log.info("UE: %s accepted on gNB%d", name, ue.gnb.id)