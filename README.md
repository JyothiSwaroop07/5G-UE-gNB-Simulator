# 5G UE + gNB Simulator

A small Python simulator for testing a 5G core (AMF side). It brings up gNBs (configurable) and UEs (configurable), lets you run UE procedures one at a time from the command line, and can also push many UEs through a flow at a fixed rate to load an AMF.

```
testctl.py  --->  daemon (start_gnbs.py)  --->  N gNBs  --->  AMF
 (commands)         keeps SCTP + UE state        (N2 / NGAP)
```

The daemon stays running so the SCTP connections and the UE state are kept between commands.

## What it can do

| Command | What it does |
|---|---|
| `register` | Initial registration (authentication, security mode, registration complete) |
| `pdu [dnn] [--psi N]` | PDU session establishment. Without a dnn the one in config.json is used. Without `--psi` the next free PSI is used, so running it again opens a second session |
| `pdu-modify [options]` | UE-requested PDU session modification: asks the network for a QoS rule (and optionally a new QoS flow) for the traffic you describe. See "PDU session modification" below |
| `pdu-release [--psi N]` | UE-requested PDU session release. Without `--psi` the highest PSI in use is released. See "PDU session release" below |
| `release` (or `idle`) | gNB releases the UE context, UE goes to idle |
| `paging` | Waits for paging from the AMF, then sends a Service Request |
| `periodic [--tac <tac>]` | Periodic registration update from idle, on the serving gNB |
| `reregister [--tac <tac>]` | Registration using the stored 5G-GUTI from idle, on the serving gNB |
| `mobility <gnb> [--tac <tac>]` | Mobility registration update through another gNB |
| `n2-handover <gnb> [--no-register]` | N2 handover through another gNB (can be intra-AMF or inter-AMF) |
| `xn-handover <gnb>` | Xn handover (Path Switch) to another gNB |
| `deregister [--switch-off]` | UE-initiated deregistration |
| `status` | Shows gNB and UE state |
| `load check\|start\|status\|stop` | Run many UEs through a scenario at a set rate. See "Load testing" below |
| `close` | Closes all SCTP connections and stops the daemon |

Every command that acts on a UE takes `--ue N` (default 1). UE 1 uses the IMSI in config.json, UE n uses that IMSI plus n-1, with the same K and OPc. For example `python3 testctl.py register --ue 5` registers the fifth UE. UEs are created the first time you use them.

Security: NIA1 integrity and NEA0 (no ciphering) only.

## Requirements

- Linux with kernel SCTP (`sudo modprobe sctp`)
- Python 3.9 or newer

