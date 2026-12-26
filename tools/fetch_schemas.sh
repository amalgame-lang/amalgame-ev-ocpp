#!/bin/bash
# Fetch the OCPP-J JSON schemas (1.6, 2.0.1, 2.1) used by tools/gen.py.
#
#   tools/fetch_schemas.sh [destdir]      (default: schemas-src/, git-ignored)
#
# Source: the schema files the Open Charge Alliance publishes with each
# specification, as redistributed (unmodified for 2.0.1 / 2.1, with the
# errata fixes listed in its CHANGELOG for 1.6) by the MIT-licensed
# Python library mobilityhouse/ocpp, pinned to one release and checked
# against a SHA-256 below. See SCHEMAS.md for the licences: the schemas
# themselves are not committed to this repository.
set -euo pipefail

TAG="2.2.0"
URL="https://github.com/mobilityhouse/ocpp/archive/refs/tags/${TAG}.tar.gz"
SHA256="52830b5411b2289804b1f1df421cf48361e7b33ab3c687a49f9e9da8aff85140"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$ROOT/schemas-src}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "fetching $URL"
curl -fsSL -o "$TMP/src.tar.gz" "$URL"
GOT="$(sha256sum "$TMP/src.tar.gz" | cut -d' ' -f1)"
if [ "$GOT" != "$SHA256" ]; then
    echo "SHA-256 mismatch: got $GOT, want $SHA256" >&2
    exit 1
fi
mkdir -p "$TMP/x"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/x"
SRC="$TMP/x/ocpp-${TAG}/ocpp"
rm -rf "$DEST"
mkdir -p "$DEST"
for v in v16 v201 v21; do
    mkdir -p "$DEST/$v"
    cp "$SRC/$v/schemas/"*.json "$DEST/$v/"
done
cp "$TMP/x/ocpp-${TAG}/LICENSE" "$DEST/LICENSE.mobilityhouse-ocpp"
printf 'mobilityhouse/ocpp %s %s\n' "$TAG" "$SHA256" > "$DEST/SOURCE"
echo "schemas in $DEST: $(ls "$DEST/v16" | wc -l) (1.6), $(ls "$DEST/v201" | wc -l) (2.0.1), $(ls "$DEST/v21" | wc -l) (2.1)"
