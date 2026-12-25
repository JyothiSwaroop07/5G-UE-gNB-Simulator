"""Daemon commands: precondition checks plus the UE procedure to call."""


def _ue(state, args):
    return state.get_ue(args.get("ue") or 1)


def status(state, args):
    ue = _ue(state, args)
    return {
        "started": state.started,
        "ues_created": len(state.ues),
        "gnbs": [{"gnb_id": gid, "amf": g.amf_addr, "connected": bool(g.sock),
                  "tacs": [t.hex() for t in g.tacs],
                  "active_tac": g.active_tac.hex()} for gid, g in state.gnbs.items()],
        "ue": {"number": ue.number,
               "imsi": ue.imsi,
               "registered": ue.registered,
               "context_active": ue.context_active,
               "serving_gnb": ue.gnb.id,
               "s_tmsi_available": ue.s_tmsi is not None,
               "pdu_ip": ue.pdu_ip,
               "pdu_sessions": ue.pdu_sessions,
               "next_psi": ue.next_psi}
    }


def start(state, args):
    return state.start()


def register(state, args):
    ue = _ue(state, args)
    if ue.registered:
        raise RuntimeError("UE is already registered")
    ue.register()
    return "Initial registration completed on gNB%d." % ue.gnb.id


def pdu(state, args):
    ue = _ue(state, args)
    if not ue.registered:
        raise RuntimeError("Register the UE first")
    if not ue.context_active:
        raise RuntimeError("UE is CM-IDLE; perform Service Request or mobility procedure first")

    apn = args.get("apn") or args.get("dnn")        # "dnn" is what load scenarios send
    psi = int(args["psi"]) if args.get("psi") else None
    ue.pdu_session(psid=psi, apn=apn)
    psi = ue.accepted_psi
    ip = ue.pdu_sessions.get(psi)
    return "PDU session %d procedure completed; DNN=%s UE IP=%s" % (
        psi, apn or ue.dnn, ip)


def pdu_modify(state, args):
    ue = _ue(state, args)
    if not ue.registered:
        raise RuntimeError("Register the UE first")
    if not ue.context_active:
        raise RuntimeError("UE is CM-IDLE; perform Service Request or mobility procedure first")
    if not ue.pdu_accept:
        raise RuntimeError("Establish a PDU session first")
    spec = {k: args.get(k) for k in ("qfi", "five_qi", "gbr_kbps", "remote_ip", "remote_port",
                                     "protocol", "direction")}
    spec["segregation"] = args.get("segregation", True)
    psi = int(args["psi"]) if args.get("psi") else ue.psi
    ue.pdu_modify(psi, **spec)
    return "PDU session %d modified; QoS flows now %s" % (psi, ue.qfis)

def pdu_release(state, args):
    ue = _ue(state, args)
    if not ue.registered:
        raise RuntimeError("Register the UE first")
    if not ue.context_active:
        raise RuntimeError("UE is CM-IDLE; perform Service Request or mobility procedure first")
    if not ue.pdu_psis:
        raise RuntimeError("No PDU session to release")
    psi = int(args["psi"]) if args.get("psi") else max(ue.pdu_psis)
    if psi not in ue.pdu_psis:
        raise ValueError("PDU session %d is not established (established: %s)" % (psi, sorted(ue.pdu_psis)))
    ue.pdu_release(psi)
    return "PDU session %d released; remaining: %s" % (psi, sorted(ue.pdu_psis) or "none")

def release(state, args):
    ue = _ue(state, args)
    if not ue.context_active:
        raise RuntimeError("UE has no active RAN context to release")
    ue.release()
    return "UE context released on gNB%d; UE is CM-IDLE." % ue.gnb.id


def deregister(state, args):
    ue = _ue(state, args)
    if not ue.registered:
        raise RuntimeError("Register the UE first")
    switch_off = bool(args.get("switch_off"))
    ue.deregister(switch_off)
    return "UE deregistered (%s) on gNB%d." % ("switch-off" if switch_off else "normal", ue.gnb.id)


def _require_idle_registered(ue):
    if not ue.registered or ue.s_tmsi is None:
        raise RuntimeError("Register the UE first")
    if ue.context_active:
        raise RuntimeError("Release UE context first; this starts from CM-IDLE")


def periodic(state, args):
    ue = _ue(state, args)
    _require_idle_registered(ue)
    ue.periodic_update(args.get("tac"))
    return "Periodic Registration Update accepted on gNB%d; UE context is active." % ue.gnb.id


