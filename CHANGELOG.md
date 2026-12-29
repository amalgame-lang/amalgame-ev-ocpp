# Changelog

## v0.2.2 (unreleased)

Fix: SIGTERM did not stop a process that runs the CSMS next to another
net-http server. Requires amalgame-net-http 0.36.0.

- net-http's stop flag was private to each package's code. In a process
  with the CSMS and an HTTP server started from the program or another
  package (the HTTP API of `examples/csms`, a Mosaic / net-http server),
  whichever handler was installed last won: either the CSMS never heard
  the signal, or the HTTP server did not stop when the CSMS did. The
  process kept running, and listening on the OCPP port; with
  `SO_REUSEPORT` a new instance on that port then shared the stations
  with the old one. net-http 0.36.0 keeps one flag and one handler for
  the whole process.
- `Csms.Spawn` no longer replaces the signal handler: it calls
  `Http1.DeferSignalStop(true)`. A SIGTERM / SIGINT runs the graceful
  shutdown (503 for new connections, Close 1001), whose end
  (`Http1.RequestShutdown()`) stops every net-http server of the process,
  whatever the order they were started in. A second signal stops at once.
- A stop requested elsewhere in the process (`Http1.RequestShutdown()`)
  now also runs `Shutdown()`: `WatchSignals` used to return without it.
- `Ocpp.InstallTermHandler` / `TermRequested` / `TermClear` are kept for
  code that uses them; `TermRequested` still starts the shutdown.
- Test: `tests/combined_server.am` + `tests/combined_test.py` (CSMS and
  `Http1.SpawnAsync` in one process, both start orders): SIGTERM, the
  station gets Close 1001, the process exits within 5 s, both ports are
  closed.
- docs/deployment.md: other servers in the process, second SIGTERM,
  `Http1.SetReusePort(false)` for a process alone on its port.

## v0.2.1 (unreleased)

Fix: failure containment with `_FORTIFY_SOURCE`.

- With `_FORTIFY_SOURCE` (on by default with `gcc -O2` on Ubuntu, Fedora
  and others) glibc compiles every `longjmp` into `__longjmp_chk`, which
  aborts when the target is on another stack. A throw in a guarded handler
  lands on the trampoline stack, so the CSMS aborted with
  `*** longjmp causes uninitialized stack frame ***` on the first failing
  handler. The header now gives the program its own `__longjmp_chk`: a jump
  to a catch target this package arranged (while a guard is active) goes
  through the unchecked `longjmp`; every other jump is passed to glibc's
  `__longjmp_chk` and keeps its check. Works whatever the include order
  and with amc 0.9.5 and 0.9.6; define `AMOCPP_NO_LONGJMP_CHK` to leave it
  out.
- CI: the suite also runs built with `-D_FORTIFY_SOURCE=3`.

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
