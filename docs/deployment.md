# Deploying an Amalgame CSMS

How to run a CSMS built on amalgame-ev-ocpp for a network of chargers:
build, service, TLS, proxy, database, logs, sizing, scaling, the OCPI side
and upgrades. It describes what the package (v0.2.0) and its examples do
today; where something is up to you, it says so.

The package is a library: you write the CSMS program (handlers, storage,
business rules) and this guide is about running that program.
`examples/csms/csms.am` (PostgreSQL, HTTP API) is used as the reference
program below; it is an example, not a finished product.

## 1. Build

Requirements on the build machine: Linux x86-64, amc 0.9.5 or later, gcc,
the development headers of OpenSSL 3, Boehm GC and, for PostgreSQL,
libpq.

```bash
mkdir my-csms && cd my-csms
# amalgame.toml with a [package] section, then:
amc package add github.com/amalgame-lang/amalgame-ev-ocpp@v0.2.0
amc package add github.com/amalgame-lang/amalgame-database-postgresql   # if you use PostgreSQL
cp /path/to/csms.am .
amc build csms.am -o csms
```

`amalgame.lock` pins every dependency to a tag and a commit: commit it
with your program so that a rebuild uses the same code. The binary is
dynamically linked; on the target machine (Debian names) it needs
`libgc1`, `libssl3`, `zlib1g`, `libzstd1` and, with PostgreSQL, `libpq5`
(check with `ldd ./csms`). The CSMS needs Linux at run time (fibers on
epoll); `Serve()` / `Spawn()` fail elsewhere.

On a build machine that runs several builds at once (CI, several
checkouts), give each build its own temporary directory
(`TMPDIR=$(mktemp -d) amc build ...`): amc writes intermediate package
objects to `$TMPDIR/amc-pkg-<amc version>-<name>.o`, a name shared by
every build with the same amc, and two concurrent builds of different
revisions of a package can then link each other's objects (observed as
crashes at run time).

## 2. Running it as a systemd service

```ini
# /etc/systemd/system/csms.service
[Unit]
Description=OCPP CSMS (Amalgame)
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
Type=simple
User=csms
Group=csms
EnvironmentFile=/etc/csms/csms.env
ExecStart=/opt/csms/bin/csms
# Graceful shutdown: SIGTERM, then up to ShutdownGraceMs (10 s by default)
# for the stations to be closed; keep a margin before SIGKILL.
KillSignal=SIGTERM
TimeoutStopSec=30
Restart=always
RestartSec=5
# One file descriptor per station, plus the database pool, the listening
# sockets and the API connections.
LimitNOFILE=65536
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
# Only if the CSMS itself listens on a port below 1024 (443):
# AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
```

```bash
# /etc/csms/csms.env  (mode 0600, owner root) — variables read by examples/csms
OCPP_PORT=9000
HTTP_PORT=9001
DATABASE_URL=host=db.internal dbname=ocpp user=csms password=... sslmode=require
# OCPP_DEMO_PASSWORD is a fallback password for stations without a row in
# station_passwords: leave it unset in production.
```

Notes, checked against the code:

- **SIGTERM / SIGINT** start a graceful shutdown (`Csms.Spawn` installs the
  handler; `Serve()` calls `Spawn`): new connections get HTTP 503, each
  station is closed with 1001 once the CALL it is handling or the command
  waiting for its answer is done, the rest are closed when
  `ShutdownGraceMs` is over (`WithShutdownGraceMs`, default 10 000 ms),
  then the accept loop stops and `Serve()` returns 0 (tested in
  `tests/robustness.py`). Set `TimeoutStopSec` above the grace period. A
  second SIGTERM stops at once, without waiting for the grace period;
  systemd's SIGKILL is the backstop.
- **Other servers in the process** (the HTTP API of `examples/csms`, a
  Mosaic / net-http server) stop at the end of the CSMS's graceful
  shutdown, whatever the order they were started in (since v0.2.2 with
  amalgame-net-http 0.36.0: one stop flag and one signal handler for the
  whole process). Up to v0.2.1 such a process could keep running, and
  listening on the OCPP port, after SIGTERM: systemd then killed it after
  `TimeoutStopSec`.
