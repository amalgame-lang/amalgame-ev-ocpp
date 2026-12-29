"""SIGTERM stops a CSMS + HTTP server process (tests/combined_server.am).

    python3 combined_test.py <combined_server binary> <ocpp port> <http port>

For each start order: start the process, connect a station, SIGTERM;
the station must get Close 1001, the process must exit (code 0) within
5 s and both ports must be closed.
"""
import base64, os, signal, socket, struct, subprocess, sys, time

BIN, OCPP, HTTP = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
PASS = FAIL = 0


def check(ok, what):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("[PASS] " + what)
    else:
        FAIL += 1
        print("[FAIL] " + what)


def port_open(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def wait_open(port, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if port_open(port):
            return True
        time.sleep(0.05)
    return False


def station(port, sid):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET /ocpp/%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n"
               "Sec-WebSocket-Protocol: ocpp1.6\r\n\r\n" % (sid, port, key)).encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = s.recv(4096)
        if not chunk:
            break
        head += chunk
    return s, head.split(b"\r\n", 1)[0]


def close_code(s, secs):
    """Read frames until a Close; its code, or None."""
    s.settimeout(secs)
    buf = b""
    try:
        while True:
            while len(buf) < 2:
                chunk = s.recv(4096)
                if not chunk:
                    return None
                buf += chunk
            op, ln = buf[0] & 0x0F, buf[1] & 0x7F
            hl = 2 + (2 if ln == 126 else 8 if ln == 127 else 0)
            while len(buf) < hl:
                buf += s.recv(4096)
            if ln == 126:
                ln = struct.unpack(">H", buf[2:4])[0]
            elif ln == 127:
                ln = struct.unpack(">Q", buf[2:10])[0]
            while len(buf) < hl + ln:
                chunk = s.recv(4096)
                if not chunk:
                    return None
                buf += chunk
            payload, buf = buf[hl:hl + ln], buf[hl + ln:]
            if op == 8:
                return struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 1005
    except OSError:
        return None


for order in ("http-first", "csms-first"):
    p = subprocess.Popen([BIN, str(OCPP), str(HTTP), order], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    up = wait_open(OCPP) and wait_open(HTTP)
    check(up, "%s: OCPP and HTTP ports open" % order)
    st, status = station(OCPP, "CP-" + order) if up else (None, b"")
    check(b" 101 " in status, "%s: station connected" % order)
    time.sleep(0.3)
    t0 = time.time()
    p.send_signal(signal.SIGTERM)
    code = close_code(st, 5) if st else None
    check(code == 1001, "%s: SIGTERM -> the station gets Close 1001 (got %s)" % (order, code))
    if st:
        st.close()
    try:
        rc = p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        rc = None
    took = time.time() - t0
    check(rc == 0, "%s: the process exits by itself within 5 s of SIGTERM (exit %s, %.1f s)" % (order, rc, took))
    check(not port_open(OCPP) and not port_open(HTTP), "%s: OCPP and HTTP ports closed" % order)
    if rc is None:
        p.kill()
        p.wait()
    out = p.stdout.read().decode(errors="replace")
    check("combined stopped" in out, "%s: SchedulerRun returned" % order)
    if FAIL:
        print(out[-2000:])

print("combined_test: PASS %d FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
