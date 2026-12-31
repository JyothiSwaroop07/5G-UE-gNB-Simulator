"""One gNB: its SCTP association, receive queue, NG Setup and radio-side data."""
import collections
import logging
import queue
import socket
import threading
import time

from ..ngap import IE, PROC, dec, messages, transfers
from ..utils import parse_dur, plmn_bytes
from .sctp import Sctp
from ..ngap.codec import dec_header

log = logging.getLogger("sim")


# procedures the AMF sends about one UE; if their IDs match nobody, a lone UE still gets them
UE_PROCS = {PROC[n] for n in ("DownlinkNASTransport", "InitialContextSetup", "PDUSessionResourceSetup",
                              "PDUSessionResourceModify", "PDUSessionResourceRelease", "UEContextRelease",
                              "HandoverPreparation", "PathSwitchRequest")}


def paging_key(m):
    """5G-S-TMSI (set id, pointer, tmsi) of a Paging message, or None."""
    try:
        t = m.ies[IE["UEPagingIdentity"]][1]
        return (t["aMFSetID"][0], t["aMFPointer"][0], bytes(t["fiveG-TMSI"]))
    except Exception:
        return None


def wait_on(inbox, codes, timeout, who):
    """Return the next message of `inbox` whose procedure code is in `codes`; others are dropped."""
    end = time.time() + timeout
    while True:
        rem = end - time.time()
        if rem <= 0:
            raise TimeoutError("%s: timeout waiting for procedure(s) %s" % (who, codes))
        try:
            m = inbox.get(timeout=rem)
        except queue.Empty:
            raise TimeoutError("%s: timeout waiting for procedure(s) %s" % (who, codes))
        if m is None:
            raise ConnectionError("%s: SCTP association closed" % who)
        if m.code in codes:
            return m
        log.info("%s: ignoring %s", who, m.name)

class Mailbox:
    """A one-shot inbox a procedure opens for messages that reach the gNB before the UE is bound to it
    (the Handover Request at the target gNB, the UE Context Release at the source gNB after the move)."""

    def __init__(self, who):
        self.inbox = queue.SimpleQueue()
        self.who = who

    def wait(self, codes, timeout):
        return wait_on(self.inbox, codes, timeout, self.who)