- **Restart=always** rather than `on-failure`: `examples/csms` prints
  "cannot open the database" or "cannot listen on" and returns from
  `Main`, which exits with status 0. systemd does not restart a service
  you stopped yourself, whatever the `Restart=` value.
- **LimitNOFILE**: each station is one socket. The default soft limit
  (1024 on most distributions) is far below the default connection cap
  (`WithMaxConnections`, 10 000). When the process is out of descriptors,
  `accept` fails and the connection stays in the listen backlog (1024)
  until a descriptor is freed; keep `LimitNOFILE` well above
  `MaxConnections`. Above the cap, new stations get HTTP 503.
- **One instance per port.** The listening socket is opened with
  `SO_REUSEPORT` (amalgame-net-http): a second process started on the same
  port does not fail, the kernel spreads new connections over both, and a
  command for a station connected to the other process cannot reach it.
  Do not start two instances on one port (check that your deployment tool
  stops the old one first). A process that is the only server on its port
  can call `Http1.SetReusePort(false)` (amalgame-net-http 0.36.0+) before
  `Serve()` / `Spawn()`: a second instance then fails with "cannot listen
  on" instead of sharing the stations. It applies to every listener the
  process opens afterwards: leave it out if the same process uses Mosaic
  `ServeAsyncWorkers`.
- Restarting the process drops every connection: stations reconnect (with
  their own back-off) and boot again. State that lives only in memory
  (`Station` objects, calls in flight, `Attributes`) is lost; keep what
  matters in the database (the example writes stations, connector status
  and transactions).

## 3. TLS and security profiles

| Profile | What the station does | CSMS configuration |
|---|---|---|
| 1 | `ws://` + HTTP Basic | `WithSecurityProfile(1)` + `WithPasswordCheck` |
| 2 | `wss://` + HTTP Basic | `WithSecurityProfile(2).WithTls(cert, key)` + `WithPasswordCheck`, or profile 1 behind a TLS proxy (section 4) |
| 3 | `wss://` + client certificate | `WithSecurityProfile(3).WithTls(cert, key).WithClientCa(ca)`; the CSMS must terminate TLS itself (or sit behind a TCP pass-through) |

```amalgame
let csms: Csms = Csms.New(443)
    .WithSecurityProfile(3)
    .WithTls("/etc/csms/tls/server.pem", "/etc/csms/tls/server.key")
    .WithClientCa("/etc/csms/tls/stations-ca.pem")
```

What the code does (amalgame-net-http `WsSession`, `csms.am`):

- The server certificate file is read with
  `SSL_CTX_use_certificate_chain_file`: put the certificate followed by
  its intermediates in it. The key must match (checked at start; a
  failure makes `Serve()` / `Spawn()` return an error).
- TLS 1.2 minimum.
- Profile 3: the client chain is verified against the CA file
  (`SSL_VERIFY_PEER | SSL_VERIFY_FAIL_IF_NO_PEER_CERT`; the file may hold
  several CA certificates), then the certificate's common name must equal
  the station id in the URL (HTTP 403 otherwise; `WithCnCheck(false)` to
  skip). No CRL or OCSP check is made: to revoke a station, refuse it in
  `WithStationCheck` or remove it from your list.
- Profiles 1 and 2: the Basic user must be the station id; the password
  goes to your `WithPasswordCheck` closure. `examples/csms` compares it
  with a clear-text column (`station_passwords.password`): store a hash
  instead in production (the check is your code).
- Certificates are loaded once, when the server starts. Renewing them
  means a restart (stations reconnect), or a TLS proxy that reloads on
  its own.
- Refusals happen before the WebSocket upgrade: 401 (credentials), 403
  (certificate of another station), 404 (path, unknown station), 400 (no
  common subprotocol), 503 (shutting down, connection cap).
- OCPP 2.x certificate management messages (SignCertificate,
  InstallCertificate…) are validated but answered `NotSupported` by
  default: issuing and rotating station certificates is not provided.

## 4. Reverse proxy, or direct TLS

Both work for profiles 1 and 2. Behind a proxy:

- Stations connect to `/ocpp/<station id>` (`WithPath` to change the
  prefix); the id is the last path segment, at most 64 characters. Keep
  the path as is.