```bash
pip install pycrate CryptoMobile cryptography
```
(Note: If the above package installation doesn't work, use a python venv)
python3 -m venv ~/uesim && source ~/uesim/bin/activate and then u can do pip install

## Quick start

1. Edit `config.json` (see below): AMF address, UE keys, gNBs.
2. Start the daemon and leave it running:

```bash
python3 start_gnbs.py -c config.json
```

Add `-v` for debug logs.

3. In another terminal, run the procedures:

```bash
python3 testctl.py register
python3 testctl.py pdu internet
python3 testctl.py pdu ims --psi 2
python3 testctl.py pdu-modify
python3 testctl.py release
python3 testctl.py mobility 2
python3 testctl.py deregister
python3 testctl.py close
```

## Typical test flows

**Basic session**

```
register -> pdu -> release
```

**Paging**

```
register -> pdu -> release -> paging
```

Run `paging` first, then trigger paging from the AMF. The UE ignores the first few pages and answers on page number `paging_retries_before_response + 1`.

**Mobility**

```
register -> release -> mobility 2 -> release -> mobility 3
```

Mobility starts from idle, so release the UE first. Use `--tac` to pick which of the target gNB's TACs to report.

**Deregistration**

```
register -> deregister
register -> release -> deregister --switch-off
```

Works from connected or idle. A normal deregistration waits for the AMF's Accept. With `--switch-off` the AMF sends no Accept.

**Handovers**

```
register -> pdu -> xn-handover 2
```
Moves the UE from one gNB to another with a Path Switch Request. An active PDU session is needed. If the target gNB belongs to a different AMF, the Path Switch fails.

```
register -> pdu -> n2-handover 2
register -> pdu -> n2-handover 2 --no-register
```

Works for both intra-AMF and inter-AMF handovers. The argument after n2-handover is the target gNB ID.

The Registration after the Handover Notify can be turned off with `--no-register`. By default the UE registers after a handover that changes AMF. The delay before that Registration is `scenario.handover_registration_delay` in config.json (for example `100ms` or `2s`).

**Several PDU sessions**

```
register -> pdu internet -> pdu ims --psi 2 -> pdu-modify --psi 2
```

Each `pdu` call opens one more session. Without `--psi` the next free PSI is taken (up to 15).

**PDU session modification**

```
register -> pdu -> pdu-modify
register -> pdu -> pdu-modify --remote-ip 192.168.50.10 --protocol udp --remote-port 5060
register -> pdu -> pdu-modify --5qi 1 --gbr-kbps 128 --remote-ip 192.168.50.10 --protocol udp
```

The UE sends a PDU Session Modification Request and waits for the network's PDU Session Modification Command. It then answers with a PDU Session Modification Complete. The UE must be registered, connected (not idle) and have an active PDU session.

The request carries a requested QoS rule with one packet filter. With no options the filter matches all traffic on the existing default QoS flow. The options below describe the traffic and, optionally, ask for a new flow:

| Option | Meaning |
|---|---|
| `--remote-ip` | Remote IPv4 address to match. `a.b.c.d/len` matches a whole prefix, a plain address matches that host only |
| `--protocol` | `tcp`, `udp`, `icmp` or a protocol number |
| `--remote-port` | Remote port to match |
| `--direction` | `ul`, `dl` or `both` (default `both`) |
| `--5qi` | Also request a new QoS flow with this 5QI |
| `--gbr-kbps` | Guaranteed and maximum bit rate in kbit/s, for GBR 5QIs. Use with `--5qi` |
| `--qfi` | QoS flow the rule refers to. Default: the existing flow, or the next free number when `--5qi` is given |
| `--psi` | PDU session to modify. Default: the one in `scenario.pdu_session_id` |
| `--no-segregation` | Do not ask for a separate flow for the matched traffic |

The filter only tells the SMF what traffic to treat differently. The simulator does not send any user-plane traffic.

The Command can arrive in an NGAP PDU Session Resource Modify Request (the gNB answers with a Modify Response and passes the NAS message to the UE) or in a plain Downlink NAS Transport. Both are handled. If the SMF rejects the request, the command fails with the 5GSM cause. The QoS flows the UE knows about are updated from the Command and shown by `status`. If nothing arrives, the command ends when `scenario.procedure_timeout` expires.

**PDU session release**

```
register -> pdu -> pdu-release
register -> pdu internet -> pdu ims --psi 2 -> pdu-release --psi 2
```

The UE sends a PDU Session Release Request and waits for the network's PDU Session Release Command. It then answers with a PDU Session Release Complete. The UE must be registered, connected (not idle) and have at least one PDU session. Without `--psi` the highest PSI in use is released.

Don't confuse it with `release`, which only releases the UE context on the gNB side and takes the UE to idle. The PDU sessions stay.

The Command can arrive in an NGAP PDU Session Resource Release Command (the gNB answers with a Release Response and passes the NAS message to the UE) or in a plain Downlink NAS Transport. Both are handled. If the SMF rejects the request, the command fails with the 5GSM cause. When the last session is released, the UE IP and the QoS flows the UE knows about are cleared. If nothing arrives, the command ends when `scenario.procedure_timeout` expires.

## Load testing

The load part runs many UEs through a flow of procedures, starting them at a fixed rate, and reports how the core coped. It uses the same procedures as the commands above, so a step behaves exactly like the matching testctl command.

```bash
python3 testctl.py load check scenarios/mixed_split.json     # show what it would do, send nothing
python3 testctl.py load start scenarios/mixed_split.json     # start (returns at once, runs in the daemon)
python3 testctl.py load status --watch 2                     # refresh every 2 s until it ends
python3 testctl.py load stop                                 # stop early
```

`load status --json` prints the raw numbers.

### A scenario file

```json
{
  "name": "mixed",
  "ues": {"first": 1, "count": 100000},
  "rate": 200,
  "gnbs": [1, 2, 3],
  "timeout": "30s",
  "flow": [
    {"do": "register"},
    {"do": "pdu", "dnn": "internet", "wait": "2s"},
    {"do": "release", "wait": "2s"},
    {"split": [
      {"pct": 20, "flow": [{"do": "paging", "retries": 0, "timeout": "30m"}]},
      {"pct": 30, "flow": [{"do": "mobility", "gnb": "next"}]},
      {"pct": 50, "flow": [{"do": "periodic", "rate": 100}]}
    ]}
  ]
}
```

Every UE registers, opens a PDU session two seconds later, goes idle two seconds after that, and then 20% wait to be paged, 30% do a mobility update to the next gNB and 50% do a periodic registration (at most 100 per second). UEs start at 200 per second.

**Top-level keys**

| Key | Meaning |
|---|---|
| `name` | Label shown in the status |
| `ues.first`, `ues.count` | UE numbers to use. UE n has the config.json IMSI plus n-1, so those IMSIs must exist in the subscriber database |
| `rate` | UEs started per second. A number, or `"max"` to start as fast as the workers take them |
| `gnbs` | gNB IDs to use (must exist in config.json) |
| `gnb_assign` | `round_robin` (default): UE i goes to `gnbs[i % len]`. `block`: consecutive blocks of UEs per gNB |
| `workers` | Worker threads (default 500). Needed roughly `cps x average time a UE spends inside a step` |
| `timeout` | Overrides the AMF reply timeout and `procedure_timeout` while the run lasts |
| `quiet` | Default `true`: only warnings and errors are logged during the run |
| `fast_asn1` | Default `true`: skip pycrate's value checks while encoding and decoding NGAP (about 40% less CPU for that part) |
| `flow` | The list of steps |

Quiet logging and the pycrate shortcut are switched on only while a run is active and put back when it ends.

**Steps**

| Step | Options |
|---|---|
| `register` | |
| `pdu` | `dnn`, `psi` |
| `pdu_modify` | `psi`, `qfi`, `five_qi`, `gbr_kbps`, `remote_ip`, `remote_port`, `protocol` (a number: 6 tcp, 17 udp, 1 icmp), `direction`, `segregation` |
| `pdu_release` | `psi` |
| `release` (or `idle`) | |
| `periodic`, `reregister` | `tac` |
| `mobility` | `gnb`: a gNB ID, or `next`, `prev`, `random` (relative to the UE's current gNB, within `gnbs`). `tac` |
| `paging` | `retries` (pages to ignore), `timeout` (how long to wait for a page) |
| `deregister` | `switch_off` |
| `xn_handover` | `gnb`: same values as `mobility` |
| `n2_handover` | `gnb`: same values as `mobility`. `register`: `false` skips the Registration after the handover |

Every step also accepts:
- `wait`: pause before this step, counted from the end of the previous one (`"500ms"`, `"2s"`)
- `rate`: no more than this many of this step start per second
- `repeat`: run the step N times in a row

To repeat a group of steps, use `{"repeat": 12, "flow": [ ... ]}`. A mobility update needs an idle UE, so repeat it together with a release:

```json
{"repeat": 12, "flow": [{"do": "mobility", "gnb": "next"}, {"do": "release", "wait": "1s"}]}
```

`split` divides the UEs by percentage (the percentages must add up to 100) and can be nested. The shares are exact to within a few UEs, for any count.

**Handover steps**

A handover needs a connected UE, so put it before any `release`. Xn handover also needs an active PDU session.

```json
"flow": [
  {"do": "register"},
  {"do": "pdu", "dnn": "internet", "wait": "1s"},
  {"do": "xn_handover", "gnb": "next", "wait": "2s"},
  {"do": "n2_handover", "gnb": "next", "wait": "2s"}
]
```

List at least two gNBs in `gnbs`. Xn handover only works when both gNBs are on the same AMF. N2 handover works within one AMF or between two, and `scenario.handover_registration_delay` applies when the UE registers afterwards.

### Reading `load status`

```
load 'mixed': running, 61.2s, start rate 200 cps
UEs: 12000 started of 100000, 11830 ok, 12 failed, 158 in progress (0 waiting for paging)
workers: 41 busy of 500, 0 queued
on the wire (last ~5s): 199.8 InitialUEMessage/s, 804.2 NGAP sent/s, 812.4 received/s

step       started   ok  fail timeout  cps/5s  avg ms  p95 ms  max ms  late max
register     12000 11850   10       2   200.0   312.4     500  1803.2    1.9 ms
```

| Column | Meaning |
|---|---|
| `started`, `ok`, `fail`, `timeout`, `ok %` | Counts for that step. A timeout is no answer from the AMF within the time limit |
| `cps/5s` | Real start rate of the step over the last 5 seconds. This is the number to compare with your `rate` |
| `avg`, `p95`, `max ms` | How long the successful steps took. Failed and timed-out steps are only counted, not timed. `p95` is the upper edge of a histogram bucket, and each bucket is about 20% wider than the one before, so it is an upper bound at most about 20% above the real value |
| `late max` | Longest time between when a step was due and when it really started. If this grows, this machine or the AMF is not keeping up with the rate |

The `errors:` list at the bottom groups the most common failure messages. `WARNING:` lines appear when the worker pool is nearly full or steps start more than 100 ms late.

### Things to know about load runs

- **UE state is kept.** Finished UEs stay in the daemon (about 5 to 6 KB each), so a 100000 UE run adds roughly half a GB. To reuse the same UE numbers for another run, restart the daemon or use new numbers.
- **Different rates per step.** A step's `rate` only caps it, it cannot push it above the rate at which UEs reach it. To register at 2 cps and then add PDU sessions at 5 cps, run two scenarios one after the other on the same UE numbers.
  But triggering the load with multirate for multiple procedures is not supported
- **One process uses about one CPU core** (Python). A long flow costs several milliseconds of CPU per UE, so about 100 to 125 UEs per second per process. For more, we need to run several daemons with different `gnb_id`s, `--socket` paths and IMSI ranges which i will update the actual procedure and support soon.
- **Check the AMF side too.** The AMF has to accept the extra gNBs, and the subscribers must exist.
- **Don't use manual commands on UE numbers a run is using.**

## Configuration (`config.json`)

| Key | Meaning |
|---|---|
| `amf.ip`, `amf.port` | AMF N2 address (SCTP, usually 38412) |
| `amf.local` | Local IP to bind. Set this (see Notes) |
| `amf.timeout` | How long to wait for AMF replies, e.g. `30s` |
| `plmn.mcc`, `plmn.mnc` | PLMN used by all gNBs |
| `gnbs[]` | One entry per gNB: `gnb_id`, `tacs`, `snssais`. An optional `amf` object in an entry (for example its own `ip`) overrides the common AMF address for that gNB |
| `ue.imsi`, `ue.k`, `ue.opc` | Subscriber identity and keys. This is UE 1; UE n has the IMSI plus n-1 |
| `ue.mnc_len` | MNC length of the home PLMN, which is taken from the IMSI (default: the serving MNC length if the MCC matches, else 2) |
| `ue.apn` | DNN requested for the PDU session |
| `ue.imei`, `ue.svn` (or `ue.imeisv`) | Equipment identity sent when the AMF asks for it |
| `scenario.paging_retries_before_response` | Pages to ignore before answering |
| `scenario.paging_wait_timeout` | How long `paging` waits for the AMF |
| `scenario.registration_complete_delay` | Delay after receiving Registration Accept and before sending Registration Complete; accepts durations such as `500ms` or `2s` (default `0s`) |
| `scenario.handover_registration_delay` | Delay after Handover Notify before sending the Registration during n2-handover, for example `100ms`, `2s` (default `1s`) |
| `scenario.pdu_session_id` | PDU session ID used first (default 1) |
| `scenario.procedure_timeout` | Time limit for mobility, deregistration, handover, PDU session modification and PDU session release |
| `scenario.n3_ip` | N3 address in the session response. Empty uses the local IP |


## Folder layout

```
start_gnbs.py        starts the daemon
testctl.py           command-line client
close_gnbs.py        shortcut for "testctl.py close"
config.json          settings
scenarios/           example load scenarios (JSON)

uesim/
  utils.py           small helpers (PLMN, BCD, durations)
  crypto.py          Milenage, key derivation, NIA1
  ngap/              N2 layer
    constants.py       procedure codes and IE ids
    codec.py           encode / decode
    messages.py        builders for each NGAP message
    transfers.py       PDU session resource transfers
  nas/               N1 layer
    constants.py       message types
    causes.py          5GMM / 5GSM cause names
    identity.py        SUCI and 5G-GUTI encoding
    encoder.py         messages sent by the UE
    parser.py          messages received by the UE
    security.py        NAS keys, counters, integrity
  gnb/               gNB side
    sctp.py            SCTP socket
    gnb.py             one gNB: connection, NG Setup, and routing of each
                       downlink message to the UE it belongs to
  ue/                UE side
    ue.py              UE state and public methods
    nas_handler.py     reacts to downlink NAS messages
    ngap_handler.py    reacts to downlink NGAP messages
    procedures/        one file per procedure
      registration.py, pdu_session.py, pdu_modification.py, pdu_release.py, release.py,
      service_request.py, mobility.py, reregistration.py, deregistration.py,
      handover.py
  control/           daemon and client
    server.py          socket server
    client.py          command-line parsing
    commands.py        checks and dispatch for each command
    state.py           gNBs and UEs kept alive between commands
  load/              load testing
    scenario.py        reads and checks a scenario file, splits the UEs by percentage
    engine.py          starts UEs at the set rate and walks each through its steps
    stats.py           counters and latency numbers shown by "load status"
```

## How many UEs share a gNB

Each gNB keeps lookup tables from RAN-UE-NGAP-ID, AMF-UE-NGAP-ID and 5G-S-TMSI to the UE. The reader thread decodes each message from the AMF and puts it in the inbox of the UE it belongs to, and each procedure waits on its own UE's inbox. Messages that belong to no UE (NG Setup, a Handover Request for a UE not on this gNB yet) go to the gNB's own inbox. If exactly one UE is on a gNB and the IDs in a message match nobody, the message still goes to that UE. RAN-UE-NGAP-IDs are handed out per gNB, and the TAC a UE reports is kept per UE.

## Adding something new

- **New procedure:** add a file in `uesim/ue/procedures/`, a method in `ue/ue.py`, a function in `control/commands.py`, and a subcommand in `control/client.py`. Wait for messages with `ue.wait(...)`, not `ue.gnb.wait(...)`.
- **New load step:** add it to `STEPS` in `load/scenario.py` with the daemon command it runs and the options it accepts.
- **New NAS message:** build it in `nas/encoder.py`, and handle the reply in `ue/nas_handler.py`.
- **New NGAP message:** add a builder in `ngap/messages.py`.
