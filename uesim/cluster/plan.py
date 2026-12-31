"""Splitting one config and one scenario over several daemons. Pure functions: no processes, no sockets."""
import copy

from ..load.scenario import GNB_STEPS


def gnb_stride(cfg):
    """Daemon d uses the configured gNB IDs plus d * stride, so no two daemons share a gNB ID."""
    return 10 ** len(str(max(g["gnb_id"] for g in cfg["gnbs"])))


def split_config(cfg, d, stride):
    out = copy.deepcopy(cfg)
    for g in out["gnbs"]:
        g["gnb_id"] += d * stride
    return out


def ue_chunks(first, count, n):
    """[(first, count)] for each of n daemons: consecutive UE numbers, sizes differ by at most one."""
    base, extra = divmod(count, n)
    out, at = [], first
    for i in range(n):
        size = base + (1 if i < extra else 0)
        out.append((at, size))
        at += size
    return out


def _items(flow):
    """Every step or split branch dict in a flow, however deeply nested."""
    for item in flow or []:
        if not isinstance(item, dict):
            continue
        yield item
        if "split" in item:
            for branch in item["split"]:
                yield from _items([branch])
        if "flow" in item:
            yield from _items(item["flow"])


def split_scenario(scn, d, n, stride, default_gnb):
    """The scenario daemon d (0-based) of n runs: its own UE numbers, its share of the rate, its own gNB IDs.

    `default_gnb` is the first configured gNB ID, used when the scenario names no gNBs.
    """
    if n < 1 or not 0 <= d < n:
        raise ValueError("daemon %d of %d does not exist" % (d, n))
    out = copy.deepcopy(scn)
    ues = scn.get("ues") or {}
    first, count = int(ues.get("first", 1)), int(ues.get("count", 1))
    if count < n:
        raise ValueError("%d UEs cannot be shared by %d daemons" % (count, n))
    f, c = ue_chunks(first, count, n)[d]
    out["ues"] = {"first": f, "count": c}
    out["name"] = "%s [d%d/%d]" % (scn.get("name", "load"), d + 1, n)
    out["gnbs"] = [int(g) + d * stride for g in scn.get("gnbs", [default_gnb])]
    if isinstance(scn.get("rate"), (int, float)):
        out["rate"] = scn["rate"] / n
    for item in _items(out.get("flow")):
        if isinstance(item.get("rate"), (int, float)):      # a per-step cap
            item["rate"] = item["rate"] / n
        if item.get("do") in GNB_STEPS and isinstance(item.get("gnb"), int):
            item["gnb"] += d * stride                      # next / prev / random stay as they are
    return out


def plan(cfg, scn, n):
    """Everything start needs: [(config, scenario)] per daemon, plus the stride."""
    stride = gnb_stride(cfg)
    default_gnb = cfg["gnbs"][0]["gnb_id"]
    return stride, [(split_config(cfg, d, stride), split_scenario(scn, d, n, stride, default_gnb))
                    for d in range(n)]