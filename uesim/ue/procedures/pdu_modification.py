"""UE-requested PDU session modification."""
import logging

from ...nas import constants as c
from ...nas import encoder
from ...ngap import PROC

log = logging.getLogger("sim")


def run(ue, psi, spec):
    """spec: qfi, five_qi, gbr_kbps, remote_ip, remote_port, protocol, direction, segregation."""
    ue.pti = ue.pti % 254 + 1
    if spec.get("qfi") is not None:
        qfi = spec["qfi"]
    elif spec.get("five_qi") is not None:
        qfi = max(ue.qfis) + 1            # a new flow: next free QFI
    else:
        qfi = ue.qfis[0]                  # bind the service data flows to a new flow of the default QFI
    components = encoder.packet_filter_components(spec.get("remote_ip"), spec.get("remote_port"),
                                                  spec.get("protocol"))
    plain = encoder.pdu_session_modification_request(
        psi, ue.pti, qfi, components, spec.get("direction") or "both",
        spec.get("segregation", True), spec.get("five_qi"), spec.get("gbr_kbps"))
    ue.pdu_mod_done = False
    ue.ul_protected(plain, c.SHT_INTEGRITY_CIPHERED)
    log.info("UE: PDU Session %d Modification Request sent (PTI %d, QFI %d%s)", psi, ue.pti, qfi,
             ", 5QI %d" % spec["five_qi"] if spec.get("five_qi") is not None else "")
    while not ue.pdu_mod_done:
        # the Command arrives in a PDU Session Resource Modify Request, or in a plain DL NAS Transport
        m = ue.gnb.wait({PROC["PDUSessionResourceModify"], PROC["DownlinkNASTransport"]})
        if m.code == PROC["PDUSessionResourceModify"]:
            ue.ngap.pdu_session_resource_modify(m)
        ue.ngap.deliver_nas(m)