- The proxy must pass the WebSocket upgrade and the `Sec-WebSocket-Protocol`
  and `Authorization` headers.
- Idle timeout: a station is silent between heartbeats
  (`WithHeartbeatInterval`, 300 s by default). The CSMS pings a station
  after 60 s of silence and closes it if nothing comes back 30 s later
  (`WithPing`), so a proxy read timeout above 90 s keeps the connection;
  a longer one is fine.
- The CSMS sees the proxy's address: `Station.RemoteAddr` is the peer of
  the TCP connection. Neither `X-Forwarded-For` nor the PROXY protocol is
  read.
- The proxy holds two descriptors per station: raise its own limits
  (nginx `worker_connections`, `worker_rlimit_nofile`).

nginx, TLS terminated by the proxy, CSMS in profile 1 behind it (the
station sees profile 2):

```nginx
map $http_upgrade $connection_upgrade { default upgrade; '' close; }

server {
    listen 443 ssl;
    server_name csms.example.com;
    ssl_certificate     /etc/nginx/tls/csms.pem;
    ssl_certificate_key /etc/nginx/tls/csms.key;
    ssl_protocols TLSv1.2 TLSv1.3;

    location /ocpp/ {
        proxy_pass http://127.0.0.1:9000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
    }
}
```

The hop from the proxy to the CSMS is clear text with the station's
password in it: keep it on the same host or a private network. The CSMS
cannot be bound to one address: it listens on every interface (IPv6 and
IPv4) of its port, so block that port from outside with the firewall,
otherwise stations could bypass the proxy and talk to it without TLS.

Profile 3 needs the client certificate at the CSMS: either let the CSMS
listen on the public port with `WithTls` / `WithClientCa` (direct TLS),
or use a layer-4 pass-through (nginx `stream`, HAProxy `mode tcp`) that
does not terminate TLS.

The HTTP API of `examples/csms` (port `HTTP_PORT`) has no authentication
and also listens on every interface: firewall it, or put an authenticating
proxy in front.

## 5. PostgreSQL

The package has no storage of its own. `examples/csms` creates its tables
at start-up (`CREATE TABLE IF NOT EXISTS`):

| Table | Content |
|---|---|
| `stations` | id, version, vendor, model, connected, last boot, last seen |
| `station_passwords` | id, password (clear text in the example) |
| `connector_status` | station, evse, connector, status, time |
| `transactions` | station, transaction id, id tag, start, stop, meter start / last (Wh) |

- Queries go through a pool (`PostgreSQL.OpenPool(dsn, 8)`, 8 connections
  in the example): a query parks the station's fiber, the other stations
  keep being served. If every connection is busy, handlers wait for one;
  size the pool for your write rate.
- There are no schema migrations: `CREATE TABLE IF NOT EXISTS` does not
  alter an existing table. Change the schema with your own migration
  tool.
- `UPDATE stations SET connected = false` runs at start-up, so the
  `connected` column is right after a crash.
- Backups are ordinary PostgreSQL backups (`pg_dump` for a logical copy,
  base backups plus WAL archiving for point-in-time recovery). Nothing in
  the CSMS needs to be stopped for them.
- If the database is unreachable at start, the example exits. Later, a
  write that fails is printed (`db: ...`) and the handler still answers
  the station (the write is lost). Decide in your own handlers whether to
  answer with an error instead. The behaviour of the pool while the
  server is down was not tested.

## 6. Logs and metrics

**Logs.** The CSMS is quiet by default. `WithLog(closure)` receives one
line per event: connections, disconnections, refusals (with the reason),
replaced connections, malformed frames, late results, failed handlers,
hooks and tasks, shutdown progress. It does not log each message. Write
the lines to stdout and journald stores them (`journalctl -u csms`); the
package has no log levels, files or rotation (journald, or the
amalgame-logging package in your closure).

**Metrics.** There is no metrics endpoint. The counters exist and can be
exported by your program (in the HTTP API of the example, or logged
periodically):

