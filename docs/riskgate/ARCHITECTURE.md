# RiskGate: architecture

```mermaid
flowchart LR
  C[Clients] --> ID
  subgraph GW["C++ gateway :8088"]
    ID[Client address, route template] --> LIM[Limiter]
    LIM -->|allowed| PX[Forward]
    LIM -->|refused| R429[429 + Retry-After]
    LIM -.->|Redis down or over 50 ms| FB[Limits from memory]
    PX -.-> Q[Bounded event queue]
    R429 -.-> Q
    Q -.-> PUB[Publisher thread]
  end
  subgraph RD["Redis :6390"]
    LUA[Lua: read tier, refill, take token]
    TB[("rg:tb:ip<br>buckets")]
    RK[("rg:risk:ip<br>tiers, expire after 60 s")]
    ST[("rg:events<br>stream")]
  end
  subgraph PY["Python risk service :9100"]
    CON[Reader] --> WIN[Windows per client] --> SC[Model or rules] --> POL[Tier policy]
  end
  LIM <-->|one EVALSHA| LUA
  LUA --- TB
  LUA --- RK
  PX --> API[Your API :9000]
  PUB -.->|XADD| ST
  ST -.->|XREAD| CON
  POL -.->|SETEX| RK
```

Solid lines are the path of a request. Dotted lines happen in the background, or only on a failure.

## Parts

| Part | Does | Never does | Code |
|---|---|---|---|
| Gateway | Identifies the client, limits, forwards, records the request | Calls Python, computes features | `gateway/` |
| Redis | Holds buckets, tiers and the event stream | | `gateway/lua/` |
| Risk service | Scores clients every 2 s and sets their tier | Sits in the path of a request | `riskgate/service/` |
| Demo shop | Gives clients something realistic to do | Knows about RiskGate | `riskgate/demo_api/` |

## One request

1. The client is its socket address. `X-Forwarded-For` counts only if the request comes from an address in
   `TRUSTED_PROXIES`; then all its lines are read. IPv6 addresses are grouped by `/64`. Towards the API, the gateway writes
   this header itself and removes similar ones, such as `X-Real-IP` and `Forwarded`.
2. The path becomes a template: `/orders/1042` is `/orders/{id}`.
3. One Lua call reads the client's tier, refills its bucket and takes a token. `POST /login` needs a token from a second,
   stricter bucket as well; either both are taken or none. Other spellings of the path, such as `/LOGIN` or `/x/../login`,
   count as well.
4. The request is forwarded, or refused with 429 and `Retry-After`.
5. An event goes into a queue in memory. If the queue is full, the event is dropped and counted; the request never waits.

An event has the request ID, time, address, method, template, a hash of the path, the numeric ID in it, status, decision,
tier and duration. It never contains bodies, headers or query values. Parts of the path that are not numbers or long
hexadecimal values are kept, so a secret in a path would be stored.

**Slow clients.** A connection occupies one of 64 threads. A request must arrive completely within 15 s
(`REQUEST_TIMEOUT_MS`), one address may hold half of the threads (`MAX_CONNECTIONS_PER_CLIENT`, further connections get a
503), and the API has 5 s for its complete answer (`UPSTREAM_TIMEOUT_MS`). After a request whose end is not certain, the
connection is closed, so that no part of it can pass for another request (`gateway/src/boundedServer.cpp`).

## In the background

1. The gateway writes the events to a Redis stream in batches.
2. The risk service keeps two windows per client, 60 s and 600 s, and computes 15 features: speed, regularity, variety of
   pages, share of failed logins, 404s, and so on. The address, User-Agent, raw path, time of day and current tier are
   not used.
3. Clients with at least 20 requests get a score from 0 to 1, from the model (`SCORER=ml`) or from rules (`SCORER=rules`).
4. The policy turns scores into tiers:

| Tier | Burst | Requests per second | Reached when |
|---|---:|---:|---|
| NORMAL | 20 | 3 | default |
| THROTTLE | 5 | 0.75 | score over the threshold on two ticks, with at least 5 new requests between them |
| RESTRICT | 2 | 0.1 | the same again |

A client goes down one tier after 30 s with a clearly lower score. As the score looks back 10 minutes, that takes about 10
minutes of good behaviour. Nobody is banned.

## When something fails

| Failure | Effect |
|---|---|
| Risk service stops, has no model or falls behind | Tiers expire within 60 s. The conventional limits stay |
| Risk service has an unexpected error | If one client causes it, only that client's window is discarded. Otherwise the process ends, and Docker restarts it |
| Risk service starts again | It reads the last 10 minutes of events first, as far as the stream still has them (about 200,000 events) |
| Redis stops, or takes over 50 ms | The gateway limits from memory with the conventional limits, and tries Redis again every 500 ms |
| Your API stops | Clients get 502 or 504; limits still apply |

Each of these has a test: [PERFORMANCE.md](PERFORMANCE.md#failures). The restart by Docker is its own feature and is not
tested here.

## Why it is built this way

| Decision | Reason |
|---|---|
| Scoring is not in the request path | A slow or broken model must not slow down or stop the API |
| Tier and bucket in one Lua call | No second round trip, and no gap in which two requests could take the same token |
| Clients are scored, not requests | One request rarely shows intent; a pattern does |
| Tiers expire by themselves | If the risk service dies, the system returns to a safe state without anyone acting |
| One feature module for training and live use | Different code would give the model different inputs than it learned from |
| Refused requests count for speed, but not for error shares | Otherwise a limited attacker would appear to behave well and be released |
| Model stored as plain JSON | Loading it cannot run code, unlike pickle |
| Stream without a consumer group | The state is in memory, so a restart has to read old events again anyway |

## Interfaces and settings

| Address | Shows |
|---|---|
| `:8088/__gateway/health` | Whether the gateway runs |
| `:8088/__gateway/metrics` | Counters. Only for requests from its own machine; with Docker, that is its container |
| `:9100/health/ready` | Whether tiers are being set, and why not |
| `:9100/clients`, `/clients/{address}` | Scored clients with tier and reasons; one client with all features |
| `:9100/metrics` | Lag, tick time, clients per tier |

The risk service listens on this computer only, because it shows client addresses.

All settings are environment variables: `gateway/src/config.cpp`, `riskgate/config.py` and `riskgate/service/app.py`. The
gateway refuses to start if a stricter tier would not be stricter.
