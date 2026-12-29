"""Load scenario: a JSON file turned into checked flows. Pure data, no networking.

{
  "name": "mixed",
  "ues": {"first": 1, "count": 100000},    # UE numbers; UE 1 has the configured IMSI, UE n has IMSI + n-1
  "rate": 200,                              # UEs started per second (the rate of the first step)
  "gnbs": [1, 2, 3],                        # UEs are spread over these gNBs
  "flow": [
    {"do": "register"},
    {"do": "pdu", "dnn": "internet", "wait": "2s"},      # wait = pause after the previous step finished
    {"do": "release", "wait": "2s"},
    {"split": [                                          # percentages of the UEs
      {"pct": 20, "flow": [{"do": "paging", "wait": "1s"}]},
      {"pct": 30, "flow": [{"repeat": 12, "flow": [{"do": "mobility", "gnb": "next"}, {"do": "release", "wait": "1s"}]}]},
      {"pct": 50, "flow": [{"do": "periodic", "rate": 100}]}
    ]}
  ]
}
"""
import itertools

from ..utils import parse_dur

# step name -> daemon command and the arguments it accepts
STEPS = {
    "register": ("register", ()),
    "pdu": ("pdu", ("dnn", "psi")),
    "pdu_modify": ("pdu_modify", ("psi", "qfi", "five_qi", "gbr_kbps", "remote_ip", "remote_port",
                                  "protocol", "direction", "segregation")),
    "release": ("release", ()),
    "idle": ("release", ()),
    "periodic": ("periodic", ("tac",)),
    "reregister": ("reregister", ("tac",)),
    "mobility": ("mobility", ("gnb", "tac")),
    "xn_handover": ("xn_handover", ("gnb", "tac", "register")),
    "n2_handover": ("n2_handover", ("gnb", "tac", "register")),
    "deregister": ("deregister", ("switch_off",)),
    "paging": (None, ("retries", "timeout")),    # waits for the AMF to page the UE, then Service Request
}
GNB_CHOICES = ("next", "prev", "random")     # values of "gnb" in a mobility step
GNB_STEPS = ("mobility", "xn_handover", "n2_handover")     # steps that move the UE to another gNB
COMMON = {"do", "wait", "rate", "repeat"}
# Each split gives UE n a position n*alpha mod 1 (a Weyl sequence). Any run of consecutive UE numbers is spread
# almost evenly over 0..1, so the percentages come out right to within a few UEs, and different splits
# (different irrational alphas) do not line up with each other.
ALPHAS = (0.6180339887498949, 0.4142135623730951, 0.7320508075688772, 0.6457513110645906,
          0.2360679774997897, 0.3166247903553998)


class ScenarioError(ValueError):
    pass


class Step:
    __slots__ = ("name", "cmd", "args", "wait", "rate")

    def __init__(self, name, cmd, args, wait, rate):
        self.name, self.cmd, self.args, self.wait, self.rate = name, cmd, args, wait, rate

    def label(self):
        bits = [self.name]
        if self.args:
            bits.append(",".join("%s=%s" % kv for kv in sorted(self.args.items())))
        if self.wait:
            bits.append("after %gs" % self.wait)
        if self.rate:
            bits.append("@%g cps" % self.rate)
        return " ".join(bits)


class Split:
    def __init__(self, index, branches):
        self.index = index                    # order of the split in the file
        self.branches = branches              # [(lo, hi, nodes, pct)]  lo <= bucket < hi, buckets 0..999

    def pick(self, n, u=None):
        """Branch of UE `n`, and where in that branch it sits (0..1) for splits nested inside it.

        A split inside a branch divides the UEs of that branch by `u`, so its percentages stay exact."""
        if u is None:
            u = (n * ALPHAS[self.index % len(ALPHAS)]) % 1.0
        bucket = min(int(u * 1000), 999)
        for k, (lo, hi, _nodes, _pct) in enumerate(self.branches):
            if lo <= bucket < hi:
                return k, (bucket - lo + 0.5) / (hi - lo)
        return len(self.branches) - 1, 0.5


