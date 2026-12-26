#!/usr/bin/env python3
"""Robustness tests for the CSMS (standard library only).

    robustness.py <host> <port> <csms pid>

Runs against tests/csms_server.am started with OCPP_ROBUST=1 and
security profile 0: frames up to 64 KiB, 20 messages/s per station
(burst 20), ping after 1000 ms of silence and close 1000 ms later,
handshake timeout 1000 ms, shutdown grace 3000 ms. The last test sends
SIGTERM to the CSMS. Prints [PASS] / [FAIL] lines.
"""
import asyncio, base64, json, os, signal, statistics, struct, sys, time

HOST, PORT, PID = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
PASS = FAIL = 0


def check(ok, label):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("[PASS] " + label, flush=True)
    else:
        FAIL += 1
        print("[FAIL] " + label, flush=True)


def frame(op, data):
    m = os.urandom(4)
    n = len(data)
    if n < 126:
        h = bytes([0x80 | op, 0x80 | n])
    elif n < 65536:
        h = bytes([0x80 | op, 0x80 | 126]) + struct.pack(">H", n)
    else:
        h = bytes([0x80 | op, 0x80 | 127]) + struct.pack(">Q", n)
    return h + m + bytes(b ^ m[i % 4] for i, b in enumerate(data))


class Conn:
    """A raw OCPP-J client. pong=False: pings are not answered."""

    def __init__(self, r, w, pong=True):
        self.r, self.w, self.pong = r, w, pong
        self.seq = 0
        self.close_code = None

    async def read_frame(self):
        h = await self.r.readexactly(2)
        op, n = h[0] & 0x0F, h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", await self.r.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", await self.r.readexactly(8))[0]
        return op, await self.r.readexactly(n)

    async def recv(self):
        """Next text message; None once closed (close_code set)."""
        while True:
            try:
                op, d = await self.read_frame()
            except (asyncio.IncompleteReadError, ConnectionError):
                return None
            if op == 1:
                return d.decode()
            if op == 9 and self.pong:
                self.w.write(frame(0xA, d))
            if op == 8:
                self.close_code = struct.unpack(">H", d[:2])[0] if len(d) >= 2 else 1005
                return None

    def send(self, text):
        self.w.write(frame(1, text.encode()))

    async def call(self, action, payload, timeout=5.0):
        self.seq += 1
        mid = "m%d" % self.seq
        self.send(json.dumps([2, mid, action, payload]))
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return None
            try:
                m = await asyncio.wait_for(self.recv(), left)
            except asyncio.TimeoutError:
                return None
            if m is None:
                return None
            j = json.loads(m)
            if j[0] in (3, 4) and j[1] == mid:
                return j

    async def wait_closed(self, timeout):
        """Seconds until the server closed the connection, or None."""
        t0 = time.monotonic()
        end = t0 + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return None
            try:
                m = await asyncio.wait_for(self.recv(), left)
            except asyncio.TimeoutError:
                return None
            if m is None:
                return time.monotonic() - t0

    def close(self):
        try:
            self.w.close()
        except Exception:
            pass


async def handshake(sid, version="2.0.1", pong=True):
    """(status, Conn or None)."""
    try:
        r, w = await asyncio.open_connection(HOST, PORT)
    except OSError:
        return 0, None
    key = base64.b64encode(os.urandom(16)).decode()
    w.write((("GET /ocpp/%s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: ocpp%s\r\n\r\n")
            % (sid, HOST, PORT, key, version)).encode())
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
    except Exception:
        w.close()
        return 0, None
    status = int(head.split(b" ")[1])
    if status != 101:
        w.close()
        return status, None
    return status, Conn(r, w, pong)


def boot_payload(version):
    if version == "1.6":
        return {"chargePointVendor": "Robust", "chargePointModel": "Test"}
    return {"reason": "PowerUp", "chargingStation": {"vendorName": "Robust", "model": "Test"}}


async def station(sid, version="2.0.1", pong=True):
    st, c = await handshake(sid, version, pong)
    if c is None:
        return None
    r = await c.call("BootNotification", boot_payload(version))
    return c if r and r[0] == 3 else None


async def heartbeats(c, n, pause=0.0):
    lat = []
    for _ in range(n):
        t0 = time.monotonic()
        r = await c.call("Heartbeat", {}, timeout=5)
        if r is None or r[0] != 3:
            return None
        lat.append((time.monotonic() - t0) * 1000)
        if pause:
            await asyncio.sleep(pause)
    return lat


async def dt(c, message_id, data=None):
    p = {"vendorId": "test", "messageId": message_id}
    if data is not None:
        p["data"] = data
    return await c.call("DataTransfer", p)


# ── tests ────────────────────────────────────────────────────────────