| Value | Meaning |
|---|---|
| `csms.Count()` | connected stations |
| `csms.Accepted`, `csms.Refused` | connections accepted / refused since start |
| `csms.TotalHandlerFailures()` | handlers that threw or faulted |
| `csms.CallbackFailures`, `csms.LastFailure` | hooks, tasks, checks that failed |
| `st.Rpc.CallsReceived`, `CallsSent`, `ErrorsSent`, `ErrorsReceived`, `Malformed`, `LateResults` | per station |
| `OcppResult.LatencyUs`, `TimedOut` | per command sent to a station |
| `Ocpp.RssKib()` | resident memory of the process |

```amalgame
csms.Every(60000, (x: int) => {
    Console.WriteLine("stats stations=" + String_FromInt(csms.Count())
        + " accepted=" + String_FromInt(csms.Accepted)
        + " refused=" + String_FromInt(csms.Refused)
        + " handler_failures=" + String_FromInt(csms.TotalHandlerFailures())
        + " rss_kib=" + String_FromInt(Ocpp.RssKib()))
    return 0
})
```

## 7. Sizing

Measured on WSL 2 Debian, 12 cores, with `tests/csms_server` (profile 0,
validation on, default limits, handlers that only answer) and
`tests/load/loadgen.py`; details in [robustness.md](robustness.md).

| Figure | Value | From |
|---|---|---|
| Throughput of one core | about 5 500 messages/s | saturation run, 5 000 stations at one message per 0.5 s: 100 % of one core, p50 510 ms (a noisy run) |
| At half load | 2 842 messages/s, 48 % of a core, p99 158 ms | 5 000 stations, one message per 2 s |
| Memory | about 190 KB per connected station | 943 MB RSS for 5 000 stations (233 MB for 1 000) |
| Endurance | 30 min, 2 000 stations, 400 messages/s, 10 983 reconnections, 731 050 calls: 0 errors, RSS levels off (+7 MB over the last 80 %) | robustness.md |

How to use them:

- A station sends little: a heartbeat every `HeartbeatInterval`, status
  changes, and meter values while charging (every 30 to 60 s on typical
  configurations). 10 000 stations at one message every 30 s on average
  is about 330 messages/s, under 10 % of one core for the protocol work,
  and about 2 GB of memory. Raise `WithMaxConnections` above 10 000 for
  more stations.
- The figures are for the CSMS alone. Your handlers' work (database
  writes, business rules) comes on top, on the same thread: measure your
  program with `loadgen.py`. A handler waiting for PostgreSQL parks its
  fiber and does not block the others; CPU spent in handlers does.
- Plan for reconnection storms: after a restart or a network outage
  every station reconnects and boots within a short time. The endurance
  run above reconnected 2 000 stations continuously without errors, and
  200 stalled handshakes did not delay a booting station (1–2 ms). These
  runs were without TLS; TLS handshakes at the CSMS cost extra CPU on the
  same thread and were not measured (a TLS proxy moves that cost
  elsewhere).
- Above 5 000 stations, the numbers are extrapolated, not measured.

## 8. Beyond one core (not provided)

