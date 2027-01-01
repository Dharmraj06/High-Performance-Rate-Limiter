# RiskGate: limitations

RiskGate is a demonstration system, tested with generated traffic. It is not ready to protect a production API.

## Detection

- **Unknown behaviour is judged badly, both ways.** The model caught 57.5% of unseen kinds of abuse, no better than simple
  rules. It also slowed down every client of a legitimate app with many dead links ([RESULTS.md](RESULTS.md)).
- **Simple rules can be better.** With one obvious condition more than the published ones, rules catch 95% of unseen
  abuse, ML 57.5%, with equally many false alarms ([RESULTS.md](RESULTS.md#better-rules)).
- **The shipped model does not detect coupon guessing at all**, and mostly misses abuse mixed with normal browsing.
- **Recovery takes about 10 minutes.** The windows are that long. A client that was tightened stays so for minutes after it
  starts to behave well, also if it was a false alarm.
- **Another website can get its visitors tightened.** If it embeds addresses that do not exist on the protected site, the
  visitor's browser causes 404s, which look like a scan. At one per second, 34 requests were enough for RESTRICT.
- **If abuse is rare, most alarms are false.** At 1% abusive clients, about two of three tightened clients would be
  legitimate, even for known behaviour.
- **An address is not a person.** Attacks spread over many addresses are missed. An office behind one address shares one
  limit.
- **It needs evidence.** Below 20 requests in 10 minutes a client is not scored. In the live comparison, half of the
  detected attackers were tightened within 56 s; until then only conventional limits applied.

## Evidence

- **All traffic is generated**, and one author wrote the attacks, the legitimate clients, the features and the rules.
- **The rules in the live comparison were a weak opponent.** ML's 27% advantage holds only against them.
- **The measured version is the tag `model-frozen-v1`.** Later repairs to the gateway and the risk service were tested, but
  the measurements were not repeated.
- **Performance was measured on shared GitHub machines**, with small requests and runs of 30 seconds
  ([PERFORMANCE.md](PERFORMANCE.md)).
- **The test behaviours have been seen.** An improved model needs new ones to be judged fairly.

## Operation

- **One risk service only.** Its state is in memory. Several gateways can share one Redis, but this was not tested.
- **During a Redis failure** every gateway limits on its own, tiers do not apply, and events are lost. A single answer that
  takes over 50 ms is enough: for at least half a second, every restricted client has the conventional limits again, with
  a full bucket.
- **Several computers can still occupy the gateway.** Each connection holds one of 64 threads. One address may hold at most
  half of them, and a request must arrive within 15 seconds, but two addresses with slow connections are enough. So is
  one that reads large answers slowly. A public system needs a proxy in front that handles slow clients.
- **Many users behind one address** share these 32 connections; further ones get a 503. Set `MAX_CONNECTIONS_PER_CLIENT`,
  or `TRUSTED_PROXIES` if it is your own proxy.
- **The API has 5 seconds for its complete answer** (`UPSTREAM_TIMEOUT_MS`). Endless streams and long downloads end in a
  504. Answers are held in memory completely, without a size limit.
- **The login limit knows one address.** Other spellings of `LOGIN_PATH` count too, but not a second login page. The model
  only recognises `/login`: with another `LOGIN_PATH` it misses password attacks.
- **Wrong settings can go unnoticed.** `TRUSTED_PROXIES` takes single addresses; a network such as `10.0.0.0/8` never
  matches, and then all clients of the proxy share one limit.
- **The clocks of gateway and risk service must agree.** With more than 10 minutes between them, no client is scored, and
  the service still looks healthy.
- **After a restart, the service only knows what is left in the stream**, about 200,000 events. Above roughly 330 requests
  per second that is less than 10 minutes.
- **Secrets in a path are stored.** Events contain the path with numbers and long hexadecimal values removed. Other tokens,
  for example in a link to reset a password, stay readable in Redis.
- **Give the gateway addresses, not names,** for Redis and the API. Its 50 ms limit does not cover name lookups: with a
  name that no longer resolved, requests hung for over 5 seconds. `compose.yaml` uses fixed addresses.
- **Redis has no password and no encryption.** It must not be reachable from outside; Compose does not publish it.
- **No HTTPS.** The gateway needs a proxy in front of it that provides it.
- **Bodies are limited to 1 MB** and are read completely before they are forwarded. WebSockets, file uploads as multipart
  forms, compressed bodies and paths over 2,048 characters are refused.
- **Malformed requests and addresses over 8 KB** are rejected before the limiter. They get no event and do not count.
- **A POST is never repeated.** If the API closes an idle connection at that very moment, the client gets a 502. Keep the
  API's keep-alive timeout long.
- **With Docker, all requests from the host computer have the same address**, so they share one limit.
