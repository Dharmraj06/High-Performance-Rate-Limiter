#!/usr/bin/env bash
# Checks the Docker Compose system from the outside, in about 3 minutes: it starts,
# tightens attackers, trusts nobody but the traffic container, and keeps serving
# without the risk service and without Redis. Removes its containers at the end.
set -euo pipefail
cd "$(dirname "$0")/.."

GATEWAY=http://127.0.0.1:8088
RISK=http://127.0.0.1:9100

if [ -n "$(docker compose ps --quiet)" ]; then
  echo "Error: the system is already running. Stop it first: docker compose down" >&2
  exit 1
fi
finish() {
  status=$?
  if [ "$status" -ne 0 ]; then
    docker compose --profile demo logs --tail 30
  fi
  docker compose --profile demo down --timeout 5
  exit "$status"
}
trap finish EXIT

ok() { echo "ok: $1"; }
fail() { echo "FAILED: $1" >&2; exit 1; }
status_of() { curl -s -o /dev/null --max-time 5 -w '%{http_code}' "$@" || true; }
# The gateway shows its metrics only to its own machine, which is its container here.
metric() {
  docker compose exec -T gateway bash -c "exec 3<>/dev/tcp/127.0.0.1/8088 &&
    printf 'GET /__gateway/metrics HTTP/1.0\r\n\r\n' >&3 && cat <&3" | awk -v name="$1" '$1 == name {print $2 + 0}'
}

docker compose --profile demo build --quiet
docker compose up --wait --wait-timeout 120
ok "every container is healthy"

[ "$(status_of "$GATEWAY/products/1")" = 200 ] || fail "the shop does not answer through the gateway"
[ "$(status_of "$RISK/health/ready")" = 200 ] || fail "the risk service is not ready"
[ "$(status_of "$GATEWAY/__gateway/metrics")" = 404 ] || fail "the gateway shows its metrics to others"
ok "the gateway forwards and the risk service is ready"

docker compose run --rm traffic
ok "both attackers were restricted, both normal clients were served"

# A client that pretends to be a new one for every request must still be limited.
refused=0
for i in $(seq 60); do
  [ "$(status_of -H "X-Forwarded-For: 10.99.0.$i" "$GATEWAY/status")" != 429 ] || refused=$((refused + 1))
done
[ "$refused" -gt 0 ] || fail "a forged X-Forwarded-For was believed"
ok "a forged X-Forwarded-For is ignored ($refused of 60 requests refused)"

docker compose stop --timeout 5 risk-service
sleep 5 # tokens for this address
[ "$(status_of "$GATEWAY/products/1")" = 200 ] || fail "no answer without the risk service"
ok "still serving without the risk service"

docker compose stop --timeout 5 demo-api
answer=$(curl -s -o /dev/null --max-time 10 -w '%{http_code} %{time_total}' "$GATEWAY/products/1" || true)
[ "${answer% *}" = 502 ] || [ "${answer% *}" = 504 ] || fail "wrong answer without the API: $answer"
ok "a clear error without the API ($answer s)"
docker compose up --wait --wait-timeout 60 demo-api

docker compose stop --timeout 5 redis
sleep 1
before=$(metric gateway_limiter_fallback_total)
for _ in 1 2 3 4 5; do
  answer=$(curl -s -o /dev/null --max-time 5 -w '%{http_code} %{time_total}' "$GATEWAY/products/1" || true)
  [ "${answer% *}" = 200 ] || fail "no answer without Redis: $answer"
  awk -v t="${answer#* }" 'BEGIN {exit !(t < 1)}' || fail "slow without Redis: ${answer#* } s"
done
after=$(metric gateway_limiter_fallback_total)
[ "$after" -gt "$before" ] || fail "the in-memory limits were not used"
ok "still serving without Redis, with limits from memory"

docker compose up --wait --wait-timeout 60
before=$(metric gateway_limiter_fallback_total)
sleep 2
[ "$(status_of "$GATEWAY/products/1")" = 200 ] || fail "no answer after the restart"
[ "$(metric gateway_limiter_fallback_total)" = "$before" ] || fail "Redis is not used again"
[ "$(status_of "$RISK/health/ready")" = 200 ] || fail "the risk service did not recover"
ok "back to normal after both were started again"
echo "All checks passed."