def reregister(state, args):
    ue = _ue(state, args)
    _require_idle_registered(ue)
    ue.reregister(args.get("tac"))
    return "Registration with 5G-GUTI accepted on gNB%d; UE context is active." % ue.gnb.id


def mobility(state, args):
    ue = _ue(state, args)
    if ue.context_active:
        raise RuntimeError("Release UE context first; mobility test starts from CM-IDLE")
    target = int(args["gnb"])
    if target not in state.gnbs:
        raise ValueError("Unknown gNB ID %s" % target)
    if target == ue.gnb.id:
        raise ValueError("Target gNB is already the serving gNB")
    ue.mobility_update(state.gnbs[target], args.get("tac"))
    return "Mobility Registration Update accepted via gNB%d; UE context is active." % target


def _handover_target(state, ue, args):
    if not ue.registered or not ue.context_active:
        raise RuntimeError("UE must be registered and CM-CONNECTED for handover")
    target = int(args["gnb"])
    if target not in state.gnbs:
        raise ValueError("Unknown gNB ID %s" % target)
    if target == ue.gnb.id:
        raise ValueError("Target gNB is already the serving gNB")
    return state.gnbs[target]


def xn_handover(state, args):
    ue = _ue(state, args)
    target = _handover_target(state, ue, args)
    source = ue.gnb.id
    registered = ue.xn_handover(target, args.get("tac"), args.get("register"))
    return "Xn handover gNB%d -> gNB%d done (Path Switch acknowledged)%s." % (
        source, target.id, "; Mobility Registration Update accepted" if registered else "")


def n2_handover(state, args):
    ue = _ue(state, args)
    target = _handover_target(state, ue, args)
    source = ue.gnb.id
    registered = ue.n2_handover(target, args.get("tac"), args.get("register"))
    return "N2 handover gNB%d -> gNB%d done%s." % (
        source, target.id, "; Mobility Registration Update accepted" if registered else "")


def paging(state, args):
    ue = _ue(state, args)
    if ue.context_active:
        raise RuntimeError("Release UE context first; paging test requires UE CM-IDLE")
    ue.wait_paging_then_service_request()
    return "Paging response completed; Service Accept received."


# ---- load generation (see uesim/load) ----------------------------------------------------------
def _scenario(state, args):
    from ..load import Scenario, ScenarioError
    try:
        return Scenario(args["scenario"], state.default_gnb)
    except ScenarioError as e:
        raise ValueError("Scenario: %s" % e)


def load_check(state, args):
    """What a scenario would do, without starting it: the flows and how many UEs follow each."""
    return _scenario(state, args).describe()


def load_start(state, args):
    from ..load import Run
    if state.load is not None and state.load.active:
        raise RuntimeError("A load run is in progress; stop it first (testctl.py load stop)")
    scn = _scenario(state, args)
    state.load = Run(state, scn)
    state.load.start()
    return "Load %r started: UEs %d..%d at %s cps. Follow it with: testctl.py load status" % (
        scn.name, scn.first, scn.first + scn.count - 1, scn.rate or "max")


def load_status(state, args):
    if state.load is None:
        raise RuntimeError("No load run has been started")
    return state.load.status()


def load_stop(state, args):
    if state.load is None or not state.load.active:
        raise RuntimeError("No load run is in progress")
    state.load.stop()
    return "Stopping: UEs in the middle of a step finish it, the rest are dropped."


def close(state, args):
    if state.load is not None and state.load.active:
        state.load.stop()
    state.close()
    return "All SCTP associations closed."


COMMANDS = {
    "status": status, "start": start, "register": register, "pdu": pdu,
    "release": release, "idle": release, "periodic": periodic, "reregister": reregister, "mobility": mobility,
    "paging": paging, "close": close, "deregister": deregister,
    "xn_handover": xn_handover, "n2_handover": n2_handover,
    "pdu_modify": pdu_modify,
    "pdu_release": pdu_release,
    "load_check": load_check, "load_start": load_start, "load_status": load_status, "load_stop": load_stop,
}
ALLOWED_BEFORE_START = {"status", "start", "load_check"}
NO_LOCK = {"load_check", "load_status", "load_stop"}    # must answer while a long command holds the lock


def execute(state, name, args):
    if name in NO_LOCK:
        if name not in COMMANDS:
            raise ValueError("Unknown command: " + name)
        return COMMANDS[name](state, args)
    with state.lock:
        if name not in ALLOWED_BEFORE_START and not state.started:
            raise RuntimeError("gNB infrastructure is not started")
        if name not in COMMANDS:
            raise ValueError("Unknown command: " + name)
        return COMMANDS[name](state, args)