#!/usr/bin/env bash
# Starts RiskGate's own Redis on 127.0.0.1:6390, without persistence.
# Never uses or touches a Redis on the standard port 6379.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT=6390
DIR="$PWD/.scratch/redis"
mkdir -p "$DIR"

if redis-cli -h 127.0.0.1 -p "$PORT" ping >/dev/null 2>&1; then
  running_dir=$(redis-cli -h 127.0.0.1 -p "$PORT" config get dir | tail -n 1)
  if [ "$running_dir" != "$DIR" ]; then
    echo "Error: port $PORT is used by another Redis (dir: $running_dir)." >&2
    exit 1
  fi
  echo "RiskGate Redis is already running on port $PORT."
  exit 0
fi

redis-server --port "$PORT" --bind 127.0.0.1 --save "" --appendonly no \
  --dir "$DIR" --pidfile "$DIR/redis.pid" --logfile "$DIR/redis.log" --daemonize yes

for _ in $(seq 50); do
  if redis-cli -h 127.0.0.1 -p "$PORT" ping >/dev/null 2>&1; then
    echo "RiskGate Redis started on port $PORT."
    exit 0
  fi
  sleep 0.1
done
echo "Error: Redis did not start. See $DIR/redis.log" >&2
exit 1
