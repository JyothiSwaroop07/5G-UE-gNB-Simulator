"""Handover of a CM-CONNECTED UE to another gNB: Xn (Path Switch) or N2 (through the AMF).

The Xn interface between the simulated gNBs is not implemented; only its result is
simulated. What the AMF sees is real NGAP.
"""
import logging
import time

from ...ngap import IE, PROC, messages, transfers
from ...utils import parse_dur
from ...nas import constants as c
from . import registration

log = logging.getLogger("sim")

# the UE security capabilities of the Registration Request: NEA0, NIA1
SEC_CAPS = {"nRencryptionAlgorithms": (0, 16), "nRintegrityProtectionAlgorithms": (0x8000, 16),
            "eUTRAencryptionAlgorithms": (0, 16), "eUTRAintegrityProtectionAlgorithms": (0, 16)}


def _check(ue, target):
    if not ue.registered or not ue.context_active:
        raise RuntimeError("UE must be registered and CM-CONNECTED")
    if ue.pdu_ip is None:
        raise RuntimeError("Establish a PDU session first; handover needs one to move")
    if target is ue.gnb:
        raise ValueError("Target gNB is already the serving gNB")


def _timeout(ue):
    return parse_dur(ue.scen.get("procedure_timeout", "60s"))


def _cause(m):
    return m.ies.get(IE["Cause"]) or "no cause (IEs %s)" % sorted(m.ies)


def _poll(pairs, timeout):
    """Wait for the first message on any of several sources. pairs: [(gnb or ue, {codes})]."""
    end = time.time() + timeout
    while time.time() < end:
        for src, codes in pairs:
            try:
                return src, src.wait(codes, 0.2)
            except TimeoutError:
                pass
    raise TimeoutError("timeout waiting for the AMF during handover")


def _wants_registration(source, target, register):
    """None = decide: the UE registers after a handover that changes AMF."""
    return register if register is not None else source.amf_addr != target.amf_addr


STATE_MISMATCH = 101   # 5GMM cause: message not compatible with the protocol state
REGISTRATION_ATTEMPTS = 3


def _mm_status(m):
    """5GMM cause if this downlink message carries a 5GMM Status, else None."""
    nas = m.ies.get(IE["NAS-PDU"])
    if not nas or len(nas) < 4:
        return None
    nas = bytes(nas)
    inner = nas if nas[1] & 0x0F == c.SHT_PLAIN else nas[7:]
    if len(inner) >= 4 and inner[0] == c.EPD_5GMM and inner[2] == c.STATUS_5GMM:
        return inner[3]
    return None


def _await_registration_accept(ue, deadline):
    """True once registered; False if the AMF said 'wrong state' and the request must be resent."""
    while not ue.registered:
        m = ue.wait({PROC["DownlinkNASTransport"], PROC["UEContextRelease"]},
                    max(1.0, deadline - time.time()))
        ue.ngap.update_amf_id(m)
        if m.code == PROC["UEContextRelease"]:
            ue.ngap.update_amf_id_from_release(m)
            ue.ngap.release_complete()
            raise RuntimeError("AMF released the UE during the registration update: %s" % (_cause(m),))
        if _mm_status(m) == STATE_MISMATCH:
            return False
        ue.ngap.deliver_nas(m)
    return True


def _registration_update(ue):
    """Mobility Registration Update from CM-CONNECTED, on the target gNB's NG connection.

    After an inter-AMF handover the target AMF waits a few seconds for this and
    releases the UE if it does not come. It also needs a moment after the Handover
    Notify before it accepts one, so the request waits scenario.handover_registration_delay
    (default 1s) and is resent if the AMF still answers 5GMM status 101.
    """
    delay = parse_dur(ue.scen.get("handover_registration_delay", "1s"))
    deadline = time.time() + _timeout(ue)
    ue.registered = False
    for attempt in range(1, REGISTRATION_ATTEMPTS + 1):
        time.sleep(delay)
        ue.reg_req = registration.build_request(ue, c.REGISTRATION_MOBILITY, use_guti=True)
        # connected with an active security context: integrity protected and ciphered
        ue.ul_nas(ue.security.protect(ue.reg_req, c.SHT_INTEGRITY_CIPHERED))
        log.info("UE: Mobility Registration Update sent via gNB%d (attempt %d)", ue.gnb.id, attempt)
        if _await_registration_accept(ue, deadline):
            log.info("UE: Mobility Registration Update accepted on gNB%d", ue.gnb.id)
            return
        log.warning("gNB%d: AMF answered 5GMM status 101 (not ready yet), resending", ue.gnb.id)
    raise RuntimeError("AMF answered 5GMM status 101 (message not compatible with the protocol "
                       "state) to every Mobility Registration Update")


