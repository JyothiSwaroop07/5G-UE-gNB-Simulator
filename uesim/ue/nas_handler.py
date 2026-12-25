"""Dispatch of downlink NAS messages and the UE's reaction to each."""
import logging
import time

from .. import crypto
from ..nas import constants as c
from ..nas import encoder, identity, parser, causes
from ..utils import parse_dur

log = logging.getLogger("sim")


class NasHandler:
    def __init__(self, ue):
        self.ue = ue
        self._handlers = {
            c.REGISTRATION_ACCEPT: self.on_registration_accept,
            c.SERVICE_ACCEPT: self.on_service_accept,
            c.IDENTITY_REQUEST: self.on_identity_request,
            c.STATUS_5GMM: self.on_status,
            c.DL_NAS_TRANSPORT: self.on_dl_nas_transport,
            c.DEREGISTRATION_ACCEPT: self.on_deregistration_accept,
            c.CONFIGURATION_UPDATE_COMMAND: self.on_configuration_update_command,
        }

    def handle(self, buf):
        sht = buf[1] & 0x0F
        inner = buf if sht == c.SHT_PLAIN else buf[7:]
        mt = inner[2]
        if inner[0] == c.EPD_5GSM:
            return self.on_5gsm(inner)
        security = self.ue.security
        if mt == c.AUTHENTICATION_REQUEST:
            self.on_authentication_request(inner)
        elif mt == c.SECURITY_MODE_COMMAND:
            # keys come from the command itself, so verify afterwards
            self.on_security_mode_command(inner)
            security.verify_dl(buf)
        else:
            if sht != c.SHT_PLAIN and security.knas_int:
                security.verify_dl(buf)
            if mt in self._handlers:
                self._handlers[mt](inner)
            elif mt in c.REJECT_NAMES:
                cause = inner[3] if len(inner) > 3 else None
                raise RuntimeError("%s from AMF (cause byte %s)" % (c.REJECT_NAMES[mt], cause))
            else:
                log.info("UE: DL NAS 5GMM type 0x%02x ignored", mt)
        return mt

    # ---- security --------------------------------------------------------
    def on_authentication_request(self, m):
        ue = self.ue
        ue.security.ksi, abba, rand, autn = parser.authentication_request(m)
        res_star, kseaf = crypto.authenticate(ue.k, ue.opc, rand, autn, ue.snn)
        ue.security.kamf = crypto.derive_kamf(kseaf, ue.imsi.encode(), abba)
        log.info("UE: Authentication Request OK (MAC-A verified), sending Response")
        delay = parse_dur(ue.scen.get("authentication_response_delay", "0s"), default=0.0)
        if delay > 0:
            log.info("UE: delaying Authentication Response by %.3fs", delay)
            time.sleep(delay)
        ue.ul_nas(encoder.authentication_response(res_star))

    def on_security_mode_command(self, m):
        ea, ia = parser.selected_algorithms(m)
        if (ea, ia) != (0, 1):
            raise RuntimeError("AMF selected NEA%d/NIA%d, simulator supports only NEA0/NIA1" % (ea, ia))
        self.ue.security.activate(ia)
        # the retransmitted initial message must carry the ngKSI the AMF just allocated
        initial = bytearray(self.ue.reg_req)
        initial[3] = ((self.ue.security.ksi & 0x0F) << 4) | (initial[3] & 0x0F)
        plain = encoder.security_mode_complete(bytes(initial), parser.imeisv_requested(m))
        log.info("UE: Security Mode Command (NEA0/NIA1) -> Complete")
        delay = parse_dur(self.ue.scen.get("security_mode_complete_delay", "0s"), default=0.0)
        if delay > 0:
            log.info("UE: delaying Security Mode Complete by %.3fs", delay)
            time.sleep(delay)
        self.ue.ul_protected(plain, c.SHT_NEW_CONTEXT)

    # ---- mobility management ---------------------------------------------
    def on_identity_request(self, m):
        ue = self.ue
        if len(m) < 4:
            raise RuntimeError("Malformed Identity Request")
        identity_type = m[3] & 0x07
        log.info("UE: Identity Request received, requested identity type=%d", identity_type)

        if identity_type == 1:
            mobile_id, name = identity.suci(ue.home_mcc, ue.home_mnc, ue.msin), "SUCI"
        elif identity_type == 2:
            if ue.s_tmsi is None or ue.amf_region_id is None:
                raise RuntimeError("Cannot respond with GUTI: identity unavailable")
            mobile_id, name = identity.guti(ue.guti_plmn, ue.amf_region_id, ue.s_tmsi), "5G-GUTI"
        else:
            raise RuntimeError("Unsupported Identity Request type: %d" % identity_type)

        ue.ul_protected(encoder.identity_response(mobile_id), c.SHT_INTEGRITY)
        log.info("UE: Identity Response sent (%s)", name)

    def on_registration_accept(self, m):
        ue = self.ue
        guti = parser.registration_accept_guti(m)
        if guti:
            ue.guti_plmn, ue.amf_region_id, ue.s_tmsi = guti
            set_id, ptr, tmsi = ue.s_tmsi
            log.info("UE: Registration Accept, 5G-S-TMSI set=%d ptr=%d tmsi=%s",
                     set_id, ptr, tmsi.hex())
        elif ue.s_tmsi is None:
            raise RuntimeError("Registration Accept did not provide a 5G-GUTI")
        delay = parse_dur(ue.scen.get("registration_complete_delay", "0s"), default=0.0)
        if delay > 0:
            log.info("UE: delaying Registration Complete by %.3fs", delay)
            time.sleep(delay)
        ue.ul_protected(encoder.registration_complete(), c.SHT_INTEGRITY_CIPHERED)
        ue.registered = True
        ue.context_active = True

    def on_service_accept(self, m):
        log.info("UE: *** Service Accept received ***")
        self.ue.service_accepted = True

    def on_deregistration_accept(self, m):
        log.info("UE: *** Deregistration Accept received ***")
        self.ue.dereg_accepted = True
        self.ue.pdu_psis.clear()

    def on_status(self, m):
        cause = m[3] if len(m) > 3 else None
        log.error("UE: 5GMM Status received from AMF, cause=0x%02x",
                  cause if cause is not None else 0)

    # ---- session management ----------------------------------------------
    def on_dl_nas_transport(self, m):
        ptype, payload, psi, cause = parser.dl_nas_transport(m)
        if cause is not None:
            # the AMF did not forward our UL NAS Transport; no point waiting for a reply
            what = "UL NAS Transport" if psi is None else "UL NAS Transport (PDU session %d)" % psi
            raise RuntimeError("%s rejected by AMF: 5GMM cause %s" % (what, causes.mm(cause)))
        if ptype == 0x01:   # N1 SM information
            self.on_5gsm(payload)

    def on_5gsm(self, sm):
        mt = sm[3]
        if mt == c.PDU_SESSION_ACCEPT:
            psi = sm[1]
            ip = parser.pdu_address(sm)

            self.ue.accepted_psi = psi
            self.ue.pdu_sessions[psi] = ip
            self.ue.pdu_accept = True
            self.ue.pdu_ip = ip or self.ue.pdu_ip

            log.info("UE: PDU Session %d established, UE IP = %s", sm[1], self.ue.pdu_ip)
            self.ue.next_psi = psi + 1
        elif mt == c.PDU_SESSION_REJECT:
            raise RuntimeError("PDU Session Establishment Reject 5GSM cause %s" % causes.sm(sm[4]))
        elif mt == c.PDU_SESSION_MODIFICATION_COMMAND:
            self.on_pdu_modification_command(sm)
        elif mt == c.PDU_SESSION_MODIFICATION_REJECT:
            raise RuntimeError("PDU Session Modification Reject: 5GSM cause %s" % causes.sm(sm[4]))
        elif mt == c.PDU_SESSION_RELEASE_COMMAND:
            self.on_pdu_release_command(sm)
        elif mt == c.PDU_SESSION_RELEASE_REJECT:
            raise RuntimeError("PDU Session Release Reject: 5GSM cause %s" % causes.sm(sm[4]))
        else:
            log.info("UE: 5GSM type 0x%02x ignored", mt)

    def on_pdu_modification_command(self, sm):
        ue = self.ue
        psi, pti = sm[1], sm[2]
        flows = parser.qos_flow_descriptions(sm)
        for qfi, op, five_qi in flows:
            if op == 1 and qfi not in ue.qfis:
                ue.qfis.append(qfi)
            elif op == 2 and qfi in ue.qfis:
                ue.qfis.remove(qfi)
        log.info("UE: PDU Session %d Modification Command (PTI %d), QoS flows: %s -> Complete", psi, pti,
                 ", ".join("QFI %d %s%s" % (q, {1: "added", 2: "deleted", 3: "modified"}.get(o, "op%d" % o),
                                            " 5QI %d" % f if f is not None else "") for q, o, f in flows)
                 or "no flow descriptions")
        ue.ul_protected(encoder.pdu_session_modification_complete(psi, pti), c.SHT_INTEGRITY_CIPHERED)
        ue.pdu_mod_done = True

    def on_pdu_release_command(self, sm):
        """Network releases a PDU session (asked for by the UE or not): confirm and forget the session."""
        ue = self.ue
        psi, pti = sm[1], sm[2]
        cause = sm[4] if len(sm) > 4 else None
        log.info("UE: PDU Session %d Release Command (PTI %d, 5GSM cause %s) -> Complete", psi, pti,
                 causes.sm(cause) if cause is not None else "none")
        ue.ul_protected(encoder.pdu_session_release_complete(psi, pti), c.SHT_INTEGRITY_CIPHERED)
        ue.pdu_psis.discard(psi)
        if ue.pdu_psis:
            if ue.psi == psi:
                ue.psi = max(ue.pdu_psis)
        else:                               # the last session is gone
            ue.pdu_ip = None
            ue.pdu_accept = False
            ue.qfis = [1]
        ue.pdu_released = psi

    def on_configuration_update_command(self, m):
        log.info("UE: 5GMM Configuration Update Command received -> sending Complete")
        self.ue.configuration_update_received = True
        self.ue.ul_protected(encoder.configuration_update_complete(), c.SHT_INTEGRITY_CIPHERED)
        self.ue.configuration_update_complete = True
