# Load testing

This is a plain guide to the load feature: how to start a load, watch it, stop it, how the worker pool and timeouts behave, how to use several daemons together, how much you can expect to run, and how the p95 number is worked out.

The idea is simple. You write a small JSON file that says "start these UEs, at this rate, and let each one do these steps". The simulator starts the UEs one after another at that rate and walks each one through its steps.

---

## 1. Running a load on one daemon

### Start the daemon

```
python3 start_gnbs.py -c config.json
```

This connects your gNBs to the AMF and does the NG Setup. Leave it running. Everything else is done from another terminal with `testctl.py`.

### Write a scenario

The smallest one is register only:

```json
{
  "name": "register_only",
  "ues": {"first": 1, "count": 10000},
  "rate": 100,
  "gnbs": [1],
  "timeout": "10s",
  "flow": [
    {"do": "register"}
  ]
}
```

What the fields mean:

| Field | Meaning |
|---|---|
| `name` | Any label. It shows in the status. |
| `ues.first`, `ues.count` | Which UEs to run. UE 1 uses the IMSI in `config.json`, UE 2 uses IMSI + 1, and so on. |
| `rate` | How many UEs to start per second. |
| `gnbs` | The gNBs the UEs are spread over (one after another: UE 1 on the first gNB, UE 2 on the next, ...). |
| `workers` | Size of the worker pool. Default 500. See below. |
| `timeout` | How long to wait for the AMF to answer one step. See below. |
| `flow` | The steps every UE walks through. |

Steps you can use in `flow`: `register`, `pdu`, `pdu_modify`, `pdu_release`, `release` (go idle), `paging`, `periodic`, `reregister`, `mobility`, `deregister`, `xn_handover`, `n2_handover`.

A longer flow, to show the extra options:

```json
"flow": [
  {"do": "register"},
  {"do": "pdu", "dnn": "internet", "wait": "2s"},
  {"do": "release", "wait": "2s"},
  {"split": [
    {"pct": 30, "flow": [{"do": "mobility", "gnb": "next"}]},
    {"pct": 70, "flow": [{"do": "periodic"}]}
  ]}
]
```

- `wait` is a pause before that step, counted from when the previous step finished.
- `repeat` runs a step several times.
- `split` sends a share of the UEs down one path and the rest down another. The percentages must add up to 100.
- A step can have its own `rate` to cap how fast that one step starts.

### Handovers in a load

`xn_handover` and `n2_handover` move a connected UE to another gNB.

```json
{
  "name": "handover",
  "ues": {"first": 1, "count": 1000},
  "rate": 20,
  "gnbs": [1, 2],
  "timeout": "10s",
  "flow": [
    {"do": "register"},
    {"do": "pdu", "dnn": "internet", "wait": "1s"},
    {"do": "xn_handover", "gnb": "next", "wait": "2s"},
    {"do": "n2_handover", "gnb": "next", "wait": "2s"}
  ]
}
```

| Step | Needs | Options |
|---|---|---|
| `xn_handover` | Connected UE, active PDU session, both gNBs on the same AMF | `gnb` |
| `n2_handover` | Connected UE. The gNBs can be on the same or different AMFs | `gnb`, `register` |

- `gnb` takes a gNB ID, or `next`, `prev`, `random`, the same as `mobility`. You need at least two gNBs in `gnbs`.
- After an N2 handover that changes AMF, the UE registers again. Set `"register": false` to skip it. The delay before it is `scenario.handover_registration_delay` in `config.json`.
- Don't put a handover after `release`. An idle UE can't be handed over.

### Check it, then start it

```
python3 testctl.py load check scenarios/register_only.json
python3 testctl.py load start scenarios/register_only.json
```

`check` only prints what the scenario would do (how many UEs take each path). It starts nothing, so use it first.

### Watch the stats

```
python3 testctl.py load status
python3 testctl.py load status --watch 2      # refresh every 2 seconds
```

How to read the table:

| Column | Meaning |
|---|---|
| started | Steps that have begun. |
| ok / fail / timeout | How they ended. A fail is an error or a reject. A timeout is no answer from the AMF in time. |
| ok % | ok out of the steps that have finished. |
| cps/5s | Steps started per second over the last 5 seconds. This should match your `rate`. |
| avg, p95, max ms | How long the ok steps took. See section 4 for p95. |
| late max | How late the latest step began compared with when it was due. If this keeps growing, the AMF or this machine can't keep up with your rate. |

Below the table you get the `errors:` list (the same error text is grouped and counted), the worker usage, and warnings. One more block can appear: `gNBs that look stuck`, which lists gNBs that have received nothing from the AMF for over 10 seconds.

A failed or timed-out step ends that UE. It does not retry.

### Stop it

```
python3 testctl.py load stop
```

UEs in the middle of a step finish that step. The rest are dropped. The UEs that already registered stay in the daemon's memory, so you can start another load that uses them (for example a deregister).

`python3 testctl.py close` closes all the SCTP connections and shuts the daemon down.

### How the worker pool works

Every step of every UE runs on a worker thread. A worker is busy only while a step is running, which means while it waits for the AMF's answer. A UE that is sitting in a `wait`, or waiting to be paged, holds no worker. That is why 500 workers can serve many thousands of UEs.

A rough rule for how many workers you need:

> workers busy ≈ UEs started per second × seconds one step takes

At 100 UEs a second with registrations taking 0.5 s each, about 50 workers are busy. If the AMF slows down, the same rate needs more workers. When the pool is full, new steps wait in a queue and start late, and the status warns you ("the worker pool is nearly full").

