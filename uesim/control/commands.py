"""Daemon commands: precondition checks plus the UE procedure to call."""


def status(state, args):
    ue = state.ue
    return {
        "started": state.started,
        "gnbs": [{"gnb_id": gid, "connected": bool(g.sock),
                  "tacs": [t.hex() for t in g.tacs],
                  "active_tac": g.active_tac.hex()} for gid, g in state.gnbs.items()],
        "ue": {"registered": ue.registered,
               "context_active": ue.context_active,
               "serving_gnb": ue.gnb.id,
               "s_tmsi_available": ue.s_tmsi is not None,
               "pdu_ip": ue.pdu_ip}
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
    state.ue.pdu_session()
    return "PDU session procedure completed; UE IP=%s" % state.ue.pdu_ip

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
    "release": release, "idle": release, "mobility": mobility,
    "paging": paging, "close": close, "deregister": deregister,
}
ALLOWED_BEFORE_START = {"status", "start"}


def execute(state, name, args):
    with state.lock:
        if name not in ALLOWED_BEFORE_START and not state.started:
            raise RuntimeError("gNB infrastructure is not started")
        if name not in COMMANDS:
            raise ValueError("Unknown command: " + name)
        return COMMANDS[name](state, args)
