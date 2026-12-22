# 5G UE + gNB Simulator

A small Python simulator for testing a 5G core (AMF side). It brings up gNBs(configurable) and one UE(configurable), and lets you run UE procedures one at a time from the command line.

```
testctl.py  --->  daemon (start_gnbs.py)  --->  N gNBs  --->  AMF
 (commands)         keeps SCTP + UE state        (N2 / NGAP)
```

The daemon stays running so the SCTP connections and the UE state are kept between commands.

## What it can do

| Command | What it does |
|---|---|
| `register` | Initial registration (authentication, security mode, registration complete) |
| `pdu dnn` | PDU session establishment with specified dnn, if not mentioned dnn, the dnn in the config.json will be considered as default |
| `pdu-modify [options]` | UE-requested PDU session modification: asks the network for a QoS rule (and optionally a new QoS flow) for the traffic you describe. See "PDU session modification" below |
| `release` (or `idle`) | gNB releases the UE context, UE goes to idle |
| `paging` | Waits for paging from the AMF, then sends a Service Request |
| `periodic [--tac <tac>]` | Periodic registration update from idle, on the serving gNB |
| `reregister [--tac <tac>]` | Registration using the stored 5G-GUTI from idle, on the serving gNB |
| `mobility <gnb> [--tac <tac>]` | Mobility registration update through another gNB |
| `n2-handover <gnb> [--no-register]` | N2 handover through other gnb (can be intra-amf or inter-amf) |
| `xn-handover <gnb>` | Xn Handover for inter-gnb or intra-gnb support | 
| `deregister [--switch-off]` | UE-initiated deregistration |
| `status` | Shows gNB and UE state |
| `close` | Closes all SCTP connections and stops the daemon |

Security: NIA1 integrity and NEA0 (no ciphering) only.

## Requirements

- Linux with kernel SCTP (`sudo modprobe sctp`)
- Python 3.9 or newer

```bash
pip install pycrate CryptoMobile cryptography
```
(Note: If the above Package installation doesnt work, use a python venv)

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
python3 testctl.py pdu dnn    (dnn optional)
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
Works from one gNB to other triggering PathSwitch Request, active PDU session is mandatory and the Handover triggered to different AMF's gNB gets failed.

```
register -> pdu -> n2-handover 2
register -> pdu -> n2-handover 2 --no-register
```

Works for both intra-amf and inter-amf handovers, the arguement after n2-handover is the target gNB id. 

The Registration trigger after handover notify is also customizable as stated (the registration presence and the delay before sending registration also i.e "handover_registration_delay" in config.json)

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

## Configuration (`config.json`)

| Key | Meaning |
|---|---|
| `amf.ip`, `amf.port` | AMF N2 address (SCTP, usually 38412) |
| `amf.local` | Local IP to bind. Set this (see Notes) |
| `amf.timeout` | How long to wait for AMF replies, e.g. `30s` |
| `plmn.mcc`, `plmn.mnc` | PLMN used by all gNBs|
  `home_mcc`, `home_mnc` | Home PLMN of the UE|
| `gnbs[]` | One entry per gNB: `gnb_id`, `tacs`, `snssais` |
| `ue.imsi`, `ue.k`, `ue.opc` | Subscriber identity and keys |
| `ue.apn` | DNN requested for the PDU session |
| `scenario.paging_retries_before_response` | Pages to ignore before answering |
| `scenario.paging_wait_timeout` | How long `paging` waits for the AMF |
| `scenario.procedure_timeout` | Time limit for mobility, deregistration and PDU session modification |
| `scenario.registration_complete_delay` | Delay after receiving Registration Accept and before sending Registration Complete; accepts durations such as `500ms` or `2s` (default `0s`) |
| `handover_registration_delay` | Delay after HandoverNotify before sending Registration during n2-handover - it can be in ms, or s eg: 100ms/5s/2s |
| `scenario.pdu_session_id` | PDU session ID to use |
| `scenario.n3_ip` | N3 address in the session response. Empty uses the local IP |

## Folder layout

```
start_gnbs.py        starts the daemon
testctl.py           command-line client
close_gnbs.py        shortcut for "testctl.py close"
config.json          settings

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
    identity.py        SUCI and 5G-GUTI encoding
    encoder.py         messages sent by the UE
    parser.py          messages received by the UE
    security.py        NAS keys, counters, integrity
  gnb/               gNB side
    sctp.py            SCTP socket
    gnb.py             one gNB: connection, NG Setup, receive queue
  ue/                UE side
    ue.py              UE state and public methods
    nas_handler.py     reacts to downlink NAS messages
    ngap_handler.py    reacts to downlink NGAP messages
    procedures/        one file per procedure
      registration.py, pdu_session.py, pdu_modification.py, release.py,
      service_request.py, mobility.py, deregistration.py, handover.py
  control/           daemon and client
    server.py          socket server
    client.py          command-line parsing
    commands.py        checks and dispatch for each command
    state.py           gNBs and UE kept alive between commands
```

## Adding something new

- **New procedure:** add a file in `uesim/ue/procedures/`, a method in `ue/ue.py`, a function in `control/commands.py`, and a subcommand in `control/client.py`.
- **New NAS message:** build it in `nas/encoder.py`, and handle the reply in `ue/nas_handler.py`.
- **New NGAP message:** add a builder in `ngap/messages.py`.

## Notes

- **Set `amf.local`** to the IP of the interface that reaches the AMF. If it is empty, the SCTP connection advertises every address on your machine. Some AMFs, especially behind NAT, then reset the connection a few seconds after NG Setup.
- **The DNN must be provisioned.** If the AMF replies with 5GMM cause 91 (DNN not supported or not subscribed in the slice), the DNN in `ue.apn` is missing from the subscriber's data for that slice. After changing subscription data, deregister and register again.
- **One UE only.** All five gNBs belong to the same UE, which is served by gNB 1 at start.
- **A procedure that fails** prints the error from the daemon. Run the daemon with `-v` for message-level logs.
- **Capture traffic** with Wireshark on the AMF interface (`sctp.port == 38412`).