The status shows `workers busy N of M`. You set M with `"workers"` in the scenario. It can't be changed while a load is running.

### What `timeout` does

`timeout` is how long a UE waits for the AMF's answer to one step. If the answer doesn't come, the step is a timeout and that UE stops. If you don't set it, the value from `config.json` (`amf.timeout`, 30 s) is used. A scenario's `timeout` only applies while that load runs.

It matters for the pool, because a worker is held for the whole wait:

> workers held by stuck UEs ≈ stuck UEs per second × timeout

If one gNB stops getting answers, every UE on it holds a worker for the full timeout. With a 30 s timeout the pool fills fast, and healthy gNBs start late too. A shorter timeout (`"10s"` is a good value for tests) frees those workers sooner. Raising `workers` does not fix this.

---

## 2. Several daemons at once

One daemon is one Python process, so it uses about one CPU core. To go faster and with heavier load, run several daemons on the same machine. `clusterctl.py` starts them and treats them as one load.

### What it does

- It splits your scenario into N parts. Each daemon gets an equal block of UE numbers and 1/N of the rate.
- Each daemon has its own gNBs, with their own IDs: if the first daemon uses gNB 1–5, the second uses 11–15, the third 21–25, and so on. Each gNB makes its own NG Setup with the AMF.
- A handover stays within one daemon's gNBs, because the UE's state lives in that daemon. Give each daemon at least two gNBs, and use `next`, `prev` or `random` rather than a fixed gNB ID.
- `status` adds the numbers of all daemons together.

Because the gNB IDs of the first daemon are the ones in your config, **stop any single daemon first**. It would use the same IDs.

### Commands

```
python3 clusterctl.py check scenarios/register_5L.json -n 4 -c config.json
```
Shows how the scenario would be split. Starts nothing.

```
python3 clusterctl.py start scenarios/register_5L.json -n 4 -c config.json
```
Starts 4 daemons, waits for their gNBs to connect to the AMF, then starts the load in all of them. Add `-v` only for debugging, it makes the logs much bigger.

```
python3 clusterctl.py status
python3 clusterctl.py status --watch 2
```
The combined status, plus a line for each daemon. It tells you if a daemon is not answering.

```
python3 clusterctl.py stop
```
Stops the load in every daemon. The daemons stay up and keep their registered UEs and can be used to execute other system procedures on the same UEs.

```
python3 clusterctl.py run scenarios/dereg_5L.json -n 4 -c config.json
```
Starts another scenario on the daemons that are already running. Use it for the second part of a test: register everything first, then deregister. Use the same `-n` and the same UE range as before so each UE goes to the daemon that holds it. The earlier load must be finished or stopped.

```
python3 clusterctl.py down
```
Stops the load and shuts all the daemons down. The registered UEs are gone after this.

Where things are: files and logs for each daemon are in `/tmp/uesim_cluster/d1/`, `d2/`, ... (`daemon.log`, the config and scenario it received). Use `--dir` to change the folder.

---

## 3. How much can you run

Load Limit:

**The simulator side.** Each daemon is about one core, and the cost per UE depends on the flow:

| Flow |  About how many per second per daemon |
|---|---|---|
| Register only | 100-160 |
| Register + PDU + release + mobility  | about 70 |

These figures keep each daemon around 50-60% of a core, which leaves room for the OS. With 5 daemons that is roughly 650, 300 UEs a second. Check your own flow against these, as these are my estimates based on my tests

**Memory.** About 5–6 KB per UE. A million UEs is 5–6 GB spread over the daemons. The UEs stay in memory after the load ends, until you run `down`. Close browsers and other big programs before a large run if using a local system instead of VM.

Signs that you have reached a limit:
- `late max` keeps growing (the rate is not being kept).
- The workers are nearly full.
- The AMF's own timers fire: you will see repeated messages from the AMF and `Invalid Event` lines in its log.

---

## 4. How p95 is calculated

p95 means "95% of the steps finished within this time".

The obvious way is to keep every duration and sort them. With a million UEs that is a lot of memory and a lot of sorting while the load runs. We don't do that.

Instead the simulator keeps a row of **buckets**, each one a time range. The first holds steps up to 1 ms, and every next bucket is 20% wider than the one before: 1, 1.2, 1.44, ... up to about 56 seconds, with one last bucket for anything slower. That is about 60 buckets in total.

When a step finishes OK, the simulator finds its bucket and adds 1 to a counter. That is all it stores. Memory stays the same whether you run a hundred UEs or ten million, and the cost per step is tiny (the lookup takes under a microsecond).

To get p95, it walks the buckets from the fastest, adding up the counters, and stops at the bucket where the running total reaches 95% of all the ok steps. The p95 shown is the upper edge of that bucket.

What this means for the number:
- It can read up to 20% high (the real value is somewhere inside that bucket), never low. That is accurate enough to compare runs.
- `avg` and `max` are exact. Only p95 is rounded to a bucket.
- A value shown as `>56347.5` means more than 95% of the steps were slower than the last bucket.
- Only the **ok** steps are timed. Failed and timed-out steps are counted but not included in avg, p95 or max. Otherwise a pile of 30 s timeouts would affect the real response time. Look at the `fail` and `timeout` columns for those.
- When nothing succeeded, avg, p95 and max show `-`.

With several daemons, you can't average the p95 of each daemon. Instead each daemon sends its bucket counters, the cluster adds the counters together, and the p95 is worked out from the combined row. It is the same result as if one process had run the whole load.