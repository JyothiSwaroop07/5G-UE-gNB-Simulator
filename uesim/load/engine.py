"""Runs a Scenario: starts UEs at a set rate and walks each one through its steps.

One scheduler thread keeps a clock-ordered queue of "run this UE's next step at time t". Due steps go to a
pool of worker threads, which run the same daemon commands as testctl (register, pdu, ...). A UE that has
nothing to do (waiting between steps, waiting to be paged) holds no thread, so a few hundred workers
serve many thousands of UEs.

Rates are kept on an absolute clock: the i-th UE is due at start + i/rate, whatever happened before, so
the average rate does not drift. "late" in the status is how long after its due time a step really began;
if that grows, the AMF or the worker pool cannot keep up with the rate.
"""
import heapq
import itertools
import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from pycrate_asn1rt.asnobj import ASN1Obj

from ..control import commands
from ..utils import parse_dur
from .stats import Stats
from .scenario import GNB_STEPS

log = logging.getLogger("load")
sim_log = logging.getLogger("sim")

RUN, PAGE_TIMEOUT = 0, 1        # kinds of queue entry
# pycrate re-checks every value against the ASN.1 constraints on each encode and decode; switching that
# off makes NGAP encoding and decoding about 40% cheaper, which is the biggest cost of a UE
ASN_CHECKS = ("_SAFE_INIT", "_SAFE_VAL", "_SAFE_BND", "_SAFE_BNDTAB")


class Task:
    """One UE walking through its steps."""
    __slots__ = ("n", "ue", "steps", "pc", "due", "pages", "armed", "paged")

    def __init__(self, n, ue, steps, due):
        self.n, self.ue, self.steps, self.pc, self.due = n, ue, steps, 0, due
        self.pages, self.armed, self.paged = 0, False, False


