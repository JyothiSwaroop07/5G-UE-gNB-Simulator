"""Paging, then mobile-terminated Service Request."""
import logging
import time

from ...nas import constants as c
from ...nas import encoder, identity
from ...ngap import IE, PROC
from ...utils import parse_dur

log = logging.getLogger("sim")


def _pages_us(ue, m):
    ident = m.ies.get(IE["UEPagingIdentity"])
    try:
        t = ident[1]
        return (t["aMFSetID"][0], t["aMFPointer"][0], bytes(t["fiveG-TMSI"])) == ue.s_tmsi
    except Exception:
        return False


def wait_paging(ue):
    """Ignore the first N Paging messages for this UE, return on number N+1."""
    retries = int(ue.scen.get("paging_retries_before_response", 3))
    needed = retries + 1
    tmo = parse_dur(ue.scen.get("paging_wait_timeout", "600s"))
    seen = 0
    log.info(">>> UE idle. TRIGGER PAGING FROM AMF NOW. UE will answer on Paging message #%d "
             "(initial + %d retries).", needed, retries)
    end = time.time() + tmo
    while True:
        m = ue.gnb.wait({PROC["Paging"]}, max(1.0, end - time.time()))
        if not _pages_us(ue, m):
            log.info("Paging for another UE ignored")
            continue
        seen += 1
        if seen < needed:
            log.info("UE: Paging #%d received -> ignoring (waiting for #%d)", seen, needed)
            continue
        log.info("UE: Paging #%d received -> responding with Service Request", seen)
        return


def run(ue):
    plain = encoder.service_request(ue.security.ksi, identity.s_tmsi_identity(ue.s_tmsi))
    ue.service_accepted = False
    ue.initial_ue(ue.security.protect(plain, c.SHT_INTEGRITY), "mt-Access", ue.s_tmsi)
    while not ue.service_accepted:
        m = ue.gnb.wait({PROC["InitialContextSetup"], PROC["DownlinkNASTransport"]})
        ue.ngap.update_amf_id(m)
        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)
        ue.ngap.deliver_nas(m)
