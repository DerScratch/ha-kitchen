#!/usr/bin/env bash
# Start the image, save a note, replace the container as an update does, and
# check that the note is still there. Usage: smoke_test.sh IMAGE
set -euo pipefail

image="$1"
name="kitchen-smoke-test"
volume="${name}-data"

cleanup() {
  docker logs "${name}" 2>&1 || true
  docker rm -f "${name}" >/dev/null 2>&1 || true
  docker volume rm "${volume}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

start() {
  docker run -d --name "${name}" -v "${volume}:/data" \
    -e KITCHEN_ALLOWED_CLIENT=127.0.0.1 -e KITCHEN_VERSION="$1" "${image}" >/dev/null
  for _ in {1..30}; do
    if [[ "$(request health 2>/dev/null)" == *"\"$1\""* ]]; then return; fi
    sleep 1
  done
  echo "Version $1 did not start"
  exit 1
}

request() {
  docker exec "${name}" python3 -c '
import sys, urllib.request
path, data = sys.argv[1], sys.argv[2].encode() or None
print(urllib.request.urlopen(f"http://127.0.0.1:8099/{path}", data).read().decode())
' "$1" "${2:-}"
}

start 0.0.1
request note "note=survives-updates" >/dev/null
docker stop "${name}" >/dev/null
docker rm "${name}" >/dev/null

start 0.0.2
page="$(request "")"
for expected in survives-updates "<span>0.0.1</span>" "<span>0.0.2</span>"; do
  grep -qF "${expected}" <<< "${page}" || { echo "Missing: ${expected}"; exit 1; }
done
echo "Data survived the update"
