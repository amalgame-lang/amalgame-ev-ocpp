# amalgame-ev-ocpp

**OCPP-J** (Open Charge Point Protocol, JSON over WebSocket) for
[Amalgame](https://github.com/amalgame-lang/Amalgame): versions **1.6**,
**2.0.1** and **2.1**. Build a CSMS, the central system that every charging
station of a network connects to, or simulate stations to test one.

- **CSMS server** (`Csms`): one fiber per station (Linux, epoll), the
  subprotocol (`ocpp2.1`, `ocpp2.0.1`, `ocpp1.6`) negotiated in the
  server's order of preference, security profiles 1, 2 and 3 checked
  before the WebSocket upgrade, a `Station` object per connection, one
  handler per action with sensible defaults.
- **Commands to stations** (`Station`): Reset, ChangeAvailability,
  RemoteStart / RequestStartTransaction, RemoteStop /
  RequestStopTransaction, Get/ChangeConfiguration (1.6),
  Get/SetVariables (2.x), TriggerMessage, UnlockConnector, ClearCache,
  DataTransfer, or any action with `Call(action, payload)`.
- **RPC framing** (`OcppFrame`, `OcppRpc`): CALL, CALLRESULT, CALLERROR
  and, in 2.1, CALLRESULTERROR and SEND; message ids unique per process;
  results correlated in both directions; a timeout per call; one
  outstanding CALL per direction; malformed frames answered with the
  error code of the version.
- **Typed messages and validation generated from the OCA JSON schemas**
  (`tools/gen.py`): 585 classes (`V16BootNotificationRequest`,
  `V201ChargingStationType`, ...), every received payload checked
  (types, required fields, enums, lengths, bounds, unknown properties)
  and answered with the right CALLERROR. See [SCHEMAS.md](SCHEMAS.md) for
  the source and licences of the schemas, [docs/messages.md](docs/messages.md)
  for the 39 / 64 / 91 actions.
- **Station simulator** (`StationSim`): connects over `ws://` or `wss://`
  (with a client certificate), boots, runs a charging session for its
  version, answers the CSMS commands.

## Install

```bash
amc package add github.com/amalgame-lang/amalgame-ev-ocpp@v0.2.2
```

Requires amc 0.9.5+, amalgame-net-http 0.36.0+ (WebSocket sessions, one
stop flag per process),
amalgame-net-websocket 0.2.0+ (simulator), amalgame-async 0.4.1+, and
OpenSSL. The CSMS needs Linux (fibers on epoll); the simulator and the
message classes work wherever the dependencies do.

## A CSMS

```amalgame
import Amalgame.Formats.Json
import Amalgame.Ev.Ocpp

public class Program {
    public static void Main(string[] args) {
        let csms: Csms = Csms.New(9000)
            .WithProtocols("ocpp2.1,ocpp2.0.1,ocpp1.6")    // preference order
            .WithSecurityProfile(1)                          // ws:// + Basic auth
            .WithHeartbeatInterval(300)
        csms.WithPasswordCheck((id: string, pw: string) => pw == Env_Get("OCPP_PW_" + id))

        // Keep the default answer (Accepted, currentTime, interval) and log.
        csms.On("BootNotification", (req: OcppRequest) => {
            Console.WriteLine(req.StationId + " booted with OCPP " + req.Version)
            return csms.DefaultResponse(req)
        })

        // Typed access to a 2.x payload.
        csms.On("TransactionEvent", (req: OcppRequest) => {
            let ev: V201TransactionEventRequest = V201TransactionEventRequest.Of(req.Payload)
            Console.WriteLine(ev.EventType() + " " + ev.TransactionInfo().TransactionId())
            return csms.DefaultResponse(req)
        })

        // Commands can be sent from any fiber, or from a handler.
        csms.WithOnConnect((st: Station) => {
            if (st.Version != "1.6") {
                let r: OcppResult = st.GetVariable("OCPPCommCtrlr", "HeartbeatInterval")
                Console.WriteLine(st.Id + ": " + r.ToJson())
            }
            return 0
        })

        csms.Serve()      // until SIGTERM / Http1.RequestShutdown()
    }
}
```

Stations connect to `ws://host:9000/ocpp/<station id>` (`WithPath` to
change the prefix). `examples/csms/` is a fuller example: state in
PostgreSQL (stations, connector status, transactions with energy), an
HTTP API in the same scheduler (`Csms.Spawn` + `Http1.SpawnAsync`) to list
stations and send Reset / remote start / remote stop / unlock, and a
simulated station to drive it.

### Handlers and defaults

`csms.On(action, handler)` applies to all versions; check `req.Version`
(or `req.Is16()`) where payloads differ. A handler returns the response
payload, or `req.Error(code, description)` to answer with a CALLERROR.
`csms.DefaultResponse(req)` is what the CSMS answers without a handler:

| Action | Default answer |
|---|---|
| BootNotification | Accepted, `currentTime`, `interval` = `HeartbeatInterval`; `station.State = "Accepted"` |
| Heartbeat | `currentTime` |
| Authorize, StartTransaction, StopTransaction (1.6), TransactionEvent (2.x) | `AuthorizeStatus` (Accepted by default: set `WithAuthorizeStatus` or a handler in production); 1.6 transaction ids numbered from 1 |
| StatusNotification | `{}`, the status kept in `station.ConnectorStatus(evse, connector)` |
| DataTransfer | `UnknownVendorId` |
| any action whose response has no required field (MeterValues, notifications...) | `{}` |
| anything else (SignCertificate, Get15118EVCertificate, ...) | CALLERROR `NotSupported` |
| an action the version does not define | CALLERROR `NotImplemented` |

### Security profiles

| Profile | Transport | Station authentication |
|---|---|---|
| 0 | ws:// | none (tests, closed networks) |
| 1 | ws:// | HTTP Basic: user = station id, `WithPasswordCheck` |
| 2 | wss:// (`WithTls(cert, key)`) | HTTP Basic |
| 3 | wss:// | client certificate signed by `WithClientCa(ca)`, CN = station id (`WithCnCheck(false)` to skip the CN) |

Refusals happen before the upgrade: 401 for bad or missing credentials,
403 for a certificate of another station, 404 for a wrong path or a
station refused by `WithStationCheck`, 400 when no subprotocol is common
(`WithDefaultProtocol("ocpp1.6")` accepts old 1.6 stations that offer
none). A station that reconnects replaces its previous connection.

### Station API

`Id`, `Version`, `State`, `RemoteAddr`, `CertCommonName`, `BootInfo`,
`Attributes` (`Attribute` / `SetAttribute`), `ConnectorStatus(evse,
connector)`, `Rpc` (counters: `CallsReceived`, `CallsSent`, `ErrorsSent`,
`ErrorsReceived`, `Malformed`, `LateResults`), `Close(code, reason)`, and
the commands listed at the top; each returns an `OcppResult` (`Ok`,
`Payload`, `Status()`, `ErrorCode`, `ErrorDescription`, `TimedOut`,
`LatencyUs`). Local failures use the codes `Timeout`, `NotConnected`,
`Busy`, or the validation code when our own request is invalid (it is
then not sent). `TimeoutMs` (30 s) is the default timeout,
`CallWithTimeout` sets one per call.

### Error codes

| Situation | 1.6 | 2.0.1 / 2.1 |
|---|---|---|
| not JSON, not an array, no id, wrong arity | FormationViolation | RpcFrameworkError |
| unknown message type | FormationViolation | MessageTypeNotSupported |
| payload not an object, unknown property | FormationViolation | FormatViolation |
| missing required field, array too short / long | OccurenceConstraintViolation (sic) | OccurrenceConstraintViolation |
| wrong JSON type | TypeConstraintViolation | TypeConstraintViolation |
| enum, length, bounds, date-time | PropertyConstraintViolation | PropertyConstraintViolation |
| unknown action | NotImplemented | NotImplemented |

When the id cannot be read the CALLERROR uses `"-1"`. CALLRESULT and
CALLERROR frames are never answered; in 2.1 neither are SEND and
CALLRESULTERROR, and an invalid CALLRESULT is reported to the peer with a
CALLRESULTERROR. Responses we receive are validated too: an invalid one
fails the call with the validation code.

## Typed messages

Each class wraps the JSON payload (`Raw`): a getter, `Has<Field>` and a
fluent `Set<Field>` per property, `<Field>Count` / `<Field>At(i)` /
`Add<Field>` for arrays, `Of(json)` to wrap a received payload,
`ToJson()`, and `Action()` on message classes.

```amalgame
let boot = new V201BootNotificationRequest()
boot.SetReason("PowerUp")
    .SetChargingStation(new V201ChargingStationType().SetModel("M1").SetVendorName("ACME"))
let r: OcppResult = sim.Call("BootNotification", boot.Raw)
let answer: V201BootNotificationResponse = V201BootNotificationResponse.Of(r.Payload)
```

1.6 nested objects have no names in the schemas: their classes are named
after the path (`V16MeterValuesRequestMeterValueSampledValue`).

## Simulator

```amalgame
let sim = new StationSim("CP-1", "2.0.1")          // offers ocpp2.0.1
sim.WithPassword("secret")                          // profile 1 / 2
// sim.WithTls("ca.pem", "cp1.pem", "cp1.key")      // wss://, profile 3
if (sim.Connect("csms.example.com", 9000, "/ocpp/")) {
    sim.Boot()
    sim.ChargingSession("TAG-1", 1, 3)   // authorize, start, 3 meter values, stop
    sim.Pump(10000)                      // answer CSMS commands for 10 s
    sim.Close()
}
```

It answers Reset, ChangeAvailability, Remote/Request Start/Stop,
TriggerMessage, ClearCache... with Accepted, GetConfiguration /
GetVariables from `Config`, ChangeConfiguration / SetVariables into it,
UnlockConnector with Unlocked; `On(action, handler)` replaces an answer;
`Received` lists the commands. `RawExchange` / `RawReceive` send and read
raw frames for protocol tests. It is blocking (one simulator per thread
or process); `tests/load/loadgen.py` simulates thousands of stations.

## Tests

```bash
tests/run_tests.sh [path/to/amc]
```

Builds against sibling checkouts of the dependencies (or
`~/.amalgame/packages`), creates throwaway certificates with openssl and
runs four CSMS (profiles 1, 2, 3 and a robustness one, ports 18310-18313,
`OCPP_TEST_PORT` to move them):

- unit tests (45): frames, error code names, validation per version,
  typed messages, helpers;
- client tests (176), for each version: handshake, boot, heartbeat, a full
  charging session, the CSMS commands, a command sent from inside a
  handler, timeouts on both sides with the late answer dropped, one CALL
  at a time, 17 to 21 malformed or invalid frames, failure containment
  (handlers that throw, dereference null, divide by zero, while another
  station is parked in a call; failing callbacks); then subprotocol
  preference and refusal, authentication failures, a Pending boot, a
  reconnecting station, profile 2 and profile 3 (good certificate,
  certificate of another station, none);
- robustness (18 + clean exit): flood, huge frames, slowloris, trickle,
  half-open and silent stations, failing hooks, graceful shutdown on
  SIGTERM (`tests/robustness.py`);
- the examples build.

Result on WSL 2 Debian, amc 0.9.5: 243 passed, 0 failed.

### Load

`tests/load/loadgen.py <host> <port> <stations> <seconds> [period] [ramp]`
(Python standard library) connects stations in turn on 1.6, 2.0.1 and
2.1, boots them, then sends a Heartbeat, StatusNotification or
MeterValues every period seconds and measures the time to each answer
(`LOADGEN_PREFIX` names the stations, `LOADGEN_CHURN` makes them
reconnect). Against `tests/csms_server` (profile 0, validation on, default
limits), one process, WSL 2 Debian, 12 cores:

| Stations | Period | Messages/s | Server CPU | Server RSS | p50 / p95 / p99 / max | Failures |
|---|---|---|---|---|---|---|
| 1 000 | 10 s | 103 | 3.9 % of a core | 233 MB | 0.9 / 1.5 / 2.0 / 56 ms | 0 |
| 5 000 | 10 s | 573 | 20 % | 943 MB | 0.5 / 2.1 / 49 / 155 ms | 0 |
| 5 000 | 2 s | 2 842 | 48 % | 951 MB | 2.6 / 149 / 158 / 162 ms | 0 |

One core saturates around 5 000 messages/s. A 30-minute run with 2 000
stations reconnecting every 5 minutes (731 050 calls, 10 983
reconnections) had no error and a flat memory profile (RSS 466 → 471 MB
over the last 80 %). Details, conditions and the robustness numbers:
[docs/robustness.md](docs/robustness.md).

Running a CSMS in production (systemd, TLS and security profiles,
reverse proxy, PostgreSQL, logs, sizing, OCPI, upgrades):
[docs/deployment.md](docs/deployment.md).

## Robustness (v0.2.0)

- A handler, hook, task or callback that throws or faults (null object,
  division by zero) does not end the process: the CALL gets
  `InternalError`, the failure is logged and counted
  (`TotalHandlerFailures()`, `CallbackFailures`, `LastFailure`).
- Per-station limits: frame size (`WithMaxMessageBytes`, 256 KiB), rate
  with backpressure (`WithRateLimit`, 50/s burst 200), handshake and write
  timeouts, ping / pong (`WithPing`), connection cap.
- `Every(intervalMs, f)` runs guarded periodic tasks on the scheduler.
- Graceful shutdown on SIGTERM / SIGINT or `Shutdown(graceMs)`: 503 for new
  connections, Close 1001 once each station has no call in progress, then
  `Serve()` returns 0. The other net-http servers of the process (an HTTP
  API, Mosaic) stop with it, whatever the order they were started in.
- One thread of fibers (see docs/robustness.md for why, and how to scale
  out). What cannot be contained (a `try` of your own across a fiber park,
  stack overflow, faults in libgc / OpenSSL...) is listed there too.

## Limits

- The CSMS runs in one thread (fibers): CPU-heavy handlers delay every
  station.
- No persistence of its own: pending calls and station state live in
  memory (see the example for a database).
- Not implemented: OCPP 2.x security features beyond the transport
  (certificate management messages are typed and validated, but the CSMS
  answers NotSupported), smart-charging logic, offline message queues on
  the simulator, binary WebSocket frames. OCPI is a separate package
  (amalgame-ev-ocpi).
- The 2.1 SEND message is supported in the frames; no stream state
  (`OpenPeriodicEventStream`) is kept.

## Licence

Apache-2.0 (see `LICENSE`, `NOTICE.md`). The OCPP schemas are © Open
Charge Alliance; see [SCHEMAS.md](SCHEMAS.md).
