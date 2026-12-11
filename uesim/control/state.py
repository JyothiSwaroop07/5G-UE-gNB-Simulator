"""The daemon's long-lived simulator objects."""
import threading

from .. import Gnb, Ue


class State:
    def __init__(self, cfg):
        self.cfg = cfg
        self.scenario = cfg.get("scenario", {})
        self.gnbs = {g["gnb_id"]: Gnb(g, cfg["plmn"], cfg["amf"]) for g in cfg["gnbs"]}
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
                    g.connect()
                    connected.append(g)
                    g.ng_setup()
                self.started = True
            except Exception:
                for g in connected:
                    g.close()
                raise
            return "All %d gNBs connected; NG Setup accepted; SCTP associations retained." % len(self.gnbs)

    def close(self):
        with self.lock:
            for g in self.gnbs.values():
                g.close()
            self.started = False
