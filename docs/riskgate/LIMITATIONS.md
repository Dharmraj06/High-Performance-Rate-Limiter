# RiskGate: limitations

RiskGate is a demonstration system, tested with generated traffic. It is not ready to protect a production API.

## Detection

- **Unknown behaviour is judged badly, both ways.** The model caught 57.5% of unseen kinds of abuse, no better than simple
  rules. It also slowed down every client of a legitimate app with many dead links ([RESULTS.md](RESULTS.md)).
- **Coupon guessing is not detected at all**, and abuse mixed with normal browsing mostly is not.
- **If abuse is rare, most alarms are false.** At 1% abusive clients, about two of three tightened clients would be
  legitimate, even for known behaviour.
- **An address is not a person.** Attacks spread over many addresses are missed. An office behind one address shares one
  limit.
- **It needs evidence.** Below 20 requests in 10 minutes a client is not scored. In the live comparison, half of the
  detected attackers were tightened within 56 s; until then only conventional limits applied.

## Evidence

- **All traffic is generated**, and one author wrote the attacks, the legitimate clients, the features and the rules.
- **The rules were a weak opponent**, so ML's 27% advantage over rules may be smaller against better ones.
- **Performance was measured on shared GitHub machines**, with small requests and runs of 30 seconds
  ([PERFORMANCE.md](PERFORMANCE.md)).
- **The test behaviours have been seen.** An improved model needs new ones to be judged fairly.

## Operation

- **One risk service only.** Its state is in memory. Several gateways can share one Redis, but this was not tested.
- **During a Redis failure** every gateway limits on its own, tiers do not apply, and events are lost.
- **Give the gateway addresses, not names,** for Redis and the API. Its 50 ms limit does not cover name lookups: with a
  name that no longer resolved, requests hung for over 5 seconds. `compose.yaml` uses fixed addresses.
- **Redis has no password and no encryption.** It must not be reachable from outside; Compose does not publish it.
- **No HTTPS.** The gateway needs a proxy in front of it that provides it.
- **Bodies are limited to 1 MB** and are read completely before they are forwarded. WebSockets are not supported.
- **Malformed requests and addresses over 8 KB** are rejected before the limiter. They get no event and do not count.
- **A POST is never repeated.** If the API closes an idle connection at that very moment, the client gets a 502. Keep the
  API's keep-alive timeout long.
- **With Docker, all requests from the host computer have the same address**, so they share one limit.