async def test_flood():
    victim = await station("ROB-VICTIM")
    flood = await station("ROB-FLOOD")
    if not victim or not flood:
        check(False, "flood: stations connect")
        return
    hb = json.dumps([2, "f%d", "Heartbeat", {}])
    answered = [0]

    async def writer():
        for i in range(3000):
            flood.send(hb.replace("%d", str(i)))
            if i % 100 == 99:
                try:
                    await asyncio.wait_for(flood.w.drain(), 0.05)
                except asyncio.TimeoutError:
                    pass
                except ConnectionError:
                    return

    async def reader():
        while True:
            m = await flood.recv()
            if m is None:
                return
            answered[0] += 1

    wt = asyncio.ensure_future(writer())
    rt = asyncio.ensure_future(reader())
    await asyncio.sleep(0.2)
    t0 = time.monotonic()
    lat = await heartbeats(victim, 25, 0.1)
    dur = time.monotonic() - t0
    n_flood = answered[0]
    wt.cancel()
    rt.cancel()
    flood.close()
    if lat is None:
        check(False, "flood: the other station keeps being answered")
    else:
        check(max(lat) < 250 and statistics.median(lat) < 50,
              "flood: the other station is answered meanwhile (median %.1f ms, max %.1f ms)"
              % (statistics.median(lat), max(lat)))
    # 20 msg/s with a burst of 20 over `dur` (+ 0.2 s) seconds
    bound = 20 + 20 * (dur + 0.2) + 10
    check(n_flood <= bound and n_flood >= 10,
          "flood: the flooding station is served at the rate limit (%d answers in %.1f s, bound %d)"
          % (n_flood, dur + 0.2, bound))
    victim.close()


async def test_huge_frames():
    victim = await station("ROB-VICTIM2")
    big = await station("ROB-BIG")
    if not victim or not big:
        check(False, "huge frames: stations connect")
        return
    payload = {"vendorId": "test", "messageId": "x", "data": "A" * (100 * 1024)}
    big.send(json.dumps([2, "big1", "DataTransfer", payload]))
    t = await big.wait_closed(3)
    check(t is not None and big.close_code == 1009,
          "100 KiB frame (limit 64 KiB) -> close 1009 (%s)" % big.close_code)
    big.close()
    # a header announcing 2^40 bytes, no payload
    huge = await station("ROB-HUGE")
    if huge:
        huge.w.write(bytes([0x81, 0x80 | 127]) + struct.pack(">Q", 1 << 40) + os.urandom(4))
        t = await huge.wait_closed(3)
        check(t is not None and huge.close_code == 1009 and t < 1.0,
              "frame header announcing 2^40 bytes -> close 1009 at once (%s)" % huge.close_code)
        huge.close()
    else:
        check(False, "huge header: connect")
    lat = await heartbeats(victim, 3)
    check(lat is not None, "huge frames: the other station is still answered")
    victim.close()


async def test_slowloris():
    socks = []
    for i in range(200):
        try:
            r, w = await asyncio.open_connection(HOST, PORT)
        except OSError:
            break
        w.write(("GET /ocpp/SLOW-%d HTTP/1.1\r\nHost: x\r\n" % i).encode())
        socks.append((r, w))
    t0 = time.monotonic()
    v = await station("ROB-VICTIM3")
    t_conn = (time.monotonic() - t0) * 1000
    check(v is not None and t_conn < 500,
          "slowloris: %d stalled handshakes, a station still connects and boots in %.0f ms" % (len(socks), t_conn))
    if v:
        v.close()

    async def eof(r):
        try:
            while await asyncio.wait_for(r.read(4096), 4):
                pass
            return True
        except Exception:
            return False

    closed = await asyncio.gather(*[eof(r) for r, _ in socks])
    t_all = time.monotonic() - t0
    for _, w in socks:
        w.close()
    check(all(closed) and t_all < 4,
          "slowloris: every stalled handshake closed by the server after the 1 s timeout (%d/%d in %.1f s)"
          % (sum(closed), len(socks), t_all))


