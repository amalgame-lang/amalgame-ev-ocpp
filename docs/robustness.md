# Robustness (v0.2.1)

What the CSMS does when code fails or a station misbehaves, what it cannot
contain, and how it was measured.

## Failures in your code

Every piece of user code runs *guarded*: action handlers and the fallback,
`OnConnect` / `OnDisconnect`, the station and password checks of the
acceptor, `Every` tasks, `CallAsync` callbacks and the log closure.

| Failure | Result |
|---|---|
| `throw` (string or object) in a handler | CALLERROR `InternalError` ("internal error while handling X"), counted in `HandlerFailures`, logged; the station stays connected |
| null object access (SIGSEGV), integer division by zero (SIGFPE), SIGBUS in a handler | same: the fault is turned into a failure of that call |
| failure in a hook, task or callback | logged, counted in `CallbackFailures` / `LastFailure`; a task keeps running at its next tick |
| failure in the station / password check | the upgrade is refused with HTTP 500 |
| failure in the station loop itself | that station is closed with 1011; the others are not affected |

How: amc 0.9.5 keeps one exception context (`_am_ex`) per compiled unit,
not per fiber, and each package is a separate unit, so a `try` in this
package does not see a `throw` from your program. `runtime/Amalgame_Ev_Ocpp.h`
registers the context of every unit that includes the header and, while a
guarded call runs, points all of them at a trampoline on its own stack that
returns to the innermost guard of the *current fiber*. Faults are caught by
a SIGSEGV / SIGFPE / SIGBUS handler on an alternate stack that does the
same. Guards nest and are per fiber, so a station parked in a call while
another one fails is not affected (tested with two stations).

### What cannot be contained

- A `try` / `catch` of your own that spans a fiber park (a `Call`, a sleep):
  with amalgame-async up to 0.5.1 the catch can run on the wrong fiber
  (amalgame-async keeps the exception context per compiled unit, not per
  fiber; a local fix exists, not released). Use the guards
  above instead of catching around calls.
- A `throw` from a unit that does not include this package's header (a
  package compiled without it) is caught only if that unit's context is
  registered: in practice, every unit that depends on amalgame-ev-ocpp
  includes it.
- Stack overflow: fiber stacks are 64 KiB with no guard page; deep
  recursion corrupts memory instead of faulting.
- Faults inside the allocator (libgc), OpenSSL or libc while they hold a
  lock: the process may deadlock or abort.
- Non-Linux platforms (no trampoline): a guard catches a throw only while
  no other guarded fiber parks in between.
- A program linked statically against glibc (`-static`) with
  `_FORTIFY_SOURCE`: containment works, but `dlsym` finds no glibc
  `__longjmp_chk` there, so the program's other `longjmp`s lose their check.
- `abort()`, `exit()`, an out-of-memory kill: the process ends.

### `_FORTIFY_SOURCE`

`gcc -O2` defines `_FORTIFY_SOURCE` by default on Ubuntu, Fedora and
others (not on Debian). glibc then compiles every `longjmp` into
`__longjmp_chk`, which aborts with `longjmp causes uninitialized stack
frame` when the target frame is below the stack pointer on another stack:
exactly the jump from a throwing fiber to the trampoline. The throw is
amc's own `_am_throw`, compiled before this package's header in every
unit, so the header cannot rename it. Instead it defines `__longjmp_chk`
in the program (a definition in the program wins over libc's at link
time, whatever the include order): a jump to a catch target the header
arranged, while a guard is active, uses glibc's unchecked `longjmp`; any
other jump goes to glibc's `__longjmp_chk` and keeps its check. Fiber
switches (amalgame-async, `swapcontext`) and the fault path
(`__builtin_longjmp` from the signal handler) were never checked. CI runs
the suite with `-D_FORTIFY_SOURCE=3` as well as without. To leave this
out, define `AMOCPP_NO_LONGJMP_CHK` (containment then needs a build
without `_FORTIFY_SOURCE`).

## Misbehaving stations

