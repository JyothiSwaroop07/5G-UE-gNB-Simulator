"""The daemon's long-lived simulator objects."""
import threading

from .. import Gnb, Ue


class State:
    def __init__(self, cfg):
        self.cfg = cfg
        self.scenario = cfg.get("scenario", {})

        # Initialize gNB objects from configuration, merging AMF settings with any gNB-specific overrides.
        self.gnbs = {g["gnb_id"]: Gnb(g, cfg["plmn"], {**cfg["amf"], **g.get("amf", {})})
             for g in cfg["gnbs"]}

        self.ue = Ue(cfg, self.gnbs[cfg["gnbs"][0]["gnb_id"]], self.scenario)
        self.started = False
        self.lock = threading.RLock()

    def start(self):
        with self.lock:
            if self.started:
                return "Already started; existing SCTP associations retained."
            connected = []
            try:
                for gid, g in self.gnbs.items():
                    try:
                        g.connect()
                        connected.append(g)
                        g.ng_setup()
                    except Exception as e:
                        raise type(e)("gNB%d -> AMF %s: %s" % (gid, g.amf_addr, e)) from e
                self.started = True
            except Exception:
                for g in connected:
                    g.close()
                raise
            amfs = sorted({g.amf_addr for g in self.gnbs.values()})
            return "All %d gNBs connected; NG Setup accepted by %d AMF(s) (%s); SCTP associations retained." % (
                len(self.gnbs), len(amfs), ", ".join(amfs))

    def close(self):
        with self.lock:
            for g in self.gnbs.values():
                g.close()
            self.started = False
