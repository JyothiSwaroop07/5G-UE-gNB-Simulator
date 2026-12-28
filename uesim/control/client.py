"""Send one UE/gNB operation to the persistent simulator daemon."""
import argparse
import json
import socket
import sys
import time

from . import SOCKET_PATH
from ..load.stats import BOUNDS_MS

SIMPLE_COMMANDS = [
    ("status", "Show gNB and UE state"), ("register", "Initial UE registration"),
    ("release", "Release UE context / enter CM-IDLE"),
    ("idle", "Alias for release"), ("paging", "Wait for paging and answer at configured retry"),
]


def parse_args():
    ap = argparse.ArgumentParser(description="5G UE test control")
    ap.add_argument("--socket", default=SOCKET_PATH)

    # every command that acts on a UE takes --ue (UE 1 has the configured IMSI, UE n has IMSI + n-1)
    ue_opt = argparse.ArgumentParser(add_help=False)
    ue_opt.add_argument("--ue", type=int, default=1, help="UE number (default 1)")
    sub = ap.add_subparsers(dest="command", required=True)
    for name, helptext in SIMPLE_COMMANDS:
        sub.add_parser(name, help=helptext, parents=[ue_opt])
    sub.add_parser("close", help="Close all SCTP associations and stop daemon")

    pdu = sub.add_parser("pdu", help="PDU session establishment", parents=[ue_opt])
    pdu.add_argument("apn", nargs="?", default=None, help="optional APN, uses config.json default if not specified")
    pdu.add_argument("--psi", type=int, help="PDU session ID (default: the next free one)")

    lo = sub.add_parser("load", help="Run many UEs through a scenario at a set rate")
    ls = lo.add_subparsers(dest="load_command", required=True)
    for name, helptext in [("check", "Show what a scenario file would do, without starting it"),
                           ("start", "Start a scenario file")]:
        x = ls.add_parser(name, help=helptext)
        x.add_argument("file", help="scenario JSON file")
    st = ls.add_parser("status", help="Progress of the load run")
    st.add_argument("--watch", type=float, metavar="SECONDS", help="repeat every SECONDS until it ends")
    st.add_argument("--json", action="store_true", help="print the raw JSON")
    ls.add_parser("stop", help="Stop the load run")

    pr = sub.add_parser("pdu-release", parents=[ue_opt], help="UE-requested PDU session release")
    pr.add_argument("--psi", type=int, help="PDU session to release (default: the highest PSI in use)")

    pm = sub.add_parser("pdu-modify", parents=[ue_opt],
                        help="UE-requested PDU session modification (request a QoS rule / flow)")
    # arguments for the PDU session ID, QFI, 5QI, GBR, remote IP/port, protocol, direction, and segregation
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

    d = sub.add_parser("deregister", help="UE-initiated deregistration", parents=[ue_opt])
    d.add_argument("--switch-off", action="store_true", help="switch-off type (no Accept expected)")
    for name, helptext in [("periodic", "Periodic registration update on the serving gNB (UE must be idle)"),
                           ("reregister", "Registration with the stored 5G-GUTI on the serving gNB (UE must be idle)")]:
        r = sub.add_parser(name, help=helptext, parents=[ue_opt])
        r.add_argument("--tac", help="report this TAC instead of the current one (6 hex digits)")
    m = sub.add_parser("mobility", help="Mobility Registration Update to target gNB", parents=[ue_opt])
    m.add_argument("gnb", type=int, help="target gNB ID, e.g. 2 or 3")
    m.add_argument("--tac", help="optional target TAC in 6-hex-digit form")
    for name, helptext in [("xn-handover", "Xn handover (Path Switch) of the connected UE to a target gNB"),
                           ("n2-handover", "N2 handover (through the AMF) of the connected UE to a target gNB")]:
        h = sub.add_parser(name, help=helptext, parents=[ue_opt])
        h.add_argument("gnb", type=int, help="target gNB ID")
        h.add_argument("--tac", help="target TAC in 6-hex-digit form")
        h.add_argument("--register", dest="register", action="store_true", default=None,
                       help="send a Mobility Registration Update after the handover "
                            "(default: only when the target gNB uses a different AMF)")
        h.add_argument("--no-register", dest="register", action="store_false", default=None,
                       help="never send the Mobility Registration Update")
    a = ap.parse_args()
    a.command = a.command.replace("-", "_")
    if a.command == "load":
        a.command = "load_" + a.load_command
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


