"""Adding up the load status of several daemons into one status in the same shape as a single daemon's."""
from ..load.stats import BOUNDS_MS


def percentile(hist, p):
    """Upper edge of the bucket holding the p-th percentile (None: past the last bound), like StepStats."""
    done = sum(hist)
    if not done:
        return None
    need, seen = done * p / 100.0, 0
    for i, n in enumerate(hist):
        seen += n
        if seen >= need:
            return BOUNDS_MS[i] if i < len(BOUNDS_MS) else None
    return None


def _sum(dicts, key):
    return sum(d[key] for d in dicts)


def _step(parts):
    started, ok = _sum(parts, "started"), _sum(parts, "ok")
    fail, timeout = _sum(parts, "fail"), _sum(parts, "timeout")
    finished = ok + fail + timeout
    cps_key = [k for k in parts[0] if k.startswith("cps_")][0]
    hist = [sum(col) for col in zip(*[p["hist"] for p in parts])] if all("hist" in p for p in parts) else None
    avg = [(p["avg_ms"], p["ok"]) for p in parts if p["avg_ms"] is not None and p["ok"]]
    late = [(p["late_avg_ms"], p["started"]) for p in parts if p["late_avg_ms"] is not None and p["started"]]
    return {
        "started": started, "ok": ok, "fail": fail, "timeout": timeout, "hist": hist,
        "ok_pct": round(100.0 * ok / finished, 1) if finished else None,
        cps_key: round(sum(p[cps_key] for p in parts), 1),
        "avg_ms": round(sum(a * n for a, n in avg) / sum(n for _, n in avg), 1) if avg else None,
        "p50_ms": percentile(hist, 50) if hist else None,
        "p95_ms": percentile(hist, 95) if hist else None,
        "max_ms": max(p["max_ms"] for p in parts),
        "late_avg_ms": round(sum(a * n for a, n in late) / sum(n for _, n in late), 2) if late else None,
        "late_max_ms": max(p["late_max_ms"] for p in parts)}


def merge(statuses):
    """`statuses`: the load_status results of the daemons that answered (at least one)."""
    states = [s["state"] for s in statuses]
    if "running" in states:
        state = "running"
    elif "stopping" in states:
        state = "stopping"
    elif all(x == "done" for x in states):
        state = "done"
    else:
        state = "stopped"
    rates = [s["start_rate_cps"] for s in statuses]
    rate = round(sum(rates), 2) if all(isinstance(r, (int, float)) for r in rates) else "max"
    wires = [s["wire"] for s in statuses if s.get("wire")]
    wire = {k: round(sum(w[k] for w in wires), 1) for k in wires[0]} if wires else None
    names = []
    for s in statuses:
        for name in s["steps"]:
            if name not in names:
                names.append(name)
    steps = {n: _step([s["steps"][n] for s in statuses if n in s["steps"]]) for n in names}
    errors = {}
    for s in statuses:
        for e in s["top_errors"]:
            errors[e["error"]] = errors.get(e["error"], 0) + e["count"]
    top = sorted(errors.items(), key=lambda kv: -kv[1])[:8]
    warnings = []
    for s in statuses:
        for w in s["warnings"]:
            if w not in warnings:
                warnings.append(w)
    name = statuses[0]["name"].rsplit(" [d", 1)[0]
    return {
        "name": name, "state": state, "elapsed_s": max(s["elapsed_s"] for s in statuses),
        "start_rate_cps": rate,
        "ues": {k: _sum([s["ues"] for s in statuses], k) for k in statuses[0]["ues"]},
        "workers": {k: _sum([s["workers"] for s in statuses], k) for k in statuses[0]["workers"]},
        "wire": wire, "warnings": warnings, "steps": steps,
        "top_errors": [{"count": c, "error": e} for e, c in top]}