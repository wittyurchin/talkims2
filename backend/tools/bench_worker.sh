#!/usr/bin/env bash
# Run the agent worker with one barge-in configuration for tools/bargein_bench.py.
# Usage: tools/bench_worker.sh <label> [ENV=VALUE ...]
# Stops any worker started by this script, then starts a new one in the background with
# diagnostics on and LiveKit Cloud recording off (benchmark sessions are synthetic).
set -euo pipefail
cd "$(dirname "$0")/.."
label="$1"; shift
mkdir -p .cache/bargein
if [[ -f .cache/bargein/worker.pid ]]; then
  kill "$(cat .cache/bargein/worker.pid)" 2>/dev/null || true
  sleep 3
fi
env TALKIMS_BARGEIN_DIAGNOSTICS=true TALKIMS_SESSION_RECORDING=false "$@" \
  uv run python -m talkims.agent_worker start > ".cache/bargein/worker-${label}.log" 2>&1 &
echo $! > .cache/bargein/worker.pid
for _ in $(seq 1 40); do
  grep -q '"registered worker"' ".cache/bargein/worker-${label}.log" 2>/dev/null && { echo "worker ready ($label)"; exit 0; }
  sleep 0.5
done
echo "worker did not register; see .cache/bargein/worker-${label}.log" >&2
exit 1
