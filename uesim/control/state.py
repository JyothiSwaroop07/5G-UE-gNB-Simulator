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

        self.default_gnb = cfg["gnbs"][0]["gnb_id"]
        self.ues = {}                       # UE number (1 = the configured IMSI) -> Ue
        self._ue_lock = threading.Lock()
        self.get_ue(1)
        self.load = None                    # the current or last load run (uesim.load.Run)
        self.started = False
        self.lock = threading.RLock()

    @property
    def ue(self):
        return self.ues[1]

    def get_ue(self, number=1, gnb_id=None):
        """UE `number` (created on first use, on `gnb_id` or the first gNB). UE 1 has the configured IMSI,
        UE n has that IMSI plus n-1."""
        number = int(number)
        ue = self.ues.get(number)
        if ue is None:
            if number < 1:
                raise ValueError("UE numbers start at 1")
            with self._ue_lock:
                ue = self.ues.get(number)
                if ue is None:
                    gnb = self.gnbs[self.default_gnb if gnb_id is None else gnb_id]
                    ue = self.ues[number] = Ue(self.cfg, gnb, self.scenario, number - 1)
        return ue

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
