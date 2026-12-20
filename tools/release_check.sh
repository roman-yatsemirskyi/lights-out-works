#!/usr/bin/env bash
# Release check used by the checker seat: build the service from a clean copy
# and start it with outbound network turned off, then run the test suite.
# Usage: tools/release_check.sh <path-to-service> [test command inside container]
set -euo pipefail
SRC="${1:?path to the service}"
TEST_CMD="${2:-}"
ENGINE="$(command -v docker || command -v podman || true)"
[ -n "$ENGINE" ] || { echo "release_check: docker or podman is required" >&2; exit 2; }
TAG="factory-release-check:$(date +%s)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git -C "$SRC" archive --format=tar HEAD | tar -x -C "$WORK"
"$ENGINE" build -t "$TAG" "$WORK"
CID="$("$ENGINE" run -d --network none "$TAG")"
trap '"$ENGINE" rm -f "$CID" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
sleep 5
if [ "$("$ENGINE" inspect -f '{{.State.Running}}' "$CID")" != "true" ]; then
  echo "release_check: FAIL, the service did not stay up" >&2
  "$ENGINE" logs "$CID" | tail -40 >&2
  exit 1
fi
if [ -n "$TEST_CMD" ]; then
  "$ENGINE" exec "$CID" sh -c "$TEST_CMD"
fi
echo "release_check: PASS (built from a clean copy, started with --network none)"
