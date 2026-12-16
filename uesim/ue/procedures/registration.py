"""Initial registration."""
import logging

from ...nas import constants as c
from ...nas import encoder, identity
from ...ngap import PROC

log = logging.getLogger("sim")


def build_request(ue, registration_type=c.REGISTRATION_INITIAL, use_guti=False):
    if use_guti:
        if ue.s_tmsi is None or ue.amf_region_id is None:
            raise RuntimeError("5G-GUTI not available")
        mobile_id = identity.guti(ue.guti_plmn, ue.amf_region_id, ue.s_tmsi)
        ksi = ue.security.ksi & 0x07   # ngKSI of the current context
    else:
        mobile_id = identity.suci(ue.home_mcc, ue.home_mnc, ue.msin)
        ksi = c.KSI_NONE
    return encoder.registration_request(registration_type, ksi, mobile_id, ue.gnb.cfg["snssais"])


def run(ue):
    ue.reg_req = build_request(ue)
    ue.initial_ue(ue.reg_req, "mo-Signalling")
    log.info("UE: Registration Request sent on gNB%d", ue.gnb.id)
    while not ue.registered:
        m = ue.gnb.wait({PROC["DownlinkNASTransport"], PROC["InitialContextSetup"]})
        ue.ngap.update_amf_id(m)
        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)
        ue.ngap.deliver_nas(m)
