# RiskGate: demo guide

Two normal clients and two attackers use a small shop. All four stay below the conventional limit, so it does not stop
the attackers. RiskGate recognises them by their behaviour and slows down only them.

## Before you present

- With Docker: tested with Docker 28 and 29, Compose 2.38 and 5.6. Run `docker compose --profile demo build` beforehand; the first build
  takes several minutes.
- Without Docker: Linux, GCC 13, CMake, Python 3.12 and Redis. Run `scripts/setup.sh`, then `make demo` once.
- Ports 8088 and 9100 must be free.

## A: with Docker, about 5 minutes

**1. Start the system.** Four containers become healthy.

```bash
docker compose up --build --wait
```

**2. Show that it is an ordinary API behind a gateway.**

```bash
curl -i http://127.0.0.1:8088/products/1
```

The answer comes from the shop; `X-RateLimit-Remaining` and `X-Request-Id` come from the gateway.

**3. Send the four clients.** Takes about a minute and prints a table every 5 seconds.

```bash
docker compose run --rm traffic
```

| Look at | What it shows |
|---|---|
| `sent/s` at the start | Nobody exceeds 3 requests per second, so ordinary rate limiting sees nothing unusual |
| `tier` of the attackers | NORMAL, then THROTTLE, then RESTRICT, never in one jump |
| `reasons` | The behaviour that raised the score |
| `admitted/s` | Falls to almost zero for the attackers only |
| The last lines | Every request of the normal clients was served |

Meanwhile, `http://127.0.0.1:9100/clients` shows the same in a browser.

**4. Break it.** The shop stays available without the risk service, and even without Redis.

```bash
docker compose stop risk-service redis
```

```bash
curl -i http://127.0.0.1:8088/products/1
```

**5. Clean up.**

```bash
docker compose down
```

To compare, use `SCORER=rules` for rules instead of the model, or `GATEWAY_MODE=conventional` for no tiers at all. Put the
setting in front of **both** commands; otherwise the second one silently restarts the services with the normal settings.
With `conventional` the traffic step still shows tiers, because the risk service keeps judging, but it ends with an error,
since nobody is slowed down:

```bash
GATEWAY_MODE=conventional docker compose up --wait
```

```bash
GATEWAY_MODE=conventional docker compose run --rm traffic
```

## B: without Docker, about 3 minutes

One command tells the whole story, including the failures, and checks every step:

```bash
make demo
```

`make demo ARGS=--quick` takes about a minute, with shorter waiting times.

## Questions you may get

| Question | Answer |
|---|---|
| Is ML better than rules? | At unseen kinds of abuse, no: 57.5% against 56.0% caught. We later found that one more obvious rule would have caught 95%, so for unknown attacks we recommend rules. ML was better at the kinds it was trained on, and let 27% less abuse through in the live test, but against the weaker rules |
| Then why is ML the default? | Because it is the version that was measured live. Rules are one setting away, `SCORER=rules`, but the better set was not tested live |
| Does it hurt normal users? | Usually not. But an app with many dead links was slowed down every time, and 0.66 percentage points more legitimate requests were refused than with conventional limits |
| Does it slow down the API? | Compared with no gateway, by 0.12 to 0.17 ms for a typical request and 1.3 to 1.8 ms for the slowest 1%, at half load on shared machines. Almost all of the first is ordinary rate limiting; the detection adds about 0.02 ms to it, and up to 1.4 ms to the slowest 1% |
| How soon is a client free again? | After about 10 minutes of good behaviour, because the service looks back that far |
| Can it be attacked itself? | One computer can no longer block it with slow connections, but several can. It needs a proxy in front for public use |
| What if the ML part crashes? | Requests never wait for it. Its limits expire after a minute and the ordinary ones stay |
| Is the traffic real? | No, all of it is generated. That is the main limit of these results |

Sources: [RESULTS.md](RESULTS.md), [PERFORMANCE.md](PERFORMANCE.md), [LIMITATIONS.md](LIMITATIONS.md).

## If something goes wrong

| Problem | Solution |
|---|---|
| `port is already allocated` | Another program uses 8088 or 9100. Stop it, or change the left-hand port in `compose.yaml` |
| `Pool overlaps with other one` | Another Docker network uses 172.30.90.0/24. Replace `172.30.90` everywhere in `compose.yaml` |
| The demo stops with "Not within … s" | Run it again. On WSL2, `python3 scripts/check_clock.py` tells whether the clock jumps |
| `docker compose logs gateway risk-service` | Shows what the parts report |
