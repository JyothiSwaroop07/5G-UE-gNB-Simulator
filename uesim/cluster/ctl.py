"""Command line for running one load over several daemons: clusterctl.py check | start | status | stop | down."""
import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time

from ..control.client import format_load
from .merge import merge
from .plan import plan

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DIR = "/tmp/uesim_cluster"


def fail(text, code=1):
    print("ERROR:", text, file=sys.stderr)
    sys.exit(code)


def read_json(path, what):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        fail("cannot read %s %s: %s" % (what, path, e))


def ask(path, command, args=None, timeout=30):
    """One request to a daemon's control socket; returns the result or raises RuntimeError."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(path)
        s.sendall((json.dumps({"command": command, "args": args or {}}) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            part = s.recv(65536)
            if not part:
                break
            data += part
    if not data:
        raise RuntimeError("no answer from the daemon")
    resp = json.loads(data.decode())
    if not resp["ok"]:
        raise RuntimeError(resp["error"])
    return resp["result"]


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def state_file(folder):
    return os.path.join(folder, "cluster.json")


def load_state(folder):
    try:
        with open(state_file(folder)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def need_state(folder):
    st = load_state(folder)
    if not st:
        fail("no cluster found in %s (start one with: clusterctl.py start ...)" % folder)
    return st


def gnb_text(ids):
    return ", ".join(str(i) for i in ids)


# ---- check ---------------------------------------------------------------------------------------
def cmd_check(a):
    cfg, scn = read_json(a.config, "config"), read_json(a.scenario, "scenario")
    try:
        stride, parts = plan(cfg, scn, a.daemons)
    except ValueError as e:
        fail(e)
    total = scn.get("rate")
    print("cluster plan: %d daemons for scenario %r, %s UEs, start rate %s cps in total" % (
        a.daemons, scn.get("name", "load"), (scn.get("ues") or {}).get("count", 1),
        total if total is not None else "(from the first step)"))
    print("each daemon connects every gNB of the config: %d SCTP associations to the AMF in total" % (
        a.daemons * len(cfg["gnbs"])))
    print("gNB IDs of daemon d = configured ID + (d-1) * %d\n" % stride)
    for d, (c, s) in enumerate(parts):
        u = s["ues"]
        print("  d%-2d UEs %d..%d (%d)   rate %s cps   gNBs used %s   gNBs connected %s" % (
            d + 1, u["first"], u["first"] + u["count"] - 1, u["count"],
            ("%g" % s["rate"]) if "rate" in s else "-", gnb_text(s["gnbs"]),
            gnb_text(g["gnb_id"] for g in c["gnbs"])))
    print("\nAll those UE numbers need subscribers in the core (IMSI = the config IMSI + UE number - 1).")


# ---- start ---------------------------------------------------------------------------------------
def tail(path, n=15):
    try:
        with open(path, errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""


def wait_ready(d, procs, deadline):
    """Wait until daemon d answers `status`, which it does once all its gNBs are connected."""
    while time.time() < deadline:
        if procs[d["name"]].poll() is not None:
            fail("daemon %s stopped while starting. Last lines of %s:\n%s" % (
                d["name"], d["log"], tail(d["log"])))
        try:
            ask(d["socket"], "status", timeout=5)
            return
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.5)
    fail("daemon %s is not ready after the wait. See %s" % (d["name"], d["log"]))


def kill_all(daemons):
    for d in daemons:
        if alive(d["pid"]):
            try:
                os.kill(d["pid"], signal.SIGINT)
            except OSError:
                pass


def cmd_start(a):
    cfg, scn = read_json(a.config, "config"), read_json(a.scenario, "scenario")
    old = load_state(a.dir)
    if old and any(alive(d["pid"]) for d in old["daemons"]):
        fail("a cluster is already running in %s. Run: clusterctl.py down" % a.dir)
    try:
        stride, parts = plan(cfg, scn, a.daemons)
    except ValueError as e:
        fail(e)
    script = a.daemon_script or os.path.join(ROOT, "start_gnbs.py")
    os.makedirs(a.dir, exist_ok=True)
    daemons, procs = [], {}
    try:
        for d, (c, s) in enumerate(parts):
            name = "d%d" % (d + 1)
            folder = os.path.join(a.dir, name)
            os.makedirs(folder, exist_ok=True)
            paths = {"config": os.path.join(folder, "config.json"), "scenario": os.path.join(folder, "scenario.json"),
                     "socket": os.path.join(folder, "sim.sock"), "log": os.path.join(folder, "daemon.log")}
            for key, obj in (("config", c), ("scenario", s)):
                with open(paths[key], "w") as f:
                    json.dump(obj, f, indent=2)
            cmd = [sys.executable, script, "-c", paths["config"], "--socket", paths["socket"]]
            if a.verbose:
                cmd.append("-v")
            with open(paths["log"], "ab") as log:
                procs[name] = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                               start_new_session=True)     # keeps running after this command ends
            daemons.append(dict(paths, name=name, pid=procs[name].pid, gnbs=[g["gnb_id"] for g in c["gnbs"]],
                                ues=[s["ues"]["first"], s["ues"]["count"]]))
        with open(state_file(a.dir), "w") as f:
            json.dump({"scenario": scn.get("name", "load"), "daemons": daemons}, f, indent=2)
        print("started %d daemons, waiting for their gNBs to connect to the AMF ..." % len(daemons))
        deadline = time.time() + a.ready_timeout
        for d in daemons:
            wait_ready(d, procs, deadline)
        results = {}

        def go(d):
            try:
                with open(d["scenario"]) as f:
                    results[d["name"]] = ask(d["socket"], "load_start", {"scenario": json.load(f)})
            except Exception as e:
                results[d["name"]] = "ERROR: %s" % e
        threads = [threading.Thread(target=go, args=(d,)) for d in daemons]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    except SystemExit:
        kill_all(daemons)
        raise
    bad = [n for n, r in results.items() if str(r).startswith("ERROR")]
    for d in daemons:
        print("  %s: %s" % (d["name"], results[d["name"]]))
    if bad:
        kill_all(daemons)
        fail("load did not start on %s; the daemons were stopped" % ", ".join(bad))
    print("\nFollow it with: python3 clusterctl.py status --watch 2")


def cmd_run(a):
    """Start another scenario on the daemons that are already up (their UEs stay registered)."""
    st = need_state(a.dir)
    daemons = st["daemons"]
    gone = [d["name"] for d in daemons if not alive(d["pid"])]
    if gone:
        fail("%s is not running; start the cluster again with: clusterctl.py start ..." % ", ".join(gone))
    cfg, scn = read_json(a.config, "config"), read_json(a.scenario, "scenario")
    try:
        stride, parts = plan(cfg, scn, len(daemons))
    except ValueError as e:
        fail(e)
    results = {}

    def go(d, s):
        try:
            results[d["name"]] = ask(d["socket"], "load_start", {"scenario": s})
        except Exception as e:
            results[d["name"]] = "ERROR: %s" % e
    threads = [threading.Thread(target=go, args=(d, s)) for d, (_c, s) in zip(daemons, parts)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for d, (_c, s) in zip(daemons, parts):
        print("  %s: %s" % (d["name"], results[d["name"]]))
        if not str(results[d["name"]]).startswith("ERROR"):
            with open(d["scenario"], "w") as f:
                json.dump(s, f, indent=2)
            d["ues"] = [s["ues"]["first"], s["ues"]["count"]]
    st["scenario"] = scn.get("name", "load")
    with open(state_file(a.dir), "w") as f:
        json.dump(st, f, indent=2)
    bad = [n for n, r in results.items() if str(r).startswith("ERROR")]
    if bad:
        fail("the load did not start on %s (a load still running there? use: clusterctl.py stop)" % ", ".join(bad))
    print("\nFollow it with: python3 clusterctl.py status --watch 2")

# ---- status --------------------------------------------------------------------------------------
def collect(st):
    """([(daemon, status)], [(daemon, why not)]) for every daemon of the cluster."""
    good, bad = [], []
    for d in st["daemons"]:
        try:
            good.append((d, ask(d["socket"], "load_status", timeout=10)))
        except Exception as e:
            bad.append((d, str(e) if alive(d["pid"]) else "the daemon process is gone"))
    return good, bad


def format_cluster(good, bad):
    lines = [format_load(merge([s for _, s in good])), "", "daemons:"]
    for d, s in good:
        u = s["ues"]
        lines.append("  %-3s %-8s UEs %d..%d   started %6d  ok %6d  failed %5d  in progress %5d   workers busy %d/%d" % (
            d["name"], s["state"], d["ues"][0], d["ues"][0] + d["ues"][1] - 1, u["started"], u["finished_ok"],
            u["finished_failed"], u["in_progress"], s["workers"]["busy"], s["workers"]["size"]))
    for d, why in bad:
        lines.append("  %-3s NOT ANSWERING: %s (log: %s)" % (d["name"], why, d["log"]))
    if bad:
        lines.append("WARNING: the numbers above leave out the daemons that do not answer")
    return "\n".join(lines)


def cmd_status(a):
    st = need_state(a.dir)
    while True:
        good, bad = collect(st)
        if not good:
            fail("no daemon answers: %s" % "; ".join("%s: %s" % (d["name"], w) for d, w in bad))
        if a.json:
            print(json.dumps({"merged": merge([s for _, s in good]),
                              "daemons": {d["name"]: s for d, s in good},
                              "not_answering": [d["name"] for d, _ in bad]}, indent=2))
        else:
            text = format_cluster(good, bad)
            print("\033[2J\033[H" + text if a.watch and sys.stdout.isatty() else text)
        if not a.watch or all(s["state"] in ("done", "stopped") for _, s in good):
            return
        time.sleep(a.watch)


# ---- stop and down -------------------------------------------------------------------------------
def stop_loads(st):
    for d in st["daemons"]:
        try:
            ask(d["socket"], "load_stop", timeout=10)
            print("  %s: stopping" % d["name"])
        except Exception as e:
            print("  %s: %s" % (d["name"], e))


def cmd_stop(a):
    stop_loads(need_state(a.dir))


def cmd_down(a):
    st = need_state(a.dir)
    stop_loads(st)
    for d in st["daemons"]:
        if alive(d["pid"]):
            os.kill(d["pid"], signal.SIGINT)        # the daemon closes its SCTP associations and exits
    end = time.time() + 15
    while time.time() < end and any(alive(d["pid"]) for d in st["daemons"]):
        time.sleep(0.3)
    for d in st["daemons"]:
        if alive(d["pid"]):
            os.kill(d["pid"], signal.SIGKILL)
            print("  %s did not exit, killed" % d["name"])
        try:
            os.unlink(d["socket"])
        except OSError:
            pass
    os.unlink(state_file(a.dir))
    print("cluster stopped; the logs stay in %s" % a.dir)


def main():
    ap = argparse.ArgumentParser(description="Run one load scenario over several daemons on this machine.")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="where the per-daemon files and logs go (default %(default)s)")
    sub = ap.add_subparsers(dest="command", required=True)

    def plan_args(p):
        p.add_argument("scenario", help="scenario JSON, as for 'testctl.py load start'")
        p.add_argument("-n", "--daemons", type=int, required=True, help="number of daemons")
        p.add_argument("-c", "--config", default="config.json", help="config.json shared by the daemons")

    plan_args(sub.add_parser("check", help="show how the scenario would be split, start nothing"))
    st = sub.add_parser("start", help="start the daemons and the load")
    plan_args(st)
    st.add_argument("-v", "--verbose", action="store_true", help="debug logs in the daemons")
    st.add_argument("--ready-timeout", type=float, default=120, help="seconds to wait for the gNBs to connect")
    st.add_argument("--daemon-script", help=argparse.SUPPRESS)

    rn = sub.add_parser("run", help="start another scenario on the daemons that are already running")
    plan_args(rn)

    ss = sub.add_parser("status", help="the load status of all daemons added together")
    ss.add_argument("--watch", type=float, metavar="SECONDS", help="repeat every SECONDS until the load ends")
    ss.add_argument("--json", action="store_true", help="print the raw numbers")
    sub.add_parser("stop", help="stop the load in every daemon (the daemons stay up)")
    sub.add_parser("down", help="stop the load and shut the daemons down")
    a = ap.parse_args()
    if getattr(a, "daemons", 1) < 1:
        fail("--daemons must be at least 1")
    {"check": cmd_check, "start": cmd_start, "run": cmd_run, "status": cmd_status, "stop": cmd_stop, "down": cmd_down}[a.command](a)