One CSMS process uses one thread of fibers (see robustness.md, "Threads
and cores", for why). The package does not provide clustering. What a
larger network would need, all of it to be built and operated by you:

- several CSMS processes (or hosts), each holding a share of the
  stations;
- a router in front that sends each station to the same process every
  time, by station id (the last path segment): for example a consistent
  hash on the URI in HAProxy or nginx. A station that lands on another
  process after a reconnection is simply served there; nothing is shared
  between processes in memory;
- a shared database for the state (stations, transactions, passwords);
- a way to send a command to a station connected to another process: the
  `Station` object exists only in the process that holds the connection,
  so a command API must find that process (for example each process
  records `connected` + its own address in the database, and the API
  forwards to it).

The OCPI bridge (`amalgame-ev-ocpi`, `examples/bridge`) assumes one
process that sees every station.

## 9. OCPI (roaming)

[amalgame-ev-ocpi](https://github.com/amalgame-lang/amalgame-ev-ocpi)
adds the OCPI CPO role (2.1.1, 2.2.1, 2.3.0) and has an example bridge,
an OCPP CSMS that is also an OCPI CPO. What matters for a deployment:

- **Public URL.** `OcpiCpo.New(country, party, name, baseUrl)`: `baseUrl`
  is the public URL of the OCPI root, without a trailing slash
  (`OCPI_URL` in the examples, e.g. `https://cpo.example.com/ocpi`). The
  versions endpoint is `baseUrl + "/versions"`, and this URL is what the
  CPO sends to its partners in its credentials.
- **TLS.** `OcpiCpo.Serve(port)` serves plain HTTP (one thread per
  connection). OCPI requires HTTPS between parties: put a TLS reverse
  proxy in front (ordinary HTTP, no WebSocket) that maps the public
  `baseUrl` onto it, and keep the plain-HTTP port closed to the outside.
- **Onboarding a partner.** Give the eMSP a token A out of band and
  allow it with `AllowTokenA(token, name)` (`OCPI_TOKEN_A` in the
  examples). The eMSP calls the credentials endpoint with it; the CPO
  fetches the eMSP's versions and endpoints with the eMSP's token B,
  answers with a new token C (random, from `/dev/urandom`) and forgets
  token A. The other direction (the CPO registers with a party that gave
  it a token A): `cpo.Register(versionsUrl, tokenA)`. Updates and
  unregistration: `UpdateCredentials`, `Unregister`, and the eMSP's
  PUT / DELETE on credentials.
- **Keep the registrations.** With the in-memory store
  (`OcpiStore.Memory()`, the default and what `examples/bridge` uses),
  registrations, tokens received from eMSPs and published objects are
  lost at every restart and partners must register again. Use a
  persistent store (`examples/pg-store`: one table `ocpi_docs`,
  `cpo.LoadParties()` at start-up). In that example `OCPI_TOKEN_A` is only
  allowed when the store holds no party yet; onboarding further partners
  needs your own code (an admin action that calls `AllowTokenA`).
- **Secrets at rest.** Credentials tokens (B and C) are stored in clear in
  the store: protect the database and its backups accordingly.
- **Pushes.** Location, session and CDR updates to partners go through an
  in-memory outbox drained by one thread. A failed push is counted
  (`PushesFailed`, `LastPushError`) and logged, not retried; the outbox
  is not persisted, so pushes still queued at shutdown are lost.
  Partners can always pull the lists to catch up.
- **Capacity.** Measured with amalgame-ev-ocpi's load test
  ([docs/load.md](https://github.com/amalgame-lang/amalgame-ev-ocpi/blob/main/docs/load.md),
  a shared laptop, in-memory store): one CPO process served 78 requests/s
  (Locations / Sessions / CDRs pages of 100, Token PUTs) to one eMSP, and
  about 30/s in all when 10 or 50 eMSPs pulled at once, the garbage
  collector being the limit; a 15-minute run delivered 107 EVSE status
  pushes/s with no failure and flat memory. Ask partners to stagger their
  full syncs.
- **Commands.** The `timeout` returned to the eMSP is
  `CommandTimeoutSec` (30 s by default); it is only announced: a command
  the application never completes stays pending.

## 10. Upgrades

1. Read the CHANGELOG of each package you upgrade (and of amc).
2. Update the dependencies in your project (`amc package update
   <name>@<tag>`, or `amc package add` with the new tag), commit
   `amalgame.toml` and `amalgame.lock`.
3. Rebuild the binary from scratch with the amc that will be used from
   now on.
4. Test it against your own scenarios (`StationSim`, `loadgen.py`) before
   deploying.
5. Install the new binary and `systemctl restart csms`. The graceful
   shutdown closes the stations with 1001 and they reconnect to the new
   process; there is no hot upgrade.

**Changing the amc version.** `amc package add` precompiles packages into
`<package dir>/build/<os>-<arch>/` (under `~/.amalgame/packages`). From
amc 0.9.6 on, that cache is stamped with the amc version
(`build/<os>-<arch>/amc-version`) and a different amc does not use it: the
package is compiled again. amc 0.9.5 and earlier do not check the stamp:
when you go back to such a version, or if in doubt, delete the `build/`
directories of the packages (or reinstall them) so that no object built
by another compiler is linked.

Database: apply your schema migrations before starting the new binary
(section 5); the examples only create missing tables.
