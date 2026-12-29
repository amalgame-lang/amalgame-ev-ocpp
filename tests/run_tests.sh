#!/bin/bash
# amalgame-ev-ocpp — test runner. Exits non-zero on any failure.
#
#   tests/run_tests.sh [amc]
#
# Needs amc 0.9.5+, openssl (throwaway certificates), Linux (the CSMS
# serves on fibers). Dependencies come from sibling checkouts
# (../amalgame-net-http, ../amalgame-net-websocket, ../amalgame-async,
# ../amalgame-tls, ../amalgame-crypto) or from ~/.amalgame/packages.
# Ports: OCPP_TEST_PORT (default 18310) and the five next ones.
set -u

if [ $# -ge 1 ]; then AMC="$1"
elif [ -n "${AMC:-}" ]; then :
elif command -v amc >/dev/null 2>&1; then AMC="$(command -v amc)"
else echo "ERROR: amc not found." >&2; exit 2
fi
AMC="$(cd "$(dirname "$AMC")" && pwd)/$(basename "$AMC")"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PKG_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_DIR="$(mktemp -d -t ocpp-tests-XXXXXX)"
PIDS=""
cleanup() { for p in $PIDS; do kill "$p" 2>/dev/null; done; rm -rf "$BUILD_DIR"; }
trap cleanup EXIT

GREEN='\033[0;32m'; RED='\033[0;31m'; NC='\033[0m'
PASS=0; FAIL=0

echo "amalgame-ev-ocpp tests — $("$AMC" --version 2>&1 | head -1)"

find_pkg() {
    local name="$1"
    if [ -f "$PKG_ROOT/../$name/amalgame.toml" ]; then (cd "$PKG_ROOT/../$name" && pwd); return; fi
    local d
    d="$(ls -d "$HOME/.amalgame/packages/github.com/amalgame-lang/$name"/v*/ 2>/dev/null | sort -V | tail -1)"
    [ -n "$d" ] && (cd "$d" && pwd)
}
pkg_version() { sed -n 's/^version *= *"\(.*\)"/\1/p' "$1/amalgame.toml" | head -1; }

# ── project with a package cache pointing at this checkout + deps ──
PROJ="$BUILD_DIR/proj"; CACHE="$BUILD_DIR/cache/github.com/amalgame-lang"
mkdir -p "$PROJ" "$CACHE"
{ echo '[package]'; echo 'name = "ocpp-tests"'; echo 'version = "0.0.1"'; echo; echo '[dependencies]'; } > "$PROJ/amalgame.toml"
: > "$PROJ/amalgame.lock"
add_pkg() {
    local name="$1" dir="$2" tag
    tag="v$(pkg_version "$dir")"
    mkdir -p "$CACHE/$name"
    ln -sfn "$dir" "$CACHE/$name/${tag}_deadbeef"
    printf '[[package]]\nname = "%s"\ngit  = "github.com/amalgame-lang/%s"\ntag  = "%s"\nrev  = "deadbeefcafebabe0000000000000000000000ab"\n\n' \
        "$name" "$name" "$tag" >> "$PROJ/amalgame.lock"
    printf '%s = { git = "github.com/amalgame-lang/%s", tag = "%s" }\n' "$name" "$name" "$tag" >> "$PROJ/amalgame.toml"
    echo "  $name $tag  $dir"
}
add_pkg amalgame-ev-ocpp "$PKG_ROOT"
for dep in amalgame-net-http amalgame-net-websocket amalgame-async amalgame-tls amalgame-crypto; do
    d="$(find_pkg "$dep")"
    if [ -z "$d" ]; then echo "ERROR: $dep not found (sibling checkout or ~/.amalgame/packages)" >&2; exit 2; fi
    add_pkg "$dep" "$d"
done
export AMALGAME_PACKAGES_DIR="$BUILD_DIR/cache"

build() {   # build <name> [source dir]
    cp "${2:-$SCRIPT_DIR}/$1.am" "$PROJ/"
    (cd "$PROJ" && "$AMC" build "$1.am" -o "$1" > "$1.log" 2>&1)
    if [ ! -x "$PROJ/$1" ]; then
        echo -e "${RED}FAIL${NC} build $1"; grep -v warning "$PROJ/$1.log" | grep -A5 error | head -30
        exit 1
    fi
}

tally() {   # tally <output>
    echo "$1" | grep -E '^\[(PASS|FAIL)\]' | sed -e "s/^\[PASS\]/  $(printf "$GREEN")PASS$(printf "$NC")/" -e "s/^\[FAIL\]/  $(printf "$RED")FAIL$(printf "$NC")/"
    PASS=$((PASS + $(echo "$1" | grep -c '^\[PASS\]')))
    FAIL=$((FAIL + $(echo "$1" | grep -c '^\[FAIL\]')))
}

# optional: the example CSMS needs amalgame-database-postgresql
PG_DIR="$(find_pkg amalgame-database-postgresql)"
[ -n "$PG_DIR" ] && add_pkg amalgame-database-postgresql "$PG_DIR"

echo; echo "── unit: frames, validation, typed messages ──"
build unit_test
tally "$("$PROJ/unit_test" 2>&1)"

echo; echo "── CSMS + station simulator, 1.6 / 2.0.1 / 2.1 ──"
build csms_server
build client_test
CERTS="$BUILD_DIR/certs"; mkdir -p "$CERTS"
(
    cd "$CERTS"
    openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 2 -subj "/CN=ocpp-test-ca"
    openssl req -newkey rsa:2048 -nodes -keyout srv.key -out srv.csr -subj "/CN=localhost"
    printf 'subjectAltName=DNS:localhost\n' > srv.ext
    openssl x509 -req -in srv.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out srv.pem -days 2 -extfile srv.ext
    for cn in CP-TLS3 other; do
        openssl req -newkey rsa:2048 -nodes -keyout "$cn.key" -out "$cn.csr" -subj "/CN=$cn"
        openssl x509 -req -in "$cn.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -out "$cn.pem" -days 2
    done
) > "$BUILD_DIR/certs.log" 2>&1
P1="${OCPP_TEST_PORT:-18310}"; P2=$((P1 + 1)); P3=$((P1 + 2))
"$PROJ/csms_server" "$P1" 1 > "$BUILD_DIR/csms1.log" 2>&1 & PIDS="$PIDS $!"
"$PROJ/csms_server" "$P2" 2 "$CERTS/srv.pem" "$CERTS/srv.key" > "$BUILD_DIR/csms2.log" 2>&1 & PIDS="$PIDS $!"
"$PROJ/csms_server" "$P3" 3 "$CERTS/srv.pem" "$CERTS/srv.key" "$CERTS/ca.pem" > "$BUILD_DIR/csms3.log" 2>&1 & PIDS="$PIDS $!"
for port in $P1 $P2 $P3; do
    for _ in $(seq 1 50); do (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null && break; sleep 0.1; done
done
OUT="$(timeout 300 "$PROJ/client_test" "$P1" "$P2" "$P3" "$CERTS" 2>&1)"
RC=$?
tally "$OUT"
echo "$OUT" | grep -E '^client_test:' || { echo -e "${RED}FAIL${NC} client_test did not finish (exit $RC)"; echo "$OUT" | tail -3; tail -n 5 "$BUILD_DIR"/csms*.log; FAIL=$((FAIL + 1)); }
for f in csms1 csms2 csms3; do
    if grep -qiE "segmentation|abort|unhandled" "$BUILD_DIR/$f.log"; then
        echo -e "${RED}FAIL${NC} $f crashed:"; tail -5 "$BUILD_DIR/$f.log"; FAIL=$((FAIL + 1))
    fi
done

echo; echo "── robustness: flood, huge frames, slowloris, ping, hooks, shutdown ──"
P4=$((P1 + 3))
OCPP_ROBUST=1 OCPP_TEST_LOG=1 "$PROJ/csms_server" "$P4" 0 > "$BUILD_DIR/csms4.log" 2>&1 &
RPID=$!
for _ in $(seq 1 50); do (exec 3<>"/dev/tcp/127.0.0.1/$P4") 2>/dev/null && break; sleep 0.1; done
if command -v python3 >/dev/null 2>&1; then
    OUT="$(ulimit -n 4096 2>/dev/null; timeout 120 python3 -I "$SCRIPT_DIR/robustness.py" 127.0.0.1 "$P4" "$RPID" 2>&1)"
    tally "$OUT"
    echo "$OUT" | grep -E '^robustness:' || { echo -e "${RED}FAIL${NC} robustness.py did not finish"; echo "$OUT" | tail -5; FAIL=$((FAIL + 1)); }
    # the last test sent SIGTERM: the server must stop by itself, cleanly
    for _ in $(seq 1 80); do kill -0 "$RPID" 2>/dev/null || break; sleep 0.1; done
    if kill -0 "$RPID" 2>/dev/null; then
        echo -e "  ${RED}FAIL${NC} the CSMS did not stop after SIGTERM"; FAIL=$((FAIL + 1)); kill -9 "$RPID"
    else
        wait "$RPID"; RRC=$?
        if [ "$RRC" -eq 0 ] && grep -q "csms stopped rc=0" "$BUILD_DIR/csms4.log"; then
            echo -e "  ${GREEN}PASS${NC} the CSMS stopped by itself after the graceful shutdown (exit 0)"; PASS=$((PASS + 1))
        else
            echo -e "  ${RED}FAIL${NC} the CSMS exit after SIGTERM: $RRC"; tail -5 "$BUILD_DIR/csms4.log"; FAIL=$((FAIL + 1))
        fi
    fi
    if grep -qiE "segmentation|abort|unhandled" "$BUILD_DIR/csms4.log"; then
        echo -e "${RED}FAIL${NC} csms4 crashed:"; tail -5 "$BUILD_DIR/csms4.log"; FAIL=$((FAIL + 1))
    fi
else
    echo -e "  ${RED}FAIL${NC} python3 not found (needed by tests/robustness.py)"; FAIL=$((FAIL + 1)); kill "$RPID"
fi

echo; echo "── CSMS + HTTP server in one process: SIGTERM stops both ──"
P5=$((P1 + 4)); P6=$((P1 + 5))
build combined_server
if command -v python3 >/dev/null 2>&1; then
    OUT="$(timeout 120 python3 -I "$SCRIPT_DIR/combined_test.py" "$PROJ/combined_server" "$P5" "$P6" 2>&1)"
    tally "$OUT"
    echo "$OUT" | grep -E '^combined_test:' || { echo -e "${RED}FAIL${NC} combined_test.py did not finish"; echo "$OUT" | tail -5; FAIL=$((FAIL + 1)); }
else
    echo -e "  ${RED}FAIL${NC} python3 not found (needed by tests/combined_test.py)"; FAIL=$((FAIL + 1))
fi

echo; echo "── examples build ──"
for ex in minimal/minimal csms/station; do
    build "$(basename $ex)" "$PKG_ROOT/examples/$(dirname $ex)" && { echo -e "  ${GREEN}PASS${NC} examples/$ex builds"; PASS=$((PASS + 1)); }
done
if [ -n "$PG_DIR" ]; then
    build csms "$PKG_ROOT/examples/csms" && { echo -e "  ${GREEN}PASS${NC} examples/csms/csms builds"; PASS=$((PASS + 1)); }
else
    echo "  examples/csms/csms not built (amalgame-database-postgresql not found)"
fi

echo
echo "PASS: $PASS  FAIL: $FAIL"
[ "$FAIL" -eq 0 ] && [ "$PASS" -gt 0 ]
