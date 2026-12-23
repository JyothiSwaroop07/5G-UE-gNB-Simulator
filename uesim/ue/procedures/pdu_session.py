"""PDU session establishment."""
import logging

from ...nas import constants as c
from ...nas import encoder
from ...ngap import PROC

log = logging.getLogger("sim")


def run(ue, psi=None, dnn=None):
    """Establish a PDU session. `psi` and `dnn` default to the configured ones."""
    psi, dnn = psi or ue.next_psi, dnn or ue.dnn
    s0 = ue.gnb.cfg["snssais"][0]
    """
    Establish a PDU session for the UE.

    Builds and sends a PDU Session Establishment Request, then waits for the
    network procedure responses that carry the remaining NAS and NGAP setup.

    Args:
        ue: UE state object providing configuration, cryptographic helpers,
            NGAP handlers, and PDU-session state.
        psi: PDU Session Identity to use. If omitted, the next available PSI
            tracked by the UE is selected.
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

    # Wait until the network's NAS response confirms PDU session acceptance.
    # The loop may receive and process several related NGAP procedures first.
    while not ue.pdu_accept:
        m = ue.wait({PROC["PDUSessionResourceSetup"], PROC["DownlinkNASTransport"],
                     PROC["InitialContextSetup"]})
        m = ue.gnb.wait({PROC["PDUSessionResourceSetup"], PROC["DownlinkNASTransport"],
                         PROC["InitialContextSetup"]})

        # Initial Context Setup may provide security or UE context parameters
        # required before the NAS and PDU-session messages can be handled.
        if m.code == PROC["InitialContextSetup"]:
            ue.ngap.initial_context_setup(m)

        # PDU Session Resource Setup contains the network-side resources for
        # the requested PDU session.
        if m.code == PROC["PDUSessionResourceSetup"]:
            ue.ngap.pdu_session_resource_setup(m)

        # Finally deliver each received NGAP message to the NAS layer so that
        # it can update UE state and set ue.pdu_accept when appropriate.
        ue.ngap.deliver_nas(m)

    # Record the successfully established PSI in the UE state.
    ue.psi = psi
