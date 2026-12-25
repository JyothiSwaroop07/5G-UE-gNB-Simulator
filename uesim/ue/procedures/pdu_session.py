"""PDU session establishment."""
import logging

from ...nas import constants as c
from ...nas import encoder
from ...ngap import PROC

log = logging.getLogger("sim")


def run(ue, psi=None, dnn=None):
    """Establish a PDU session for the UE.

    The optional PSI and DNN default to the UE's next available session ID and
    configured DNN.  The function sends the establishment request, processes
    related NGAP messages, and waits for the NAS PDU Session Accept response.

    Args:
        ue: UE state object providing configuration, cryptographic helpers,
            NGAP handlers, and PDU-session state.
        psi: PDU Session Identity to use. If omitted, the UE's next available
            PSI is selected.
        dnn: Data Network Name to request. If omitted, the UE's configured DNN
            is used.

    Raises:
        RuntimeError: If the selected PSI exceeds the NAS-supported maximum of
            15.
    """
    # Use the first configured S-NSSAI slice for the PDU session request.
    s0 = ue.gnb.cfg["snssais"][0]

    # Resolve optional arguments to the UE defaults before encoding the request.
    dnn = dnn or ue.dnn
    psi = psi or ue.next_psi

    # PSI is an integer identifier limited to values 0 through 15.
    if psi > 15:
        raise RuntimeError("Maximum PDU Session Identity reached (15)")

    # Encode the NAS PDU Session Establishment Request with the requested PSI,
    # DNN, and slice parameters (SST and optional SD).
    plain = encoder.pdu_session_establishment_request(psi, dnn, s0["sst"], s0.get("sd"))

    # Reset the acceptance flag so this invocation does not reuse stale state.
    ue.pdu_accept = False

    # Protect the NAS payload with integrity and ciphering, then transmit it
    # toward the AMF through the UE's associated gNB.
    ue.ul_protected(plain, c.SHT_INTEGRITY_CIPHERED)
    log.info("UE: PDU Session %d Establishment Request sent (DNN %s)", psi, dnn)

    # Wait on this UE's inbox for the network procedures associated with the
    # establishment.  PDU Session Resource Setup is routed to ue.inbox, not
    # the gNB-wide inbox, so ue.wait() is the correct wait operation here.
    while not ue.pdu_accept:
        m = ue.wait({PROC["PDUSessionResourceSetup"], PROC["DownlinkNASTransport"],
                     PROC["InitialContextSetup"]})

        # Initial Context Setup may provide security or UE context parameters
        # required before the NAS and PDU-session messages can be handled.
        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)

        # PDU Session Resource Setup contains the network-side resources for
        # the requested PDU session.  Process it by sending the NGAP success
        # response and handling any embedded PDU-session NAS PDU.
        if m.code == PROC["PDUSessionResourceSetup"]:
            ue.ngap.pdu_session_resource_setup(m)

        # Deliver any top-level NAS-PDU in the received NGAP message.  This is
        # how the UE observes PDU Session Accept and sets ue.pdu_accept.
        ue.ngap.deliver_nas(m)

    # Record the successfully established PSI in the UE state.
    ue.psi = psi
    ue.pdu_psis.add(psi)