class Gnb:
    def __init__(self, cfg, plmn, amf):
        self.cfg, self.plmn_s, self.amf = cfg, plmn, amf
        self.id = cfg["gnb_id"]
        self.bits = cfg.get("gnb_id_bits", 32)
        self.tacs = [bytes.fromhex(x) for x in cfg.get("tacs", [cfg.get("tac")])]
        self.active_tac = self.tacs[0]
        self.plmn = plmn_bytes(plmn["mcc"], plmn["mnc"])
        self._reader_stop = threading.Event()
        self._reader_thread = None
        self.inbox = queue.Queue()      # messages that belong to no UE (NG Setup, Handover Request, ...)
        self.timeout = parse_dur(amf.get("timeout", "30s"))
        self.sock = None

        # many UEs share this gNB: downlink messages are routed to the owning UE's inbox
        self.by_ran = {}                # RAN-UE-NGAP-ID -> Ue
        self.by_amf = {}                # AMF-UE-NGAP-ID -> Ue (messages that carry only this one)
        self.by_tmsi = {}               # 5G-S-TMSI -> Ue (paging)

        self.expected = {}              # ("ho", AMF id) / ("rel", RAN id) / ("relamf", AMF id) -> Mailbox, during an N2 handover

        self._ran_next = 0
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self.sent = collections.Counter()   # NGAP messages sent / received, by name
        self.received = collections.Counter()
        self.dropped = 0

    @property
    def amf_addr(self):
        return "%s:%s" % (self.amf["ip"], self.amf["port"])

    @property
    def cell_id(self):
        return (self.id << 4) | 1

    # ---- transport ------------------------------------------------------
    def connect(self):
        self.sock = Sctp((self.amf["ip"], self.amf["port"]), self.amf.get("local") or None, self.timeout)
        self._reader_thread = threading.Thread(target=self._reader, daemon=True,
                                               name="gnb%d-reader" % self.id)
        self._reader_thread.start()
        log.info("gNB%d: SCTP up to AMF %s (local %s)", self.id, self.amf_addr, self.sock.local_ip())

    def _reader(self):
        while not self._reader_stop.is_set():
            try:
                data = self.sock.recv()
            except OSError as e:
                log.warning("gNB%d: SCTP receive error: %s", self.id, e)
                data = b""
            if not data:
                log.warning("gNB%d: SCTP association closed", self.id)
                self._closed()
                return
            try:
                m = dec(data)
            except Exception as e:
                log.error("gNB%d: NGAP decode failed: %s (%s)", self.id, e, data.hex())
                m = dec_header(data)
                # a Handover Command with a broken body is still a Handover Command
                if m is None or m.code != PROC["HandoverPreparation"]:
                    continue
                log.warning("gNB%d: continuing with the header of the undecodable message", self.id)
            log.debug("gNB%d <- %s", self.id, m.name)
            self.dispatch(m)

    def _closed(self):
        self.inbox.put(None)
        for ue in list(self.by_ran.values()):
            ue.inbox.put(None)

    # ---- routing of downlink messages to UEs ------------------------------
    def dispatch(self, m):
        """Hand a decoded message to the UE it belongs to, else to the gNB's own inbox."""
        self.received[m.name] += 1
        if m.code == PROC["Paging"]:
            ue = self.by_tmsi.get(paging_key(m))
            if ue is None:
                log.debug("gNB%d: Paging for a UE not served here ignored", self.id)
                return
            log.info("gNB%d: Paging received", self.id)
            if ue.on_page:          # a load run is waiting for this UE to be paged
                ue.on_page(ue, m)
                return
        else:
            ue = self._owner(m)
            if ue is None:
                if self.inbox.qsize() > 5000:      # nobody drains it: keep it bounded
                    self.dropped += 1
                    return
                self.inbox.put(m)
                return
        ue.inbox.put(m)

    def _owner(self, m):
        ran = m.ies.get(IE["RAN-UE-NGAP-ID"])
        amf = m.ies.get(IE["AMF-UE-NGAP-ID"])
        ids = m.ies.get(IE["UE-NGAP-IDs"])      # UE Context Release Command
        if ids:
            if ids[0] == "uE-NGAP-ID-pair":
                ran, amf = ids[1]["rAN-UE-NGAP-ID"], ids[1]["aMF-UE-NGAP-ID"]
            else:
                amf = ids[1]
        ue = self.by_ran.get(ran) if ran is not None else None
        if ue is None and self.expected:        # before by_amf: AMF-UE-NGAP-IDs of two AMFs can be the same number
            ue = self._expected(m, ran, amf)
        if ue is None and amf is not None:
            ue = self.by_amf.get(amf)
        if ue is None and m.code in UE_PROCS and len(self.by_ran) == 1:
            ue = next(iter(self.by_ran.values()))
        return ue
        return ue

    def _expected(self, m, ran, amf):
        """The Mailbox of an N2 handover that waits for this message, or None."""
        if m.code == PROC["HandoverResourceAllocation"]:
            # Not the AMF-UE-NGAP-ID: a target AMF picks its own, and two AMFs can hand out the same number.
            tag = transfers.read_ho_tag(m.ies.get(IE["SourceToTarget-TransparentContainer"]))
            box = self.expected.get(("ho",) + tag) if tag else None
            if box is None:        # no tag (another gNB, or an AMF that rewrote it): fine if only one handover is open
                open_ = [b for k, b in list(self.expected.items()) if k[0] == "ho"]
                box = open_[0] if len(open_) == 1 else None
            return box
        if m.code == PROC["UEContextRelease"]:
            return self.expected.get(("rel", ran)) or self.expected.get(("relamf", amf))
        return None

    def expect(self, *keys):
        """Open a Mailbox that gets the messages matching `keys` (see `expected`)."""
        box = Mailbox("gNB%d" % self.id)
        with self._lock:
            for k in keys:
                self.expected[k] = box
        return box

    def forget(self, *keys):
        with self._lock:
            for k in keys:
                self.expected.pop(k, None)

    def alloc_ran_id(self):
        with self._lock:
            self._ran_next += 1
            return self._ran_next

    def bind(self, ue):
        """Route messages for the UE's current RAN-UE-NGAP-ID (and its AMF ID / 5G-S-TMSI) to it."""
        with self._lock:
            self.by_ran[ue.ran_id] = ue
            if ue.amf_id is not None:
                self.by_amf[ue.amf_id] = ue
            if ue.s_tmsi is not None:
                self.by_tmsi[ue.s_tmsi] = ue

    def unbind(self, ue):
        with self._lock:
            for table, key in ((self.by_ran, ue.ran_id), (self.by_amf, ue.amf_id), (self.by_tmsi, ue.s_tmsi)):
                if key is not None and table.get(key) is ue:
                    del table[key]

    def reindex(self, table, ue, old, new):
        with self._lock:
            if old is not None and table.get(old) is ue:
                del table[old]
            if new is not None:
                table[new] = ue

    def send(self, data, what=""):
        log.debug("gNB%d -> %s", self.id, what)
        with self._send_lock:
            self.sent[what] += 1
            self.sock.send(data)

    def wait(self, codes, timeout=None):
        """Next message of the gNB's own inbox (not tied to a UE) with a procedure code in `codes`."""
        return wait_on(self.inbox, codes, timeout or self.timeout, "gNB%d" % self.id)

    def close(self):
        self._reader_stop.set()
        self._closed()
        if self.sock:
            self.sock.close()
            self.sock = None
        log.info("gNB%d: SCTP association closed", self.id)

    # ---- NG Setup -------------------------------------------------------
    def ng_setup(self):
        self.send(messages.ng_setup_request(self.plmn, self.id, self.bits, self.tacs, self.cfg["snssais"]),
                  "NGSetupRequest")
        m = self.wait({PROC["NGSetup"]})
        if m.kind != "successfulOutcome":
            raise RuntimeError("gNB%d: NG Setup rejected: %s" % (self.id, m.ies.get(IE["Cause"])))
        log.info("gNB%d: NG Setup OK with AMF %s (TACs %s)", self.id, self.amf_addr,
                 ",".join(t.hex() for t in self.tacs))

    # ---- helpers used by UE ---------------------------------------------
    def select_tac(self, tac=None):
        """Validate a TAC (None = the first one), make it the gNB's active TAC and return it."""
        if tac is None:
            raw = self.tacs[0]
        else:
            raw = bytes.fromhex(tac) if isinstance(tac, str) else tac
            if raw not in self.tacs:
                raise ValueError("TAC %s is not configured on gNB%d" % (raw.hex(), self.id))
        self.active_tac = raw
        return raw

    def uli(self, tac=None):
        """User location: the given TAC (a UE's own), else the gNB's active one."""
        return ("userLocationInformationNR", {
            "nR-CGI": {"pLMNIdentity": self.plmn, "nRCellIdentity": (self.cell_id, 36)},
            "tAI": {"pLMNIdentity": self.plmn, "tAC": tac or self.active_tac}})

    def n3_ip(self, override):
        return socket.inet_aton(override or self.sock.local_ip())

    def setup_items_response(self, items, n3_override):
        out = []
        for it in items or []:
            tr = it.get("pDUSessionResourceSetupRequestTransfer")
            qfis = transfers.decode_qfis(tr) if isinstance(tr, (bytes, bytearray)) else [1]
            out.append({"pDUSessionID": it["pDUSessionID"],
                        "pDUSessionResourceSetupResponseTransfer":
                            transfers.response_transfer(qfis, self.n3_ip(n3_override))})
        return out

    def handover_admitted_items(self, items, n3_override):
        """Answer the PDU sessions of a Handover Request with this gNB's new N3 tunnel."""
        out = []
        for it in items or []:
            tr = it.get("handoverRequestTransfer")
            qfis = transfers.decode_qfis(tr) if isinstance(tr, (bytes, bytearray)) else [1]
            out.append({"pDUSessionID": it["pDUSessionID"],
                        "handoverRequestAcknowledgeTransfer":
                            transfers.handover_ack_transfer(qfis, self.n3_ip(n3_override))})
        return out