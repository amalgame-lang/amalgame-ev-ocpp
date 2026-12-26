#!/usr/bin/env python3
"""Load generator: N simulated stations against a CSMS (standard library).

    loadgen.py <host> <port> <stations> <seconds> [period_s] [ramp_per_s]

Each station connects to /ocpp/<prefix>-<n> (versions 1.6 / 2.0.1 / 2.1 in
turn, no authentication: run the CSMS with security profile 0), sends a
BootNotification, then every period_s seconds (default 10, random phase)
a Heartbeat, a StatusNotification or a MeterValues, and measures the time
from sending each CALL to its CALLRESULT. Prints one JSON line of results.
"""
import asyncio, base64, json, os, random, struct, sys, time

HOST, PORT, N, DUR = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
PERIOD = float(sys.argv[5]) if len(sys.argv) > 5 else 10.0
RAMP = float(sys.argv[6]) if len(sys.argv) > 6 else 250.0
# LOADGEN_PREFIX: station ids are <prefix>-<n> (several generators at once)
# LOADGEN_CHURN: if > 0, each station disconnects and reconnects (new
# boot) after about that many seconds, again and again
PREFIX = os.environ.get("LOADGEN_PREFIX", "LOAD")
CHURN = float(os.environ.get("LOADGEN_CHURN", "0"))
VERSIONS = ["1.6", "2.0.1", "2.1"]

lat = []            # seconds, after boot
boot_lat = []
stats = {"connected": 0, "connect_failed": 0, "boot_failed": 0, "errors": 0,
         "timeouts": 0, "dropped": 0, "calls": 0, "reconnects": 0}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def frame(text):
    p = text.encode()
    m = os.urandom(4)
    n = len(p)
    if n < 126:
        h = bytes([0x81, 0x80 | n])
    elif n < 65536:
        h = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
    else:
        h = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
    return h + m + bytes(b ^ m[i % 4] for i, b in enumerate(p))


async def read_msg(r):
    while True:
        h = await r.readexactly(2)
        op, n = h[0] & 0x0F, h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", await r.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", await r.readexactly(8))[0]
        d = await r.readexactly(n)
        if op == 1:
            return d.decode()
        if op == 8:
            raise EOFError


def payload(version, action, k):
    if action == "BootNotification":
        if version == "1.6":
            return {"chargePointVendor": "Load", "chargePointModel": "Gen"}
        return {"reason": "PowerUp", "chargingStation": {"model": "Gen", "vendorName": "Load"}}
    if action == "Heartbeat":
        return {}
    if action == "StatusNotification":
        if version == "1.6":
            return {"connectorId": 1, "errorCode": "NoError", "status": "Available"}
        return {"timestamp": now_iso(), "connectorStatus": "Available", "evseId": 1, "connectorId": 1}
    # MeterValues
    if version == "1.6":
        return {"connectorId": 1, "meterValue": [{"timestamp": now_iso(),
                "sampledValue": [{"value": str(k * 100), "measurand": "Energy.Active.Import.Register", "unit": "Wh"}]}]}
    return {"evseId": 1, "meterValue": [{"timestamp": now_iso(),
            "sampledValue": [{"value": float(k * 100), "measurand": "Energy.Active.Import.Register"}]}]}


async def call(r, w, version, action, k, mid):
    w.write(frame(json.dumps([2, mid, action, payload(version, action, k)])))
    t0 = time.perf_counter()
    try:
        while True:
            msg = await asyncio.wait_for(read_msg(r), 30)
            a = json.loads(msg)
            if a[1] == mid:
                break
    except asyncio.TimeoutError:
        stats["timeouts"] += 1
        return None
    stats["calls"] += 1
    if a[0] != 3:
        stats["errors"] += 1
        return None
    return time.perf_counter() - t0


async def connect(n, version):
    r, w = await asyncio.wait_for(asyncio.open_connection(HOST, PORT), 30)
    key = base64.b64encode(os.urandom(16)).decode()
    w.write((f"GET /ocpp/{PREFIX}-{n} HTTP/1.1\r\nHost: {HOST}\r\nUpgrade: websocket\r\n"
             f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
             f"Sec-WebSocket-Protocol: ocpp{version}\r\n\r\n").encode())
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 30)
    if not head.startswith(b"HTTP/1.1 101"):
        w.close()
        raise OSError(head[:40])
    return r, w


async def station(n, t_end):
    version = VERSIONS[n % 3]
    first = True
    k = 0
    while time.monotonic() < t_end:
        try:
            r, w = await connect(n, version)
        except Exception:
            stats["connect_failed"] += 1
            return
        if first:
            stats["connected"] += 1
        else:
            stats["reconnects"] += 1
        session_end = t_end
        if CHURN > 0:
            session_end = min(t_end, time.monotonic() + CHURN * (0.5 + random.random()))
        try:
            d = await call(r, w, version, "BootNotification", 0, f"b{n}-{k}")
            if d is None:
                stats["boot_failed"] += 1
                w.close()
                return
            boot_lat.append(d)
            if first:
                await asyncio.sleep(random.random() * PERIOD)
            first = False
            actions = ["Heartbeat", "MeterValues", "StatusNotification", "MeterValues"]
            while time.monotonic() < session_end:
                k += 1
                d = await call(r, w, version, actions[k % 4], k, f"m{n}-{k}")
                if d is not None:
                    lat.append(d)
                await asyncio.sleep(PERIOD)
            w.close()
        except (EOFError, ConnectionError, asyncio.IncompleteReadError, OSError):
            stats["dropped"] += 1
            return


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(len(xs) * p))] * 1000, 2)


async def main():
    t0 = time.monotonic()
    t_end = t0 + DUR
    tasks = []
    for n in range(N):
        tasks.append(asyncio.create_task(station(n, t_end)))
        if (n + 1) % 50 == 0:
            await asyncio.sleep(50 / RAMP)
    ramp_s = time.monotonic() - t0
    await asyncio.gather(*tasks)
    out = dict(stats)
    out.update({"stations": N, "seconds": DUR, "period_s": PERIOD, "ramp_s": round(ramp_s, 1),
                "boot_p50_ms": pct(boot_lat, .5), "boot_p99_ms": pct(boot_lat, .99),
                "p50_ms": pct(lat, .5), "p95_ms": pct(lat, .95), "p99_ms": pct(lat, .99),
                "max_ms": pct(lat, 1.0), "msgs_per_s": round(len(lat) / max(1, DUR - ramp_s), 1)})
    print(json.dumps(out))

asyncio.run(main())