def _rate(value, where):
    if value in (None, 0, "max"):
        return None
    try:
        r = float(value)
    except (TypeError, ValueError):
        raise ScenarioError("%s: rate must be a number (cps) or \"max\", got %r" % (where, value))
    if r <= 0:
        raise ScenarioError("%s: rate must be positive" % where)
    return r


def _parse_flow(raw, counter, where):
    if not isinstance(raw, list):
        raise ScenarioError("%s: a flow is a list of steps" % where)
    nodes = []
    for i, item in enumerate(raw):
        here = "%s[%d]" % (where, i)
        if not isinstance(item, dict):
            raise ScenarioError("%s: a step is an object" % here)
        if "split" in item:
            nodes.append(_parse_split(item, counter, here))
            continue
        if "do" not in item and "flow" in item:             # {"repeat": N, "flow": [...]}: a group of steps
            extra = set(item) - {"repeat", "flow"}
            if extra:
                raise ScenarioError("%s: a group only has \"repeat\" and \"flow\" (got %s)" % (here, ", ".join(sorted(extra))))
            times = int(item.get("repeat", 1))
            if times < 1:
                raise ScenarioError("%s: repeat must be at least 1" % here)
            nodes.extend(_parse_flow(item["flow"], counter, here + ".flow") * times)
            continue
        name = item.get("do")
        if name not in STEPS:
            raise ScenarioError("%s: unknown step %r (use one of %s)" % (here, name, ", ".join(sorted(STEPS))))
        cmd, allowed = STEPS[name]
        extra = set(item) - COMMON - set(allowed)
        if extra:
            raise ScenarioError("%s: %s does not take %s" % (here, name, ", ".join(sorted(extra))))
        args = {k: item[k] for k in allowed if k in item}
        gnb = args.get("gnb")
        if name in GNB_STEPS:
            if gnb is None:
                raise ScenarioError("%s: %s needs \"gnb\" (a gNB ID, or next / prev / random)" % (here, name))
            if gnb not in GNB_CHOICES:
                try:
                    args["gnb"] = int(gnb)
                except (TypeError, ValueError):
                    raise ScenarioError("%s: gnb must be a gNB ID or one of %s" % (here, ", ".join(GNB_CHOICES)))
        repeat = int(item.get("repeat", 1))
        if repeat < 1:
            raise ScenarioError("%s: repeat must be at least 1" % here)
        wait = parse_dur(item.get("wait", 0), default=-1)
        if wait < 0:
            raise ScenarioError("%s: cannot read wait %r (use 500ms, 2s, ...)" % (here, item.get("wait")))
        rate = _rate(item.get("rate"), here)
        nodes.extend(Step(name, cmd, dict(args), wait, rate) for _ in range(repeat))
    return nodes


def _parse_split(item, counter, where):
    extra = set(item) - {"split"}
    if extra:
        raise ScenarioError("%s: a split only has \"split\" (got %s)" % (where, ", ".join(sorted(extra))))
    raw = item["split"]
    if not isinstance(raw, list) or len(raw) < 2:
        raise ScenarioError("%s: split needs at least two branches" % where)
    index = next(counter)
    total, branches, cum = 0.0, [], 0.0
    for k, b in enumerate(raw):
        here = "%s.split[%d]" % (where, k)
        if not isinstance(b, dict) or "pct" not in b:
            raise ScenarioError("%s: a branch is {\"pct\": N, \"flow\": [...]}" % here)
        pct = float(b["pct"])
        if pct < 0:
            raise ScenarioError("%s: pct cannot be negative" % here)
        nodes = _parse_flow(b.get("flow", []), counter, here + ".flow")
        lo, cum = round(cum * 10), cum + pct
        hi = 1000 if k == len(raw) - 1 else round(cum * 10)
        branches.append((lo, hi, nodes, pct))
        total += pct
    if abs(total - 100) > 1e-6:
        raise ScenarioError("%s: the percentages add up to %g, they must add up to 100" % (where, total))
    return Split(index, branches)