def xn(ue, target, tac=None, register=None):
    """Xn handover: the UE is already on the target; the target asks the AMF to switch the path.

    Returns True if the UE also sent a Mobility Registration Update."""
    _check(ue, target)
    source = ue.gnb
    if source.amf_addr != target.amf_addr:
        log.warning("gNB%d and gNB%d use different AMFs (%s, %s); Path Switch needs the target "
                    "AMF to know this UE", source.id, target.id, source.amf_addr, target.amf_addr)
    target.select_tac(tac)
    source_amf_id, source_ran_id = ue.amf_id, ue.ran_id
    log.info("Xn: UE moves gNB%d -> gNB%d (Xn signalling simulated)", source.id, target.id)

    ue.attach(target)       # the target gNB chooses the RAN-UE-NGAP-ID
    try:
        items = [{"pDUSessionID": ue.psi, "pathSwitchRequestTransfer": transfers.path_switch_transfer(
            ue.qfis, target.n3_ip(ue.scen.get("n3_ip")))}]
        target.send(messages.path_switch_request(ue.ran_id, source_amf_id, target.uli(), SEC_CAPS, items),
                    "PathSwitchRequest")
        m = ue.wait({PROC["PathSwitchRequest"]}, _timeout(ue))
        if m.kind != "successfulOutcome":
            raise RuntimeError("Path Switch Request failed: %s" % (_cause(m),))
    except Exception:
        ue.attach(source, source_ran_id)        # still on the source
        raise
    ue.amf_id = m.ies.get(IE["AMF-UE-NGAP-ID"], source_amf_id)
    log.info("gNB%d: Path Switch Request Acknowledge received (AMF-UE-NGAP-ID %s)", target.id, ue.amf_id)
    if _wants_registration(source, target, register):
        _registration_update(ue)
        return True
    return False


def _released_amf_id(m, default):
    ids = m.ies.get(IE["UE-NGAP-IDs"])
    if not ids:
        return default
    return ids[1]["aMF-UE-NGAP-ID"] if ids[0] == "uE-NGAP-ID-pair" else ids[1]


def n2(ue, target, tac=None, register=None):
    """N2 handover: Handover Required to the AMF, which runs it through the target gNB.

    Two messages reach a gNB before the UE is bound to it (the Handover Request at the target, the UE Context
    Release at the source once the UE has moved), so each gNB gets a mailbox for them. That keeps many UEs
    handing over at the same time from taking each other's messages.

    Returns True if the UE also sent a Mobility Registration Update."""
    _check(ue, target)
    source = ue.gnb
    ho_keys, rel_keys = [("ho", source.id, ue.ran_id)], [("rel", ue.ran_id), ("relamf", ue.amf_id)]
    ho_box, rel_box = target.expect(*ho_keys), source.expect(*rel_keys)
    try:
        return _n2(ue, source, target, tac, register, ho_box, rel_box)
    finally:
        target.forget(*ho_keys)
        source.forget(*rel_keys)


def _n2(ue, source, target, tac, register, ho_box, rel_box):
    tmo = _timeout(ue)
    target.select_tac(tac)
    source_amf_id, source_ran_id = ue.amf_id, ue.ran_id
    target_ran_id = target.alloc_ran_id()       # the target gNB chooses it

    container = transfers.source_to_target_container(source.plmn, source.cell_id, target.cell_id,
                                                      transfers.ho_tag(source.id, source_ran_id))
    items = [{"pDUSessionID": ue.psi, "handoverRequiredTransfer": transfers.handover_required_transfer()}]
    source.send(messages.handover_required(
        source_amf_id, source_ran_id, (target.plmn, target.id, target.bits),
        (target.plmn, target.active_tac), items, container), "HandoverRequired")
    log.info("gNB%d: Handover Required sent (target gNB%d TAC=%s)", source.id, target.id,
             target.active_tac.hex())

    # the AMF asks the target gNB (no UE is bound there yet, so it arrives in this handover's mailbox);
    # if the target refuses, only the UE on the source hears about it
    src, req = _poll([(ho_box, {PROC["HandoverResourceAllocation"]}),
                      (ue, {PROC["HandoverPreparation"]})], tmo)
    if src is ue:
        raise RuntimeError("Handover Preparation Failure gNB%d -> gNB%d: %s" % (source.id, target.id, _cause(req)))
    target_amf_id = req.ies.get(IE["AMF-UE-NGAP-ID"])
    sessions = req.ies.get(IE["PDUSessionResourceSetupListHOReq"]) or [{"pDUSessionID": ue.psi}]
    log.info("gNB%d: Handover Request received (AMF-UE-NGAP-ID %s)", target.id, target_amf_id)
    admitted = target.handover_admitted_items(sessions, ue.scen.get("n3_ip"))
    target.send(messages.handover_request_acknowledge(
        target_amf_id, target_ran_id, admitted, transfers.target_to_source_container()),
        "HandoverRequestAcknowledge")

    cmd = ue.wait({PROC["HandoverPreparation"]}, tmo)
    if cmd.kind != "successfulOutcome":
        raise RuntimeError("Handover Preparation Failure gNB%d -> gNB%d: %s" % (source.id, target.id, _cause(cmd)))
    log.info("gNB%d: Handover Command received", source.id)

    # the UE is now on the target
    ue.attach(target, target_ran_id)
    ue.amf_id = target_amf_id
    target.send(messages.handover_notify(target_amf_id, target_ran_id, target.uli()), "HandoverNotify")
    log.info("gNB%d: Handover Notify sent", target.id)

    # register first: the source AMF may take several seconds to release the source gNB
    registered = _wants_registration(source, target, register)
    if registered:
        _registration_update(ue)

    try:
        # the UE has left the source gNB, so its release command arrives in this handover's source mailbox
        rel = rel_box.wait({PROC["UEContextRelease"]}, tmo)
    except TimeoutError:
        log.warning("gNB%d: no UE Context Release Command from the AMF after handover", source.id)
        return registered
    source.send(messages.ue_context_release_complete(_released_amf_id(rel, source_amf_id), source_ran_id),
                "UEContextReleaseComplete")
    log.info("gNB%d: source UE context released", source.id)
    return registered