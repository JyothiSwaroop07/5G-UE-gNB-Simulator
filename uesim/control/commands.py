"""Daemon commands: precondition checks plus the UE procedure to call."""


def status(state, args):
    ue = state.ue
    return {
        "started": state.started,
        "gnbs": [{"gnb_id": gid, "amf": g.amf_addr, "connected": bool(g.sock),
                  "tacs": [t.hex() for t in g.tacs],
                  "active_tac": g.active_tac.hex()} for gid, g in state.gnbs.items()],
        "ue": {"registered": ue.registered,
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
    if state.ue.registered:
        raise RuntimeError("UE is already registered")
    state.ue.register()
    return "Initial registration completed on gNB%d." % state.ue.gnb.id

def pdu(state, args):
    if not state.ue.registered:
        raise RuntimeError("Register the UE first")
    if not state.ue.context_active:
        raise RuntimeError("UE is CM-IDLE; perform Service Request or mobility procedure first")

    # establish a PDU session with the given DNN (or APN) and optional PSID
    apn = args.get("apn") or args.get("dnn")        # "dnn" is what load scenarios send
    psi = int(args["psi"]) if args.get("psi") else None
    state.ue.pdu_session(psid=psi, apn=apn)
    psi = state.ue.accepted_psi
    ip = state.ue.pdu_sessions.get(psi)
    return "PDU session %d procedure completed; DNN=%s UE IP=%s" % (
        psi, apn or state.ue.dnn, ip)

def pdu_modify(state, args):
    ue = state.ue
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

def release(state, args):
    if not state.ue.context_active:
        raise RuntimeError("UE has no active RAN context to release")
    state.ue.release()
    return "UE context released on gNB%d; UE is CM-IDLE." % state.ue.gnb.id

def deregister(state, args):
    if not state.ue.registered:
        raise RuntimeError("Register the UE first")
    switch_off = bool(args.get("switch_off"))
    state.ue.deregister(switch_off)
    return "UE deregistered (%s) on gNB%d." % ("switch-off" if switch_off else "normal", state.ue.gnb.id)

def _require_idle_registered(state):
    if not state.ue.registered or state.ue.s_tmsi is None:
        raise RuntimeError("Register the UE first")
    if state.ue.context_active:
        raise RuntimeError("Release UE context first; this starts from CM-IDLE")

def periodic(state, args):
    _require_idle_registered(state)
    state.ue.periodic_update(args.get("tac"))
    return "Periodic Registration Update accepted on gNB%d; UE context is active." % state.ue.gnb.id

def reregister(state, args):
    _require_idle_registered(state)
    state.ue.reregister(args.get("tac"))
    return "Registration with 5G-GUTI accepted on gNB%d; UE context is active." % state.ue.gnb.id

def mobility(state, args):
    if state.ue.context_active:
        raise RuntimeError("Release UE context first; mobility test starts from CM-IDLE")
    target = int(args["gnb"])
    if target not in state.gnbs:
        raise ValueError("Unknown gNB ID %s" % target)
    if target == state.ue.gnb.id:
        raise ValueError("Target gNB is already the serving gNB")
    state.ue.mobility_update(state.gnbs[target], args.get("tac"))
    return "Mobility Registration Update accepted via gNB%d; UE context is active." % target

def _handover_target(state, args):
    ue = state.ue
    if not ue.registered or not ue.context_active:
        raise RuntimeError("UE must be registered and CM-CONNECTED for handover")
    target = int(args["gnb"])
    if target not in state.gnbs:
        raise ValueError("Unknown gNB ID %s" % target)
    if target == ue.gnb.id:
        raise ValueError("Target gNB is already the serving gNB")
    return state.gnbs[target]


def xn_handover(state, args):
    target = _handover_target(state, args)
    source = state.ue.gnb.id
    registered = state.ue.xn_handover(target, args.get("tac"), args.get("register"))
    return "Xn handover gNB%d -> gNB%d done (Path Switch acknowledged)%s." % (
        source, target.id, "; Mobility Registration Update accepted" if registered else "")


def n2_handover(state, args):
    target = _handover_target(state, args)
    source = state.ue.gnb.id
    registered = state.ue.n2_handover(target, args.get("tac"), args.get("register"))
    return "N2 handover gNB%d -> gNB%d done%s." % (
        source, target.id, "; Mobility Registration Update accepted" if registered else "")

def paging(state, args):
    if state.ue.context_active:
        raise RuntimeError("Release UE context first; paging test requires UE CM-IDLE")
    state.ue.wait_paging_then_service_request()
    return "Paging response completed; Service Accept received."


def close(state, args):
    state.close()
    return "All SCTP associations closed."


COMMANDS = {
    "status": status, "start": start, "register": register, "pdu": pdu,
    "release": release, "idle": release, "periodic": periodic, "reregister": reregister, "mobility": mobility,
    "paging": paging, "close": close, "deregister": deregister,
    "xn_handover": xn_handover, "n2_handover": n2_handover,
    "pdu_modify": pdu_modify
}
ALLOWED_BEFORE_START = {"status", "start"}


def execute(state, name, args):
    with state.lock:
        if name not in ALLOWED_BEFORE_START and not state.started:
            raise RuntimeError("gNB infrastructure is not started")
        if name not in COMMANDS:
            raise ValueError("Unknown command: " + name)
        return COMMANDS[name](state, args)