class Scenario:
    def __init__(self, raw, default_gnb=1):
        if not isinstance(raw, dict):
            raise ScenarioError("the scenario must be a JSON object")
        known = {"name", "ues", "rate", "gnbs", "gnb_assign", "workers", "timeout", "quiet", "fast_asn1", "flow", "note"}
        extra = set(raw) - known
        if extra:
            raise ScenarioError("unknown scenario key(s): %s" % ", ".join(sorted(extra)))
        self.name = raw.get("name", "load")
        ues = raw.get("ues") or {}
        self.first = int(ues.get("first", 1))
        self.count = int(ues.get("count", 1))
        if self.first < 1 or self.count < 1:
            raise ScenarioError("ues.first and ues.count must be at least 1")
        self.gnbs = [int(g) for g in raw.get("gnbs", [default_gnb])]
        if not self.gnbs:
            raise ScenarioError("gnbs cannot be empty")
        self.gnb_assign = raw.get("gnb_assign", "round_robin")
        if self.gnb_assign not in ("round_robin", "block"):
            raise ScenarioError("gnb_assign is round_robin or block")
        self.workers = int(raw.get("workers", 500))          # threads start only when needed
        self.timeout = raw.get("timeout")            # overrides amf.timeout / procedure_timeout while running
        if self.timeout is not None and parse_dur(self.timeout, default=-1) <= 0:
            raise ScenarioError("cannot read timeout %r" % (self.timeout,))
        self.quiet = bool(raw.get("quiet", True))
        self.fast_asn1 = bool(raw.get("fast_asn1", True))
        counter = itertools.count()
        self.nodes = _parse_flow(raw.get("flow", []), counter, "flow")
        if not self.nodes:
            raise ScenarioError("the flow is empty")
        self.splits = next(counter)
        # UEs start at the "rate" key, or at the "rate" of a first step
        self.rate = _rate(raw.get("rate"), "rate")
        if self.rate is None and isinstance(self.nodes[0], Step):
            self.rate = self.nodes[0].rate
        self._cache = {}

    def steps_for(self, n):
        """The step list UE `n` follows (shared between UEs that take the same branches)."""
        taken, out = [], []
        self._walk(self.nodes, n, taken, out, None)
        key = tuple(taken)
        flow = self._cache.get(key)
        if flow is None:
            flow = self._cache[key] = tuple(out)
        return flow

    def _walk(self, nodes, n, taken, out, u):
        for node in nodes:
            if isinstance(node, Split):
                k, inner = node.pick(n, u)
                taken.append((node.index, k))
                self._walk(node.branches[k][2], n, taken, out, inner)
            else:
                out.append(node)

    def numbers(self):
        return range(self.first, self.first + self.count)

    def gnb_for(self, n):
        i = n - self.first
        if self.gnb_assign == "block":
            return self.gnbs[min(i * len(self.gnbs) // self.count, len(self.gnbs) - 1)]
        return self.gnbs[i % len(self.gnbs)]

    # ---- description for "load check" ---------------------------------------
    def describe(self):
        usage = {}
        for n in self.numbers():
            flow = self.steps_for(n)
            usage[flow] = usage.get(flow, 0) + 1
        rows = []
        for flow, count in sorted(usage.items(), key=lambda kv: -kv[1]):
            rows.append({"ues": count, "pct": round(100.0 * count / self.count, 3),
                         "steps": [s.label() for s in flow]})
        return {"name": self.name, "ues": "%d..%d (%d)" % (self.first, self.first + self.count - 1, self.count),
                "start_rate_cps": self.rate or "max", "gnbs": self.gnbs, "workers": self.workers,
                "fast_asn1": self.fast_asn1, "flows": rows}