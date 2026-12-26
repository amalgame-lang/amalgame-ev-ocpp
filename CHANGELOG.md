# Changelog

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