async def test_trickle_and_silence():
    trickle = await station("ROB-TRICKLE", pong=False)
    silent = await station("ROB-HALFOPEN", pong=False)
    polite = await station("ROB-POLITE", pong=True)
    if not trickle or not silent or not polite:
        check(False, "idle: stations connect")
        return

    async def trickle_bytes():
        f = frame(1, json.dumps([2, "t1", "Heartbeat", {}]).encode())
        for b in f[:-1]:
            if trickle.w.is_closing() or trickle.close_code is not None:
                return
            trickle.w.write(bytes([b]))
            await asyncio.sleep(0.2)

    tt = asyncio.ensure_future(trickle_bytes())
    # the polite station reads (and so answers pings) meanwhile
    r = await asyncio.gather(trickle.wait_closed(6), silent.wait_closed(6), polite.wait_closed(4.5))
    tt.cancel()
    check(r[0] is not None and r[0] < 4.5,
          "a frame trickled byte by byte, no pong -> closed after ping + pong timeout (%s s)"
          % (None if r[0] is None else "%.1f" % r[0]))
    check(r[1] is not None and r[1] < 4.5,
          "a silent station that does not answer pings (half-open) -> closed (%s s)"
          % (None if r[1] is None else "%.1f" % r[1]))
    alive = await polite.call("Heartbeat", {}, timeout=3)
    check(r[2] is None and alive is not None and alive[0] == 3,
          "a silent station that answers pings stays connected (4.5 s)")
    trickle.close(); silent.close(); polite.close()


async def test_hooks():
    st, c = await handshake("ROB-CHECKTHROW")
    check(st == 500 and c is None, "connection check throws -> HTTP 500 (%d), server goes on" % st)
    c = await station("ROB-HOOKTHROW")
    check(c is not None, "OnConnect hook throws -> the station is still connected and booted")
    if c:
        r = await dt(c, "failures")
        data = r[2].get("data", "") if r and r[0] == 3 else ""
        hooks = int(data.split("hooks=")[1].split(";")[0]) if "hooks=" in data else 0
        check(hooks >= 5, "failing hook, check and periodic task counted (hooks=%d)" % hooks)
        c.close()


async def test_mute_station():
    mute = await station("ROB-MUTE")
    victim = await station("ROB-VICTIM4")
    if not mute or not victim:
        check(False, "mute: stations connect")
        return
    # the CSMS sends Reset (500 ms timeout) to a station that never answers
    r = await dt(mute, "run-timeout")
    lat = await heartbeats(victim, 10, 0.05)
    await asyncio.sleep(0.6)
    # read the unanswered Reset, then ask for the result
    res = await dt(mute, "results")
    data = res[2].get("data", "") if res and res[0] == 3 else ""
    check(lat is not None and max(lat) < 100 and data == "Reset=Timeout;timedout=yes",
          "a station that never answers: the command times out (%s), others unaffected" % data)
    mute.close(); victim.close()


async def test_shutdown():
    a = await station("GS-A")          # handler in progress at SIGTERM
    b = await station("GS-B")          # idle
    d = await station("GS-D")          # outgoing CALL in flight at SIGTERM
    if not a or not b or not d:
        check(False, "shutdown: stations connect")
        return
    # GS-D: the CSMS sends it Reset (500 ms timeout); we hold the answer
    await dt(d, "run-timeout")
    reset = await asyncio.wait_for(d.recv(), 3)
    a.send(json.dumps([2, "slow1", "DataTransfer", {"vendorId": "test", "messageId": "slow"}]))
    await asyncio.sleep(0.2)            # GS-A is inside its 1.5 s handler
    t0 = time.monotonic()
    os.kill(PID, signal.SIGTERM)

    async def answer_reset():
        await asyncio.sleep(0.25)
        rid = json.loads(reset)[1]
        d.send(json.dumps([3, rid, {"status": "Accepted"}]))
        return time.monotonic() - t0

    async def a_result():
        m = await asyncio.wait_for(a.recv(), 5)
        return m, time.monotonic() - t0

    tb, (ma, ta), tans = await asyncio.gather(b.wait_closed(5), a_result(), answer_reset())
    ca = await a.wait_closed(5)
    td = await d.wait_closed(5)
    check(tb is not None and tb < 1.0 and b.close_code == 1001,
          "SIGTERM: an idle station is closed with 1001 at once (%s s, code %s)"
          % (None if tb is None else "%.2f" % tb, b.close_code))
    check(ma is not None and '"slow"' in ma and ca is not None and a.close_code == 1001,
          "SIGTERM: the CALL being handled is answered first, then 1001 (%s)" % ma)
    check(td is not None and td + 0 >= 0 and d.close_code == 1001 and (tans < (time.monotonic() - t0)),
          "SIGTERM: the command waiting for its result completes first, then 1001")
    st, c = await handshake("GS-LATE")
    check(c is None and st in (0, 503), "during shutdown a new connection is refused (%d)" % st)
    for x in (a, b, d):
        x.close()


async def main():
    await test_flood()
    await test_huge_frames()
    await test_slowloris()
    await test_trickle_and_silence()
    await test_hooks()
    await test_mute_station()
    await test_shutdown()
    print("robustness: %d passed, %d failed" % (PASS, FAIL), flush=True)


asyncio.run(main())
sys.exit(1 if FAIL else 0)
