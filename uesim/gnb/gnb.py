"""One gNB: its SCTP association, receive queue, NG Setup and radio-side data."""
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
        self.inbox = queue.Queue()
        self.timeout = parse_dur(amf.get("timeout", "30s"))
        self.sock = None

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
            except OSError:
                data = b""
            if not data:
                self.inbox.put(None)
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
            if m.code == PROC["Paging"]:
                log.info("gNB%d: Paging received", self.id)
            self.inbox.put(m)

    def send(self, data, what=""):
        log.debug("gNB%d -> %s", self.id, what)
        self.sock.send(data)

    def wait(self, codes, timeout=None):
        """Return the next message whose procedure code is in `codes`; others are dropped."""
        end = time.time() + (timeout or self.timeout)
        while True:
            rem = end - time.time()
            if rem <= 0:
                raise TimeoutError("gNB%d: timeout waiting for procedure(s) %s" % (self.id, codes))
            try:
                m = self.inbox.get(timeout=rem)
            except queue.Empty:
                raise TimeoutError("gNB%d: timeout waiting for procedure(s) %s" % (self.id, codes))
            if m is None:
                raise ConnectionError("gNB%d: SCTP association closed" % self.id)
            if m.code in codes:
                return m
            log.info("gNB%d: ignoring %s", self.id, m.name)

    def close(self):
        self._reader_stop.set()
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
        if tac is None:
            self.active_tac = self.tacs[0]
            return
        raw = bytes.fromhex(tac) if isinstance(tac, str) else tac
        if raw not in self.tacs:
            raise ValueError("TAC %s is not configured on gNB%d" % (raw.hex(), self.id))
        self.active_tac = raw

    def uli(self):
        return ("userLocationInformationNR", {
            "nR-CGI": {"pLMNIdentity": self.plmn, "nRCellIdentity": (self.cell_id, 36)},
            "tAI": {"pLMNIdentity": self.plmn, "tAC": self.active_tac}})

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
