"""UE state and its public procedures. Logic lives in the handlers and procedures/."""
from ..nas.security import SecurityContext
from ..ngap import messages
from ..utils import plmn_bytes
from .nas_handler import NasHandler
from .ngap_handler import NgapHandler
from .procedures import (deregistration, handover, mobility, pdu_modification, pdu_session, registration,
                         release, reregistration, service_request)


class Ue:
    def __init__(self, cfg, gnb, scen):
        self.cfg, self.gnb, self.scen = cfg, gnb, scen
        u = cfg["ue"]
        self.imsi = u["imsi"]
        self.k = bytes.fromhex(u["k"])
        self.opc = bytes.fromhex(u["opc"])
        self.dnn = u.get("apn", "internet")
        self.pdu_sessions = {}
        self.accepted_psi = None
        self.next_psi = scen.get("pdu_session_id", 1)
        self.qfis = [1]   # QoS flows of the PDU session reported during handover

        self.pti = 1      # last procedure transaction identity used (establishment uses 1)
        self.pdu_mod_done = False

        #Serving network (gNBs, serving network name, GUTI)
        self.mcc, self.mnc = cfg["plmn"]["mcc"], cfg["plmn"]["mnc"]

        # home network of the UE comes from the IMSI and may differ from the serving PLMN.
        # MNC length: ue.mnc_len, else the serving MNC length if the MCC matches, else 2.
        mnc_len = int(u.get("mnc_len") or (len(self.mnc) if self.imsi.startswith(self.mcc) else 2))
        self.home_mcc = self.imsi[:3]
        self.home_mnc = self.imsi[3:3 + mnc_len]
        self.msin = self.imsi[3 + mnc_len:]

        self.snn = ("5G:mnc%03d.mcc%s.3gppnetwork.org" % (int(self.mnc), self.mcc)).encode()
        self.imei = u.get("imei", "").strip()
        self.svn = u.get("svn", "").strip()
        configured_imeisv = u.get("imeisv", "").strip()
        if configured_imeisv:
            self.imeisv = configured_imeisv
        elif self.imei and self.svn:
            self.imeisv = self.imei + self.svn
        else:
            self.imeisv = None

        # RAN / core identifiers
        self.ran_id = 0
        self.amf_id = None
        self.s_tmsi = None   # (set_id, pointer, tmsi bytes)
        self.guti_plmn = plmn_bytes(self.mcc, self.mnc)
        self.amf_region_id = None

        # procedure state
        self.registered = False
        self.context_active = False
        self.service_accepted = False
        self.configuration_update_received = False
        self.configuration_update_complete = False
        self.dereg_accepted = False
        self.pdu_accept = False
        self.pdu_ip = None
        self.reg_req = b""
        self.psi = scen.get("pdu_session_id", 1)

        self.security = SecurityContext()
        self.nas = NasHandler(self)
        self.ngap = NgapHandler(self)

    # ---- uplink ----------------------------------------------------------
    def initial_ue(self, nas, cause, s_tmsi=None):
        """First message of a new RRC connection (allocates a new RAN-UE-NGAP-ID)."""
        self.ran_id += 1
        self.amf_id = None
        self.gnb.send(messages.initial_ue_message(self.ran_id, nas, self.gnb.uli(), cause, s_tmsi),
                      "InitialUEMessage")

    def ul_nas(self, nas):
        self.gnb.send(messages.uplink_nas_transport(self.amf_id, self.ran_id, nas, self.gnb.uli()),
                      "UplinkNASTransport")

    def ul_protected(self, plain, sht):
        self.ul_nas(self.security.protect(plain, sht))

    # ---- procedures ------------------------------------------------------
    def register(self):
        registration.run(self)

    # pdu session establishment with given DNN and optional PSID (otherwise the next available PSID is used)
    def pdu_session(self, psid=None, apn=None):
        pdu_session.run(self, psid, apn)

    def pdu_modify(self, psi=None, **spec):
        pdu_modification.run(self, psi or self.psi, spec)

    def release(self):
        release.run(self)

    def deregister(self, switch_off=False):
        deregistration.run(self, switch_off)

    def periodic_update(self, tac=None):
        reregistration.periodic(self, tac)

    def reregister(self, tac=None):
        reregistration.with_guti(self, tac)

    def mobility_update(self, target_gnb, tac=None):
        mobility.run(self, target_gnb, tac)

    def xn_handover(self, target_gnb, tac=None, register=None):
        return handover.xn(self, target_gnb, tac, register)

    def n2_handover(self, target_gnb, tac=None, register=None):
        return handover.n2(self, target_gnb, tac, register)

    def wait_paging_then_service_request(self):
        service_request.wait_paging(self)
        service_request.run(self)
