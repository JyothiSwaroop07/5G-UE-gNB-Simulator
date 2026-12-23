"""Send one UE/gNB operation to the persistent simulator daemon."""
import argparse
import json
import socket
import sys

from . import SOCKET_PATH

SIMPLE_COMMANDS = [
    ("status", "Show gNB and UE state"), ("register", "Initial UE registration"),
    ("release", "Release UE context / enter CM-IDLE"),
    ("idle", "Alias for release"), ("paging", "Wait for paging and answer at configured retry"),
    ("close", "Close all SCTP associations and stop daemon"),
]


def parse_args():
    ap = argparse.ArgumentParser(description="5G UE test control")
    ap.add_argument("--socket", default=SOCKET_PATH)
    sub = ap.add_subparsers(dest="command", required=True)
    for name, helptext in SIMPLE_COMMANDS:
        sub.add_parser(name, help=helptext)

    pm = sub.add_parser("pdu-modify", help="UE-requested PDU session modification (request a QoS rule / flow)")
    
    #arguement for the PDU session ID, QFI, 5QI, GBR, remote IP/port, protocol, direction, and segregation
    pm.add_argument("--psi", type=int, help="PDU session ID (default: the configured one)")
    pm.add_argument("--qfi", type=int, help="QFI of the requested rule (default: the default flow, "
                                           "or the next free QFI with --5qi)")
    pm.add_argument("--5qi", dest="five_qi", type=int, help="also request a QoS flow with this 5QI")
    pm.add_argument("--gbr-kbps", type=int, help="GFBR and MFBR in kbit/s, both directions (GBR 5QIs)")
    pm.add_argument("--remote-ip", help="packet filter: remote IPv4 address, optionally /prefix")
    pm.add_argument("--remote-port", type=int, help="packet filter: remote port")
    pm.add_argument("--protocol", help="packet filter: tcp, udp, icmp or a protocol number")
    pm.add_argument("--direction", choices=["ul", "dl", "both"], default="both", help="packet filter direction")
    pm.add_argument("--no-segregation", dest="segregation", action="store_false",
                    help="do not set the segregation bit on the requested rule")

    d = sub.add_parser("deregister", help="UE-initiated deregistration")
    d.add_argument("--switch-off", action="store_true", help="switch-off type (no Accept expected)")
    for name, helptext in [("periodic", "Periodic registration update on the serving gNB (UE must be idle)"),
                           ("reregister", "Registration with the stored 5G-GUTI on the serving gNB (UE must be idle)")]:
        r = sub.add_parser(name, help=helptext)
        r.add_argument("--tac", help="report this TAC instead of the current one (6 hex digits)")
    m = sub.add_parser("mobility", help="Mobility Registration Update to target gNB")
    m.add_argument("gnb", type=int, help="target gNB ID, e.g. 2 or 3")
    m.add_argument("--tac", help="optional target TAC in 6-hex-digit form")
    pdu = sub.add_parser("pdu", help="PDU session establishment")
    pdu.add_argument("apn", nargs="?", default=None, help="optional APN, uses config.json default if not specified")

    # add argument for the PDU session ID (PSI) to specify which PDU session to modify, if not specified, the next available PSID will be used
    pdu.add_argument("--psi", type=int, help="PDU session ID (default: the next free one)")
    for name, helptext in [("xn-handover", "Xn handover (Path Switch) of the connected UE to a target gNB"),
                           ("n2-handover", "N2 handover (through the AMF) of the connected UE to a target gNB")]:
        h = sub.add_parser(name, help=helptext)
        h.add_argument("gnb", type=int, help="target gNB ID")
        h.add_argument("--tac", help="target TAC in 6-hex-digit form")
        h.add_argument("--register", dest="register", action="store_true", default=None,
                       help="send a Mobility Registration Update after the handover "
                            "(default: only when the target gNB uses a different AMF)")
        h.add_argument("--no-register", dest="register", action="store_false", default=None,
                       help="never send the Mobility Registration Update")
    a = ap.parse_args()
    a.command = a.command.replace("-", "_")
    return a


def request(path, req):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(path)
        s.sendall((json.dumps(req) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            part = s.recv(65536)
            if not part:
                break
            data += part
    if not data:
        raise RuntimeError("No response from simulator daemon")
    return json.loads(data.decode())


def main():
    a = parse_args()
    args = {}
    if a.command == "mobility":
        args = {"gnb": a.gnb, "tac": a.tac}
    elif a.command in ("xn_handover", "n2_handover"):
        args = {"gnb": a.gnb, "tac": a.tac, "register": a.register}
    elif a.command == "pdu_modify":
        proto = a.protocol
        if proto is not None:
            proto = int(proto) if proto.isdigit() else {"icmp": 1, "tcp": 6, "udp": 17}[proto.lower()]
        args = {"psi": a.psi, "qfi": a.qfi, "five_qi": a.five_qi, "gbr_kbps": a.gbr_kbps,
                "remote_ip": a.remote_ip, "remote_port": a.remote_port, "protocol": proto,
                "direction": a.direction, "segregation": a.segregation}
    elif a.command == "deregister":
        args = {"switch_off": a.switch_off}
    elif a.command in ("periodic", "reregister"):
        args = {"tac": a.tac}
    elif a.command == "pdu":
        args = {"apn": a.apn, "psi": a.psi}
    try:
        resp = request(a.socket, {"command": a.command, "args": args})
        if resp["ok"]:
            result = resp["result"]
            print(json.dumps(result, indent=2) if isinstance(result, (dict, list)) else result)
        else:
            print("ERROR:", resp["error"], file=sys.stderr)
            sys.exit(1)
    except FileNotFoundError:
        print("Simulator is not running. Start it with: python3 start_gnbs.py", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
