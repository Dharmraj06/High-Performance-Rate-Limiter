#!/usr/bin/env bash
# Stops the Redis started by dev_up.sh, and only that one.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT=6390
DIR="$PWD/.scratch/redis"

if ! redis-cli -h 127.0.0.1 -p "$PORT" ping >/dev/null 2>&1; then
  echo "RiskGate Redis is not running."
  exit 0
fi
running_dir=$(redis-cli -h 127.0.0.1 -p "$PORT" config get dir | tail -n 1)
if [ "$running_dir" != "$DIR" ]; then
  echo "Error: the Redis on port $PORT was not started by dev_up.sh (dir: $running_dir)." >&2
  exit 1
fi
redis-cli -h 127.0.0.1 -p "$PORT" shutdown nosave
echo "RiskGate Redis stopped."
