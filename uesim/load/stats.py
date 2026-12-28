"""Counters of a load run: per step, latency histogram, how late steps started, and recent rates."""
import threading
import bisect
import re

def _bounds(first=1.0, factor=1.2, last=60000.0):
    """Upper edges of the latency buckets in ms: each about 20% wider than the before one"""
    out, b = [], first
    while b <= last:
        out.append(round(b, 2))
        b *= factor
    
    return tuple(out)

# upper edges of the latency buckets, in ms
BOUNDS_MS = _bounds()
class StepStats:
    def __init__(self):
        self.started = self.ok = self.fail = self.timeout = 0
        self.total = self.longest = 0.0   #time and longest time of the ok requests only
        self.hist = [0] * (len(BOUNDS_MS) + 1)  #duration of ok requests only
        self.late_total = self.late_max = 0.0
        self.per_second = {}            # whole second of the run -> steps started in it

    def percentile(self, p):
        done = sum(self.hist)
        if not done:
            return None
        need, seen = done * p / 100.0, 0
        for i, n in enumerate(self.hist):
            seen += n
            if seen >= need:
                return BOUNDS_MS[i] if i < len(BOUNDS_MS) else None     # None: over the last bound
        return None


class Stats:
    def __init__(self):
        self.mu = threading.Lock()
        self.steps = {}
        self.errors = {}                # error text -> count

    def _get(self, name):
        s = self.steps.get(name)
        if s is None:
            s = self.steps[name] = StepStats()
        return s

    def start(self, name, late, at):
        with self.mu:
            s = self._get(name)
            s.started += 1
            s.late_total += late
            s.late_max = max(s.late_max, late)
            sec = int(at)
            s.per_second[sec] = s.per_second.get(sec, 0) + 1

    def done(self, name, seconds, outcome, err=None):
        with self.mu:
            s = self._get(name)
            setattr(s, outcome, getattr(s, outcome) + 1)
            if outcome == "ok":             # failed and timed-out steps are counted but not timed
                s.total += seconds
                s.longest = max(s.longest, seconds)
                s.hist[bisect.bisect_left(BOUNDS_MS, seconds * 1000)] += 1
            if err is not None:
                self._error(name, err)

    def failed_unstarted(self, name, outcome, err):
        """A step that failed before it could start (e.g. the UE never got paged)."""
        with self.mu:
            s = self._get(name)
            setattr(s, outcome, getattr(s, outcome) + 1)
            self._error(name, err)

    def _error(self, name, err):
        text = "%s: %s" % (name, re.sub(r"UE\d+", "UE*", str(err).replace("\n", " ")[:160]))
        self.errors[text] = self.errors.get(text, 0) + 1

    def snapshot(self, now, window=5):
        """Per-step numbers. `now` is seconds since the run began; rates use the last `window` whole seconds."""
        out = {}
        with self.mu:
            for name, s in self.steps.items():
                end = int(now)                                  # the current second is still filling
                span = min(window, end) or 1
                recent = sum(s.per_second.get(t, 0) for t in range(end - span, end))
                for t in [t for t in s.per_second if t < end - 20]:
                    del s.per_second[t]                         # only the recent seconds are needed
                finished = s.ok + s.fail + s.timeout
                out[name] = {
                    "started": s.started, "ok": s.ok, "fail": s.fail, "timeout": s.timeout,
                    "ok_pct": round(100.0 * s.ok / finished, 1) if finished else None,
                    "hist": list(s.hist),
                    "cps_last_%ds" % window: round(recent / float(span), 1),
                    "avg_ms": round(s.total / s.ok * 1000, 1) if s.ok else None,
                    "p50_ms": s.percentile(50), "p95_ms": s.percentile(95),
                    "max_ms": round(s.longest * 1000, 1),
                    "late_avg_ms": round(s.late_total / s.started * 1000, 2) if s.started else None,
                    "late_max_ms": round(s.late_max * 1000, 1)}
            errors = sorted(self.errors.items(), key=lambda kv: -kv[1])[:8]
        return out, [{"count": c, "error": e} for e, c in errors]