def format_load(r):
    """The load status as a short table."""
    u, w = r["ues"], r["workers"]
    lines = ["load %r: %s, %ss, start rate %s cps" % (r["name"], r["state"], r["elapsed_s"], r["start_rate_cps"]),
             "UEs: %d started of %d, %d ok, %d failed, %d in progress (%d waiting for paging)" % (
                 u["started"], u["total"], u["finished_ok"], u["finished_failed"], u["in_progress"],
                 u["waiting_for_paging"]),
             "workers: %d busy of %d, %d queued" % (w["busy"], w["size"], w["queued"])]
    if r.get("wire"):
        x = r["wire"]
        lines.append("on the wire (last ~5s): %s InitialUEMessage/s, %s NGAP sent/s, %s received/s" % (
            x["initial_ue_message_per_s"], x["ngap_sent_per_s"], x["ngap_received_per_s"]))
    for w in r.get("warnings", []):
        lines.append("WARNING: " + w)
    lines.append("")
    lines.append("%-12s %8s %8s %6s %7s %6s %8s %8s %8s %8s %9s" % (
        "step", "started", "ok", "fail", "timeout", "ok %", "cps/5s", "avg ms", "p95 ms", "max ms", "late max"))
    for name, s in r["steps"].items():
        cps = [v for k, v in s.items() if k.startswith("cps_")][0]
        if not s["ok"]:                              # nothing succeeded, so there is nothing to time
            p95, avg, mx = "-", "-", "-"
        else:
            p95 = s["p95_ms"] if s["p95_ms"] is not None else ">%g" % BOUNDS_MS[-1]
            avg, mx = s["avg_ms"], s["max_ms"]
        ok_pct = "%.1f" % s["ok_pct"] if s.get("ok_pct") is not None else "-"
        lines.append("%-12s %8d %8d %6d %7d %6s %8s %8s %8s %8s %9s" % (
            name, s["started"], s["ok"], s["fail"], s["timeout"], ok_pct, cps, avg, p95, mx,
            "%s ms" % s["late_max_ms"]))
    if r["top_errors"]:
        lines.append("")
        lines.append("errors:")
        lines.extend("  %6d  %s" % (e["count"], e["error"]) for e in r["top_errors"])
    return "\n".join(lines)


def format_check(r):
    lines = ["scenario %r: UEs %s, start rate %s cps, gNBs %s, %d workers" % (
        r["name"], r["ues"], r["start_rate_cps"], r["gnbs"], r["workers"]), ""]
    for f in r["flows"]:
        lines.append("%8s%%  %7d UEs:  %s" % (("%.3f" % f["pct"]).rstrip("0").rstrip("."), f["ues"],
                                              "  ->  ".join(f["steps"])))
    return "\n".join(lines)


def watch_load(a):
    """Print the load status every a.watch seconds until the run ends."""
    while True:
        try:
            resp = request(a.socket, {"command": "load_status", "args": {}})
        except FileNotFoundError:
            print("Simulator is not running. Start it with: python3 start_gnbs.py", file=sys.stderr)
            sys.exit(2)
        except Exception as e:
            print("ERROR:", e, file=sys.stderr)
            sys.exit(1)
        if not resp["ok"]:
            print("ERROR:", resp["error"], file=sys.stderr)
            sys.exit(1)
        text = format_load(resp["result"])
        print(("\033[2J\033[H" + text) if sys.stdout.isatty() else text)
        if resp["result"]["state"] in ("done", "stopped"):
            return
        time.sleep(a.watch)


def main():
    a = parse_args()
    args = {}
    if a.command in ("load_check", "load_start"):
        try:
            with open(a.file) as f:
                args = {"scenario": json.load(f)}
        except (OSError, ValueError) as e:
            print("ERROR: cannot read scenario %s: %s" % (a.file, e), file=sys.stderr)
            sys.exit(1)
    elif a.command == "load_status" and a.watch:
        return watch_load(a)
    elif a.command == "mobility":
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
    elif a.command == "pdu_release":
        args = {"psi": a.psi}
    elif a.command == "deregister":
        args = {"switch_off": a.switch_off}
    elif a.command in ("periodic", "reregister"):
        args = {"tac": a.tac}
    elif a.command == "pdu":
        args = {"apn": a.apn, "psi": a.psi}
    if getattr(a, "ue", None):
        args["ue"] = a.ue
    try:
        resp = request(a.socket, {"command": a.command, "args": args})
        if resp["ok"]:
            result = resp["result"]
            if a.command == "load_status" and not a.json:
                result = format_load(result)
            elif a.command == "load_check":
                result = format_check(result)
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