| Behaviour | Defence | Default |
|---|---|---|
| Message flood | token bucket per station; past the burst the station's fiber sleeps (backpressure: TCP fills up, its own messages wait), the others keep being served | 50 messages/s, burst 200 (`WithRateLimit`) |
| Huge frame | close 1009 as soon as the header announces it | 256 KiB (`WithMaxMessageBytes`) |
| Slowloris (slow handshake) | handshake deadline | 10 s (`WithHandshakeTimeoutMs`) |
| Silent / half-open connection | ping after silence, close when the pong does not come | ping 60 s, pong 30 s (`WithPing`) |
| Never-answering station | per-call timeout, one outstanding CALL per direction | 30 s |
| Slow reader | write timeout | 10 s (`WithWriteTimeoutMs`) |
| Too many connections | cap | 10 000 (`WithMaxConnections`) |

## Graceful shutdown

SIGTERM / SIGINT (or `Shutdown(graceMs)`): new connections get HTTP 503,
every station gets Close 1001 "server shutting down" once it has no call in
progress (an incoming CALL is answered first, an outgoing command completes
first), then after the grace period (default 10 s, `WithShutdownGraceMs`)
the rest is closed and `Serve()` returns 0. The other net-http servers of
the process (an HTTP API, Mosaic) stop with it (v0.2.2); a second signal
stops at once. A stop requested elsewhere in the process
(`Http1.RequestShutdown()`) also runs this shutdown.

## Threads and cores

The CSMS stays on one thread of fibers. The scheduler of amalgame-async is
a single global, the exception context is not thread-local, and stations,
handlers and maps are not thread-safe. Running the WebSocket sessions on
threads (`WsSessions.ServeThreads`) would need locks on every station and
handler; one process per core (`ServeAsyncWorkers` style) shares nothing,
so a command for a station connected to another process could not reach it.
One core handles about 5 000 messages/s with validation on (see below): to
go further, partition the stations over several CSMS processes behind a
load balancer that routes by station id, with the state in a shared
database.

## Measurements

WSL 2 Debian, 12 cores, 23 GB, amc 0.9.5, amalgame-async 0.5.1, net-http
0.35.0; `tests/csms_server` (profile 0, validation on, default limits),
Python load generators (`tests/load/loadgen.py`) in a private network
namespace. Another agent was compiling and running tests intermittently on
the same machine (load average 0.4–2.1).

| Stations | Period | Generators | Messages/s | Server CPU | RSS | p50 / p95 / p99 / max | Errors |
|---|---|---|---|---|---|---|---|
| 1 000 | 10 s | 1 | 103 | 3.9 % | 233 MB | 0.93 / 1.5 / 2.0 / 56 ms | 0 |
| 5 000 | 10 s | 4 | 573 | 20 % | 943 MB | 0.5 / 2.1 / 49 / 155 ms | 0 |
| 5 000 | 2 s | 4 | 2 842 | 48 % | 951 MB | 2.6 / 149 / 158 / 162 ms | 0 |
| 5 000 | 0.5 s | 8 | ~5 500 | 100 % (one core) | — | 510 ms / — / 6.2 s | 0 |

The last row is saturation (one core); it was a noisy run.

**Endurance:** 30 minutes, 2 000 stations, one message every 5 s each
(400 messages/s), every station reconnecting every 300 s on average
(10 983 reconnections), 731 050 calls: 0 errors, 0 timeouts, 0 drops,
p50 1.0 ms, p95 4.0 ms, p99 52 ms, max 190 ms. RSS by tenth of the run
(MB): 380, 448, 464, 466, 468, 469, 470, 470, 471, 471 — it levels off
(+7 MB over the last 80 %, slowing). The CPU figure of that run is not
reliable (the WSL clock jumped during it).

Robustness tests (`tests/robustness.py`, limits lowered: 64 KiB frames,
20 messages/s burst 20, ping 1 s + 1 s, handshake 1 s, grace 3 s): a
flooding station got 74 answers in 2.7 s while the victim's median stayed
at 0.3–0.8 ms (max 2.4 ms); 100 KiB frame and a 2^40-byte header → 1009;
200 stalled handshakes all closed in 1.0 s while a station booted in 1–2 ms;
trickling and half-open stations closed in 2.0 s, a polite one kept; SIGTERM
closes an idle station with 1001 in 0.3 s, answers the in-flight CALL and
lets the outgoing command complete first, refuses new connections with 503,
exits 0.
