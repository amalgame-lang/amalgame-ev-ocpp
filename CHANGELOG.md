# Changelog

## v0.2.0 (unreleased)

Robustness.

- Failure containment: action handlers, the fallback, OnConnect /
  OnDisconnect, the station and password checks, tasks, CallAsync
  callbacks and the log closure run guarded. A `throw` or a fault
  (SIGSEGV / SIGFPE / SIGBUS) becomes CALLERROR `InternalError` (handlers),
  HTTP 500 (checks) or a logged, counted failure (hooks, tasks); the
  process and the other stations keep running. Works across packages and
  with stock amalgame-async (per-fiber guards on a trampoline stack).
- Per-station limits: message size, rate limit with backpressure, ping /
  pong timeout, handshake and write timeouts, connection cap
  (`WithMaxMessageBytes`, `WithRateLimit`, `WithPing`,
  `WithHandshakeTimeoutMs`, `WithWriteTimeoutMs`).
- `Every(intervalMs, f)`, `Station.CallAsync(action, payload, done)`.
- Graceful shutdown on SIGTERM / SIGINT and `Shutdown(graceMs)`.
- Counters: `TotalHandlerFailures()`, `CallbackFailures`, `LastFailure`,
  `Ocpp.Faults()`, `Ocpp.RssKib()`.
- Tests: 243 (36 containment checks, `tests/robustness.py`), load at 1 000
  and 5 000 stations, 30-minute endurance run; docs/robustness.md.

## v0.1.0 (unreleased)

First version.

- OCPP-J 1.6, 2.0.1 and 2.1.
- `Csms`: server on amalgame-net-http WebSocket sessions (one fiber per
  station), subprotocol negotiation in server preference order,
  security profiles 0-3 checked before the upgrade, one handler per
  action with defaults, reconnecting stations replace their previous
  connection, `Spawn` to share the scheduler with an HTTP API.
- `Station`: typed commands (Reset, ChangeAvailability, RemoteStart /
  RequestStartTransaction, RemoteStop / RequestStopTransaction,
  Get/ChangeConfiguration, Get/SetVariables, TriggerMessage,
  UnlockConnector, ClearCache, DataTransfer) and `Call` for any action.
- `OcppFrame`, `OcppRpc`: CALL / CALLRESULT / CALLERROR, 2.1
  CALLRESULTERROR and SEND, correlation, per-call timeout, one
  outstanding CALL per direction, per-version error codes.
- Typed messages (585 classes) and payload validation generated from the
  OCA JSON schemas by `tools/gen.py` (schemas fetched by
  `tools/fetch_schemas.sh`, not committed: see SCHEMAS.md).
- `StationSim`: station simulator (ws:// and wss:// with client
  certificates) with charging-session scenarios for each version.
- Tests: 45 unit checks, 140 client/CSMS checks across the three
  versions and security profiles; `tests/load/loadgen.py` load generator.
- Examples: `examples/csms` (PostgreSQL + HTTP API + simulated station),
  `examples/minimal`.
