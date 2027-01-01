# RiskGate

> Behaviour-based API abuse detection with adaptive rate limiting: a C++ gateway in front of your API, and a Python service that recognises abusive clients. Built on a high-performance C++ rate limiter, which is [part of this repository](#the-original-rate-limiter).

[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus)](https://en.cppreference.com/w/cpp/23)
[![CMake](https://img.shields.io/badge/CMake-3.20+-064F8C?logo=cmake)](https://cmake.org/)
[![Redis](https://img.shields.io/badge/Redis-6.0+-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Google Benchmark](https://img.shields.io/badge/Google_Benchmark-v1.8.3-4285F4)](https://github.com/google/benchmark)
[![CI](https://github.com/Dharmraj06/RiskGate/actions/workflows/ci.yml/badge.svg)](https://github.com/Dharmraj06/RiskGate/actions/workflows/ci.yml)

## What it does

An ordinary rate limit does not notice an attacker who stays below it. RiskGate also looks at *how* a client behaves:

- A **C++ gateway** limits every client and forwards its requests to your API.
- A **Python service** scores each client's behaviour every two seconds, with a trained model or with rules, and tightens
  the limit of suspicious clients in two steps. Nobody is banned.
- **Requests never wait for it.** If the Python service or Redis fails, the ordinary limits stay in force.

```mermaid
flowchart LR
  C[Clients] --> G["C++ gateway<br>limits and forwards"] --> A[Your API]
  G <-->|limits, tiers| R[(Redis)]
  G -.->|events| R
  R -.->|events| P["Python risk service<br>features, model, tier policy"]
  P -.->|tiers| R
```

## Try it

With Docker (tested with Compose 2.38 and 5.6). The first build takes several minutes:

```bash
docker compose up --build --wait       # shop, gateway, Redis and risk service; gateway on http://127.0.0.1:8088
docker compose run --rm traffic        # two normal clients and two attackers, about 1 minute
docker compose down
```

Without Docker, on Linux with GCC 13, CMake, Python 3.12 and Redis. It also shows what happens when parts fail:

```bash
scripts/setup.sh                       # Python packages into .venv, no sudo
make demo                              # about 3 minutes; ARGS=--quick for about 1
```

## Results

Measured with generated traffic, against pass marks published beforehand. Two of three were missed:

| Question | Result |
|---|---|
| Does ML detect **unseen** kinds of abuse better than simple tuned rules? | **No:** 57.5% against 56.0% of abusive clients. Found later: one obvious rule more would have caught [95%](docs/riskgate/RESULTS.md#better-rules), so for unknown attacks we recommend rules |
| Does it reduce abuse at almost no cost to legitimate clients? | **No.** 80% less abuse got through than with conventional limits, but 0.66 percentage points more legitimate requests were refused; 0.5 were allowed. An app with many dead links pays almost all of it |
| Is the added latency small? | **Yes:** about 0.02 ms on the median and at most 1.4 ms on p99 more than conventional limits, at half load on shared machines. Compared with no gateway: up to 0.17 ms and 1.8 ms |

## Documentation

| | |
|---|---|
| [Demo guide](docs/riskgate/DEMO.md) | Presenting it step by step, and likely questions |
| [Architecture](docs/riskgate/ARCHITECTURE.md) | Parts, path of a request, failures, reasons for the design |
| [Evaluation results](docs/riskgate/RESULTS.md) and [plan](docs/riskgate/EVALUATION_PLAN.md) | Detection quality against conventional limits and rules |
| [Performance and failures](docs/riskgate/PERFORMANCE.md) | Load tests and failure tests |
| [Limitations](docs/riskgate/LIMITATIONS.md) | Read this before using it for anything real |
| [Model card](docs/riskgate/MODEL_CARD.md), [data](data/README.md) | The model, its training data and how to repeat the training (`scripts/fetch_data.sh`, then `make train`) |

---

## The original rate limiter

RiskGate grew out of this library: four in-memory algorithms and a Redis token bucket in C++23. The gateway uses its token bucket when Redis fails. The library also works on its own.

### Project at a Glance

| Attribute | Specification |
|---|---|
| **Algorithms** | Fixed Window, Sliding Window Log, Sliding Window Counter, Token Bucket (In-Memory + Distributed) |
| **Concurrency Model** | 64 Independent Shards (Fine-grained per-shard `std::mutex`) |
| **Peak Throughput** | **31.74M ops/sec** (Fixed Window, in memory, 8 threads with many clients, one short run) |
| **Time per Call** | 260 to 311 ns in memory (one thread), about 81 µs with Redis |
| **Distributed Backend** | Redis + Atomic Server-Side Lua Script + `Redis TIME` clock sync |
| **Memory Management** | Opportunistic Shard-Level Expiration + Explicit Inactive Client Cleanup |
| **HTTP Interface** | Embedded HTTP Service (`cpp-httplib`) with standard rate-limit headers |

---

### Key Features

| Feature | Description |
|---|---|
| **Multiple Algorithms** | Fixed Window, Sliding Window Log, Sliding Window Counter, and Token Bucket implementations. |
| **Sharded Concurrency** | 64 independent mutex-protected shards reduce lock contention between clients. |
| **State Expiration** | Opportunistic and explicit cleanup reclaims the memory of inactive clients. |
| **Distributed Limiting** | Redis-backed Token Bucket shares rate-limiting state across independent server instances. |
| **Atomic Lua Execution** | Evaluates time, refills tokens, and deducts quota in a single atomic server-side script. |
| **Fail-Closed Safety** | Rejects requests when Redis cannot be reached, instead of letting them through. |
| **Dual Benchmarking** | Comprehensive profiling via both Google Benchmark and a standalone `std::chrono` suite. |

---

### High-Level Architecture

```mermaid
flowchart TD
    Client[Client Request] --> Router[HTTP Server or Application]

    Router --> LocalRoute[In-Memory Route]
    Router --> RedisRoute[Distributed Route]

    subgraph LocalEngine["In-Memory Engine - 64 Shards"]
        LocalRoute --> Hash[Hash Client ID]
        Hash --> Shard0[Shard 0]
        Hash --> Shard1[Shard 1]
        Hash --> Shard63[Shard 63]

        Shard0 --> State0[Mutex and Client Map]
        Shard1 --> State1[Mutex and Client Map]
        Shard63 --> State63[Mutex and Client Map]

        State0 -.-> Alg[Fixed Window / Sliding Log / Sliding Counter / Token Bucket]
        State1 -.-> Alg
        State63 -.-> Alg
    end

    subgraph RedisEngine["Distributed Engine - Redis"]
        RedisRoute --> RedisLimiter[Redis Token Bucket]
        RedisLimiter --> RedisConn[hiredis Connection]
        RedisConn --> Lua[Atomic Lua Script]

        Lua --> RedisState[Redis Hash: tokens and last_refill]
        Lua --> RedisTime[Redis Server TIME]
        Lua --> TTL[Automatic Key TTL]
    end
```

---

### Algorithm Comparison

| Algorithm | Accuracy | Time Complexity | Memory Complexity | Best Use Case |
|---|---|---|---|---|
| **Fixed Window** | Low (allows 2x burst at boundaries) | $O(1)$ | $O(1)$ per client | Simple interval-based quotas (e.g., hourly limits). |
| **Sliding Window Log** | Exact | $O(N)$ worst-case | $O(N)$ where $N$ is request count | Strict security APIs requiring mathematically exact rate limits. |
| **Sliding Window Counter** | High Approximation | $O(1)$ | $O(1)$ per client | Ultra-high throughput APIs requiring burst protection with minimal RAM. |
| **Token Bucket (In-Memory)** | High (continuous refill) | $O(1)$ | $O(1)$ per client | APIs that must accommodate short bursts while bounding sustained rate. |
| **Redis Token Bucket** | High (distributed refill) | $O(1)$ | $O(1)$ in Redis | Multi-node microservice clusters sharing unified global limits. |

---

### Concurrency Design

#### Problem: Global Mutex Contention (Before)

```mermaid
flowchart LR
    ClientA[Client A] --> Mutex[Global Mutex]
    ClientB[Client B] --> Mutex
    ClientC[Client C] --> Mutex
    Mutex --> Map[Global Client Map]
```
*All client threads contend for a single lock, serializing multi-threaded execution and degrading throughput.*

---

#### Solution: 64-Shard Partitioning (After)

```mermaid
flowchart LR
    ClientA[Client A] --> HashA[Hash mod 64]
    HashA --> Shard12[Shard 12: Mutex and Map]

    ClientB[Client B] --> HashB[Hash mod 64]
    HashB --> Shard37[Shard 37: Mutex and Map]

    ClientC[Client C] --> HashC[Hash mod 64]
    HashC --> Shard12
```

- **Same-Client Requests**: Map to the same shard and remain safely serialized to prevent race conditions.
- **Cross-Client Requests**: Distribute across 64 shards, executing in parallel without blocking each other.
- **Contention Reduction**: Independent mutexes let calls for clients in different shards run at the same time. How much faster this is than a single mutex was not measured with one and the same program.

---

### Client State Lifecycle

```mermaid
flowchart TD
    Req[New Request] --> ShardLock[Lock Shard Mutex]
    ShardLock --> Lookup[Find or Create Client State]
    Lookup --> UpdateTime[Update lastAccess Timestamp]
    UpdateTime --> Decision[Allow Request?]

    Decision -->|Yes| Consume[Deduct Quota and Update State]
    Decision -->|No| Reject[Compute Retry-After]

    Consume --> CleanupCheck[Cleanup Interval Elapsed?]
    Reject --> CleanupCheck

    CleanupCheck -->|Yes| ScanExpired[Scan and Remove Expired Inactive Clients]
    CleanupCheck -->|No| Unlock[Unlock Shard Mutex]
    ScanExpired --> Unlock
    Unlock --> ReturnResult[Return RateLimitResult]
```

- **Zero Dedicated Background Threads**: Memory reclamation runs opportunistically inside shard locks during normal calls.
- **Isolated Shard Cleanup**: Cleanup scans only the locked shard, avoiding global table locking.
- **Explicit Cleanup API**: `deleteOldClients(currTime)` is provided for deterministic on-demand memory reclamation.

---

### Distributed Redis Token Bucket

```mermaid
flowchart TD
    subgraph AppServers["Application Servers"]
        Server1[Server Instance 1]
        Server2[Server Instance 2]
    end

    subgraph RedisServer["Shared Redis Server"]
        RedisNode[Redis 6.0]
        LuaScript[Atomic Lua Script]
        Clock[Redis Server TIME]
        Storage["Redis Hash: ratelimit:tb:clientId
Fields: tokens, last_refill"]
    end

    Server1 -->|hiredis| RedisNode
    Server2 -->|hiredis| RedisNode
    RedisNode --> LuaScript
    LuaScript --> Clock
    LuaScript --> Storage
```

#### Request Execution Flow:
1. **Request Dispatch**: Application passes `clientId` to `redisTokenBucketLimiter.allow(clientId)`.
2. **Server-Side Lua**: Script executes atomically within Redis; no concurrent script can interleave.
3. **Unified Clock**: Queries `redis.call('TIME')` directly on Redis to prevent client-side clock drift.
4. **Refill & Deduction**: Calculates elapsed refill, deducts 1 token if available, and updates the Hash.
5. **TTL Refresh**: Resets key expiration (`max(10, 2 * capacity / refillRate)`) for automatic memory eviction.
6. **Result Returned**: Returns allowed status, remaining tokens, and retry-after latency.

> **Why Redis?** Enables multiple distinct web server instances (e.g., behind a load balancer) to share and enforce a single unified rate limit per client.

---

### Benchmark Results

> **Note:** Treat these numbers as approximate. Each comes from one short run without warm-up, on a development computer whose clock was later found to be unreliable, and it is not certain that the recorded run was a Release build. They have not been measured again.

| Algorithm | Backend | 8 threads, many clients | One thread | Time per call, one thread |
|---|---|---:|---:|---:|
| **Fixed Window** | Sharded In-Memory | **31.74M ops/sec** | 3.22M ops/sec | 311 ns |
| **Sliding Window Counter** | Sharded In-Memory | **22.99M ops/sec** | 3.85M ops/sec | 260 ns |
| **Sliding Window Log** | Sharded In-Memory | **21.51M ops/sec** | 3.68M ops/sec | 272 ns |
| **Token Bucket** | Sharded In-Memory | **21.04M ops/sec** | 3.27M ops/sec | 306 ns |
| **Redis Token Bucket** | Distributed (Redis + Lua) | – | 12,284 ops/sec | 81.4 µs |

With 8 threads and **one shared client**, all calls wait for the same mutex: 0.95M to 1.50M ops/sec.

> **Corrected on 1 January 2027:** earlier versions gave 31.5 ns as latency. That was the total time divided by the operations of all 8 threads, not the duration of a call; the `avg_latency_ns` of the multi-threaded cases in `final.json` has the same meaning. They also claimed a gain of 8.8x from sharding. It compared two different benchmark programs and left out the cases that came out slower: Fixed Window took 67 ns per call in the baseline with one thread and 311 ns in the final run.

> **Comparative Context**: Redis benchmarks measure full IPC socket round-trips, Linux kernel context switching, protocol serialization (`hiredis`), and Redis Lua interpretation. In-memory limiters measure direct CPU cache and RAM access.

---

### Performance Summary

- **Highest Throughput**: Fixed Window, with **31.74M ops/sec** on 8 threads with many clients.
- **Less Lock Contention**: with 64 shards, threads serving different clients only wait for each other if the clients share a shard.
- **Memory vs. Accuracy Trade-Off**: Sliding Window Log guarantees exact boundary enforcement but stores a timestamp per request (O(N) memory); Sliding Window Counter uses O(1) memory with high approximation accuracy and achieves 22.99M ops/sec.
- **Distributed Coordination**: Redis introduces network latency (~81.4 µs per operation) in exchange for cross-server global quota consistency.

---

## Build & Run

<details>
<summary><b>1. Build Instructions</b></summary>

### Prerequisites
- GCC 13+ or Clang 16+ (C++23 support)
- CMake 3.20+
- POSIX Threads (`pthread`)
- Redis Server (local or remote)

```bash
# Configure the build in Release mode
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release

# Compile all targets
cmake --build build -j$(nproc)
```

Add `-DRL_BUILD_BENCHMARKS=OFF` to skip the benchmark programs and the Google Benchmark download.
</details>

<details>
<summary><b>2. Running Tests</b></summary>

```bash
# Start a separate Redis for this project on 127.0.0.1:6390 (no persistence)
scripts/dev_up.sh

# Run all 10 C++ test programs. Assertions stay active in Release builds.
ctest --test-dir build -j8 --output-on-failure

# Run one test
ctest --test-dir build -R token_bucket_test --output-on-failure

# Python tests of RiskGate (once: scripts/setup.sh).
# They use the gateway in build-release/; set RISKGATE_BUILD_DIR=build for this directory.
RISKGATE_BUILD_DIR=build .venv/bin/pytest -n 4 --dist loadfile

# Stop that Redis again
scripts/dev_down.sh
```
</details>

<details>
<summary><b>3. Running Benchmarks</b></summary>

```bash
# Standalone std::chrono benchmark suite (measures all 5 limiters).
# Uses Redis on REDIS_PORT (default 6390) and writes final.json to the current directory.
./build/final_benchmark

# Google Benchmark micro-benchmarking suite
./build/rate_limiter_benchmark
```
*Baseline Google Benchmark metrics are recorded in `benchmark_results/baseline.json`. Final 64-shard results are in `benchmark_results/final.json`.*
</details>

<details>
<summary><b>4. Running the HTTP Server</b></summary>

```bash
# Start Redis, then the HTTP rate limiter on port 8080. It uses REDIS_PORT (default 6390).
scripts/dev_up.sh
./build/rate_limiter

# Verify endpoints via curl
curl -i http://127.0.0.1:8080/health
curl -i http://127.0.0.1:8080/unlimited

# Test rate limiting (Capacity: 10, Refill: 1 req/sec)
for i in {1..12}; do curl -s -i http://127.0.0.1:8080/limited | grep -E "HTTP|X-RateLimit|Retry-After|message"; done
```
</details>

<details>
<summary><b>5. Running the parts of RiskGate yourself</b></summary>

```bash
scripts/setup.sh && scripts/dev_up.sh

# Demo shop on port 9000, gateway on port 8088, risk service on port 9100. Run each in its own terminal.
.venv/bin/python -m uvicorn riskgate.demo_api.app:app --port 9000 --no-access-log --timeout-keep-alive 75
TRUSTED_PROXIES=127.0.0.1 ./build/riskgate_gateway      # after the build in section 1
.venv/bin/python -m riskgate.service       # SCORER=rules for rules instead of the model

curl -i http://127.0.0.1:8088/products/1

# Simulated clients, legitimate and abusive. Labels go to .scratch/traffic/labels.jsonl.gz
.venv/bin/python -m riskgate.traffic.runner --split bootstrap --seed 1 --seconds 45 --out .scratch/traffic

curl -s http://127.0.0.1:9100/clients       # riskiest clients, with reasons
curl -s http://127.0.0.1:8088/__gateway/metrics
```
Settings are environment variables, listed in `gateway/src/config.cpp` and `riskgate/service/app.py`.
</details>

---

## Project Structure

```
rate-limiter/
├── CMakeLists.txt                      # CMake build definition with FetchContent
├── README.md                           # Documentation and benchmark reports
├── include/                            # Header declarations
│   ├── fixedWindowLimiter.h            # Fixed Window limiter
│   ├── slidingWindowLimiter.h          # Sliding Window Log limiter
│   ├── slidingWindowCounterLimiter.h   # Sliding Window Counter limiter
│   ├── tokenBucketLimiter.h            # In-Memory Token Bucket limiter
│   ├── redisTokenBucketLimiter.h       # Redis Distributed Token Bucket limiter
│   ├── redisPort.h                     # Redis port for the programs (REDIS_PORT)
│   ├── rateLimitResult.h               # RateLimitResult structure definition
│   └── httpServer.h                    # HTTP server wrapper
├── src/                                # Implementation files
│   ├── fixedWindowLimiter.cpp
│   ├── slidingWindowLimiter.cpp
│   ├── slidingWindowCounterLimiter.cpp
│   ├── tokenBucketLimiter.cpp
│   ├── redisTokenBucketLimiter.cpp
│   ├── httpServer.cpp
│   └── main.cpp                        # HTTP service entry point
├── tests/                              # Unit, concurrency, and integration tests
│   ├── fixedWindowLimiterTest.cpp
│   ├── slidingWindowLimiterTest.cpp
│   ├── slidingWindowCounterLimiterTest.cpp
│   ├── tokenBucketLimiterTest.cpp
│   ├── concurrencyTest.cpp
│   ├── concurrencyMultiClientTest.cpp
│   ├── cleanupTest.cpp
│   └── redisTokenBucketLimiterTest.cpp
├── benchmarks/                         # Benchmark implementations
│   ├── rate_limiter_benchmark.cpp      # Google Benchmark suite
│   ├── final_benchmark.cpp             # Standalone std::chrono benchmark suite
│   └── loadTestUpstream.cpp            # Minimal API for the HTTP load test
├── benchmark_results/                  # Recorded benchmark outputs
│   ├── baseline.json                   # Baseline benchmark data
│   └── final.json                      # Final 64-shard results
├── gateway/                            # RiskGate C++ gateway: include, src, lua, tests
├── riskgate/                           # RiskGate Python package: features, risk service, training, demo
├── models/                             # Trained models and rules, with metadata
├── data/                               # Manifests of the recordings; scripts/fetch_data.sh gets the recordings
├── results/                            # Measured results behind the documents
├── tests_py/                           # Python unit and integration tests
├── compose.yaml, docker/               # The whole system in containers
├── scripts/                            # Setup, local Redis, clock check, Compose check
├── website/                            # Project website, independent of the C++ code
└── docs/riskgate/                      # RiskGate documentation
```

---

## Website

An overview of RiskGate, the original rate limiter and its benchmarks:

**[https://riskgate-api.vercel.app/](https://riskgate-api.vercel.app/)**