class Run:
    def __init__(self, state, scenario):
        self.state, self.scn = state, scenario
        self.stats = Stats()
        self.cv = threading.Condition()
        self.heap, self._seq = [], itertools.count()
        self.limits = {}                        # (step, rate) -> next free slot
        self.armed = set()                      # tasks waiting to be paged
        self.total = scenario.count
        self.arrived = self.live = self.finished_ok = self.finished_bad = self.dropped = 0
        self.pending = self.running = 0         # handed to the pool but not started / running now
        self.state_name = "new"
        self.stopping = False
        self.t0 = self.t_end = 0.0
        self.wire = []                          # (time, NGAP sent, InitialUEMessage sent, NGAP received)
        self._saved = None
        self._asn_checks = {}
        self._thread = None
        self._pool = None

    # ---- control -----------------------------------------------------------
    @property
    def active(self):
        return self.state_name in ("running", "stopping")

    def start(self):
        s, scn = self.state, self.scn
        if not s.started:
            raise RuntimeError("gNB infrastructure is not started")
        for g in scn.gnbs:
            if g not in s.gnbs:
                raise ValueError("Scenario uses gNB %d, which is not in the config" % g)
        # settings the run changes while it lasts
        self._saved = (dict((k, s.scenario.get(k)) for k in ("procedure_timeout",)),
                       {gid: g.timeout for gid, g in s.gnbs.items()}, sim_log.level)
        if scn.timeout is not None:
            s.scenario["procedure_timeout"] = scn.timeout
            for g in s.gnbs.values():
                g.timeout = parse_dur(scn.timeout)
        if scn.quiet:
            sim_log.setLevel(logging.WARNING)   # a log line per message would cost more than the messages
        self._asn_checks = {a: getattr(ASN1Obj, a) for a in ASN_CHECKS if hasattr(ASN1Obj, a)}
        if scn.fast_asn1:
            for a in self._asn_checks:
                setattr(ASN1Obj, a, False)
        self._pool = ThreadPoolExecutor(max_workers=scn.workers, thread_name_prefix="load")
        self.state_name = "running"
        self.t0 = time.monotonic()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="load-scheduler")
        self._thread.start()
        log.warning("load %r started: UEs %d..%d at %s cps, %d workers", scn.name, scn.first,
                    scn.first + scn.count - 1, scn.rate or "max", scn.workers)

    def stop(self):
        with self.cv:
            if self.state_name == "running":
                self.stopping = True
                self.state_name = "stopping"
                self.cv.notify_all()

    def _restore(self):
        procedure_timeout, gnb_timeouts, level = self._saved
        for k, v in procedure_timeout.items():
            if v is None:
                self.state.scenario.pop(k, None)
            else:
                self.state.scenario[k] = v
        for gid, t in gnb_timeouts.items():
            self.state.gnbs[gid].timeout = t
        sim_log.setLevel(level)
        for a, v in self._asn_checks.items():
            setattr(ASN1Obj, a, v)

    # ---- scheduling (everything below holds self.cv unless noted) ------------
    def _push(self, due, kind, task):
        heapq.heappush(self.heap, (due, next(self._seq), kind, task))

    def _slot(self, step, ready):
        """When a step may start so that no more than step.rate of its kind start per second."""
        if not step.rate:
            return ready
        key = (step.name, step.rate)
        slot = max(ready, self.limits.get(key, 0.0))
        self.limits[key] = slot + 1.0 / step.rate
        return slot

    def _arrival_due(self, now):
        if self.arrived >= self.total or self.stopping:
            return None
        if self.scn.rate:
            return self.t0 + self.arrived / self.scn.rate
        # "max": start UEs as fast as the workers take them
        return now if self.pending + self.running < self.scn.workers * 2 else now + 0.005

    def _complete(self):
        return self.arrived >= self.total and self.live == 0

    def _new_tasks(self, now, batch):
        scn = self.scn
        while len(batch) < 500:
            due = self._arrival_due(now)
            if due is None or due > now:
                break
            n = scn.first + self.arrived
            self.arrived += 1
            try:
                ue = self.state.get_ue(n, scn.gnb_for(n))
            except Exception as e:                          # e.g. IMSI longer than configured
                self.stats.failed_unstarted("start", "fail", e)
                self.finished_bad += 1
                continue
            steps = scn.steps_for(n)
            task = Task(n, ue, steps, due + steps[0].wait)
            self.live += 1
            batch.append((RUN, task))

    def _loop(self):
        try:
            last_sample = 0.0
            while True:
                batch = []
                with self.cv:
                    while True:
                        now = time.monotonic()
                        if now - last_sample >= 1.0:
                            last_sample = now
                            self._sample(now)
                        if self.stopping:
                            self._discard()
                            if self.pending + self.running == 0:
                                return
                        elif self._complete():
                            return
                        arr = self._arrival_due(now)
                        due = [t for t in (arr, self.heap[0][0] if self.heap else None) if t is not None]
                        if due and min(due) <= now:
                            break
                        self.cv.wait(timeout=min(0.5, min(due) - now) if due else 0.5)
                    self._new_tasks(now, batch)
                    while self.heap and self.heap[0][0] <= now and len(batch) < 1000:
                        _due, _seq, kind, task = heapq.heappop(self.heap)
                        batch.append((kind, task))
                for kind, task in batch:                    # outside the lock
                    self._dispatch(kind, task)
        except Exception:
            log.exception("load scheduler failed")
        finally:
            self._finish_run()

    def _discard(self):
        """Stop: forget every UE that is not in the middle of a step."""
        if self.heap or self.armed:
            for _due, _seq, kind, task in self.heap:
                self._release(task)
            for task in list(self.armed):
                self._release(task)
            self.heap.clear()
            self.armed.clear()

    def _release(self, task):
        if task.ue is not None:
            task.ue.on_page = None
            task.ue = None
            self.live -= 1
            self.dropped += 1

    def _sample(self, now):
        g = self.state.gnbs.values()
        self.wire.append((now, sum(sum(list(x.sent.values())) for x in g),
                          sum(x.sent["InitialUEMessage"] for x in g),
                          sum(sum(list(x.received.values())) for x in g)))
        del self.wire[:-30]

    def _finish_run(self):
        with self.cv:
            ended_early = self.stopping
            self.state_name = "stopped" if ended_early else "done"
            self.t_end = time.monotonic()
        self._pool.shutdown(wait=False)
        self._restore()
        log.warning("load %r %s after %.1fs: %d UEs finished ok, %d failed", self.scn.name, self.state_name,
                    self.t_end - self.t0, self.finished_ok, self.finished_bad)

    # ---- running steps ------------------------------------------------------------
    def _dispatch(self, kind, task):
        if kind == PAGE_TIMEOUT:
            self._page_timeout(task)
            return
        step = task.steps[task.pc]
        if step.name == "paging" and not task.paged:
            self._arm(task, step)
            return
        with self.cv:
            self.pending += 1
        self._pool.submit(self._work, task)

    def _work(self, task):                                  # in a worker thread
        with self.cv:
            self.pending -= 1
            if self.stopping:                               # queued when the run was stopped: just drop it
                self._release(task)
                self.cv.notify_all()
                return
            self.running += 1
        step = task.steps[task.pc]
        t0 = time.monotonic()
        outcome, err = "ok", None
        self.stats.start(step.name, max(0.0, t0 - task.due), t0 - self.t0)
        try:
            self._execute(task, step)
        except TimeoutError as e:
            outcome, err = "timeout", e
        except Exception as e:
            outcome, err = "fail", e
        t1 = time.monotonic()
        self.stats.done(step.name, t1 - t0, outcome, err)
        with self.cv:
            self.running -= 1
            if outcome == "ok" and not self.stopping:
                self._advance(task, t1)
            else:
                self._finish_task(task, False)
            self.cv.notify_all()

    def _execute(self, task, step):
        if step.name == "paging":
            task.ue.service_request()                       # the page already arrived
            return
        args = dict(step.args, ue=task.n)
        if step.name in GNB_STEPS:
            args["gnb"] = self._mobility_target(task, step.args["gnb"])
        commands.COMMANDS[step.cmd](self.state, args)

    def _mobility_target(self, task, wanted):
        if isinstance(wanted, int):
            return wanted
        ids, here = self.scn.gnbs, task.ue.gnb.id
        i = ids.index(here) if here in ids else 0
        if wanted == "next":
            return ids[(i + 1) % len(ids)]
        if wanted == "prev":
            return ids[(i - 1) % len(ids)]
        others = [g for g in ids if g != here] or ids
        return random.Random(task.n * 7919 + task.pc).choice(others)

    def _advance(self, task, now):
        task.pc += 1
        task.paged = False
        if task.pc >= len(task.steps):
            self._finish_task(task, True)
            return
        step = task.steps[task.pc]
        task.due = self._slot(step, now + step.wait)
        self._push(task.due, RUN, task)

    def _finish_task(self, task, ok):
        if ok:
            self.finished_ok += 1
        else:
            self.finished_bad += 1
        task.ue = None
        self.live -= 1

    # ---- paging -----------------------------------------------------------------------------
    def _arm(self, task, step):
        """The UE waits (without a thread) to be paged; the gNB calls _on_page when a Paging message arrives."""
        ue = task.ue
        ignore = int(step.args.get("retries", ue.scen.get("paging_retries_before_response", 3)))
        wait = parse_dur(step.args.get("timeout", ue.scen.get("paging_wait_timeout", "600s")))
        with self.cv:
            if not (ue.registered and not ue.context_active and ue.s_tmsi is not None):
                self.stats.failed_unstarted("paging", "fail", "UE is not registered and idle")
                self._finish_task(task, False)
                self.cv.notify_all()
                return
            task.armed, task.pages = True, 0
            self.armed.add(task)
            ue.on_page = lambda u, m, t=task, ig=ignore: self._on_page(t, ig)
            self._push(time.monotonic() + wait, PAGE_TIMEOUT, task)

    def _on_page(self, task, ignore):                       # in the gNB's reader thread
        with self.cv:
            if not task.armed:
                return
            task.pages += 1
            if task.pages <= ignore:
                return
            task.armed, task.paged = False, True
            self.armed.discard(task)
            task.ue.on_page = None
            task.due = time.monotonic()
            self._push(task.due, RUN, task)
            self.cv.notify_all()

    def _page_timeout(self, task):
        with self.cv:
            if not task.armed:
                return                                      # it was paged in time
            task.armed = False
            self.armed.discard(task)
            task.ue.on_page = None
            self.stats.failed_unstarted("paging", "timeout", "no Paging received")
            self._finish_task(task, False)
            self.cv.notify_all()

    # ---- report ---------------------------------------------------------------------------
    def status(self):
        now = time.monotonic()
        elapsed = (self.t_end if not self.active and self.t_end else now) - self.t0
        steps, errors = self.stats.snapshot(elapsed)
        with self.cv:
            wire = None
            if len(self.wire) >= 2:
                a, b = self.wire[max(0, len(self.wire) - 6)], self.wire[-1]
                span = (b[0] - a[0]) or 1.0
                wire = {"initial_ue_message_per_s": round((b[2] - a[2]) / span, 1),
                        "ngap_sent_per_s": round((b[1] - a[1]) / span, 1),
                        "ngap_received_per_s": round((b[3] - a[3]) / span, 1)}
            warnings = []
            if self.running >= 0.9 * self.scn.workers:
                warnings.append("the worker pool is nearly full: raise \"workers\" in the scenario")
            late = [n for n, s in steps.items() if (s["late_avg_ms"] or 0) > 100]
            if late:
                warnings.append("steps start more than 100 ms late (%s): the AMF, or this machine, cannot "
                                "keep up with the rate" % ", ".join(late))
            return {
                "name": self.scn.name, "state": self.state_name, "elapsed_s": round(elapsed, 1),
                "start_rate_cps": self.scn.rate or "max",
                "ues": {"total": self.total, "started": self.arrived, "finished_ok": self.finished_ok,
                        "finished_failed": self.finished_bad, "dropped_by_stop": self.dropped, "in_progress": self.live,
                        "waiting_for_paging": len(self.armed)},
                "workers": {"size": self.scn.workers, "busy": self.running, "queued": self.pending},
                "wire": wire, "warnings": warnings, "steps": steps, "top_errors": errors}