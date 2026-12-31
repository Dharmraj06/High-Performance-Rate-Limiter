# High-Performance C++ Rate Limiter

> High-throughput multi-algorithm rate limiting engine in modern C++ with 64-shard in-memory concurrency and distributed Redis-backed rate limiting.

[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus)](https://en.cppreference.com/w/cpp/23)
[![CMake](https://img.shields.io/badge/CMake-3.20+-064F8C?logo=cmake)](https://cmake.org/)
[![Redis](https://img.shields.io/badge/Redis-6.0+-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Google Benchmark](https://img.shields.io/badge/Google_Benchmark-v1.8.3-4285F4)](https://github.com/google/benchmark)
[![Build](https://img.shields.io/badge/Build-Release-brightgreen)]()

---

## Project at a Glance

| Attribute | Specification |
|---|---|
| **Algorithms** | Fixed Window, Sliding Window Log, Sliding Window Counter, Token Bucket (In-Memory + Distributed) |
| **Concurrency Model** | 64 Independent Shards (Fine-grained per-shard `std::mutex`) |
| **Peak Throughput** | **31.74M+ ops/sec** (In-Memory, Release Build) |
| **Minimum Latency** | **31.5 ns** (Fixed Window, Multi-Client) |
| **Distributed Backend** | Redis + Atomic Server-Side Lua Script + `Redis TIME` clock sync |
| **Memory Management** | Opportunistic Shard-Level Expiration + Explicit Inactive Client Cleanup |
| **HTTP Interface** | Embedded HTTP Service (`cpp-httplib`) with standard rate-limit headers |

---

## Key Features

| Feature | Description |
|---|---|
| **Multiple Algorithms** | Fixed Window, Sliding Window Log, Sliding Window Counter, and Token Bucket implementations. |
| **Sharded Concurrency** | 64 independent mutex-protected shards eliminate multi-client lock contention. |
| **State Expiration** | Opportunistic and explicit cleanup reclaims inactive client memory deterministically. |
| **Distributed Limiting** | Redis-backed Token Bucket shares rate-limiting state across independent server instances. |
| **Atomic Lua Execution** | Evaluates time, refills tokens, and deducts quota in a single atomic server-side script. |
| **Fail-Closed Safety** | Defensively rejects requests on Redis connection failure to prevent system crashes. |
| **Dual Benchmarking** | Comprehensive profiling via both Google Benchmark and a standalone `std::chrono` suite. |

---

## High-Level Architecture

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

## Algorithm Comparison

| Algorithm | Accuracy | Time Complexity | Memory Complexity | Best Use Case |
|---|---|---|---|---|
| **Fixed Window** | Low (allows 2x burst at boundaries) | $O(1)$ | $O(1)$ per client | Simple interval-based quotas (e.g., hourly limits). |
| **Sliding Window Log** | 100% Exact | $O(N)$ worst-case | $O(N)$ where $N$ is request count | Strict security APIs requiring mathematically exact rate limits. |
| **Sliding Window Counter** | High Approximation | $O(1)$ | $O(1)$ (~32 bytes per client) | Ultra-high throughput APIs requiring burst protection with minimal RAM. |
| **Token Bucket (In-Memory)** | High (continuous refill) | $O(1)$ | $O(1)$ per client | APIs that must accommodate short bursts while bounding sustained rate. |
| **Redis Token Bucket** | High (distributed refill) | $O(1)$ | $O(1)$ in Redis | Multi-node microservice clusters sharing unified global limits. |

---

## Concurrency Design

### Problem: Global Mutex Contention (Before)

```mermaid
flowchart LR
    ClientA[Client A] --> Mutex[Global Mutex]
    ClientB[Client B] --> Mutex
    ClientC[Client C] --> Mutex
    Mutex --> Map[Global Client Map]
```
*All client threads contend for a single lock, serializing multi-threaded execution and degrading throughput.*

---

### Solution: 64-Shard Partitioning (After)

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
- **Contention Reduction**: Independent mutexes reduce multi-core lock contention significantly (Fixed Window sees 8.8x improvement; Sliding Window Counter sees 7.6x).

---

## Client State Lifecycle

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

## Distributed Redis Token Bucket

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

### Request Execution Flow:
1. **Request Dispatch**: Application passes `clientId` to `redisTokenBucketLimiter.allow(clientId)`.
2. **Server-Side Lua**: Script executes atomically within Redis; no concurrent script can interleave.
3. **Unified Clock**: Queries `redis.call('TIME')` directly on Redis to prevent client-side clock drift.
4. **Refill & Deduction**: Calculates elapsed refill, deducts 1 token if available, and updates the Hash.
5. **TTL Refresh**: Resets key expiration (`max(10, 2 * capacity / refillRate)`) for automatic memory eviction.
6. **Result Returned**: Returns allowed status, remaining tokens, and retry-after latency.

> **Why Redis?** Enables multiple distinct web server instances (e.g., behind a load balancer) to share and enforce a single unified rate limit per client.

---

## Benchmark Results

### Performance Snapshot (Release Build, -O3)

| Algorithm | Backend | Total Operations | Throughput | Avg Latency |
|---|---|---:|---:|---:|
| **Fixed Window** | Sharded In-Memory | 2,000,000 | **31.74M ops/sec** | **31.5 ns** |
| **Sliding Window Counter** | Sharded In-Memory | 2,000,000 | **22.99M ops/sec** | **43.5 ns** |
| **Sliding Window Log** | Sharded In-Memory | 2,000,000 | **21.51M ops/sec** | **46.5 ns** |
| **Token Bucket** | Sharded In-Memory | 2,000,000 | **21.04M ops/sec** | **47.5 ns** |
| **Redis Token Bucket** | Distributed (Redis + Lua) | 20,000 | **12,284 ops/sec** | **81.4 µs** |

> **Comparative Context**: Redis benchmarks measure full IPC socket round-trips, Linux kernel context switching, protocol serialization (`hiredis`), and Redis Lua interpretation. In-memory limiters measure direct CPU cache and RAM access.

---

## Performance Summary

- **Fastest Multi-Client Implementation**: Fixed Window achieves **31.74M ops/sec** with **31.5 ns** average latency in the multi-client benchmark.
- **Lock Contention Significantly Reduced**: 64-shard architecture allows threads serving different clients to execute concurrently without contending on a shared lock.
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

# Python tests of the RiskGate gateway and traffic agents (once: scripts/setup.sh).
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
<summary><b>5. Running RiskGate (in development)</b></summary>

A reverse proxy limits each client address and records every request in a Redis stream. A background service scores the behaviour of clients every two seconds and tightens the limits of suspicious ones, first to `THROTTLE` and then to `RESTRICT`. Requests never wait for it.

In a controlled test with generated traffic, the ML scorer let 80% less abuse through than conventional limits and 27% less than a simple set of tuned rules. It was not better than rules at detecting unseen kinds of abuse, and it wrongly slowed down a legitimate app with many dead links. Compared with conventional limits it adds about 0.02 ms to the median request and at most 1.4 ms to p99 at half load, measured on shared machines. See [results](docs/riskgate/RESULTS.md), [performance and failures](docs/riskgate/PERFORMANCE.md) and [model card](docs/riskgate/MODEL_CARD.md).

```bash
scripts/setup.sh && scripts/dev_up.sh

# The whole story in about 3 minutes, on ports of its own: attackers are tightened, others are not,
# and the gateway keeps working when the risk service or Redis fails. Builds into build-release/ first.
make demo

# Or run the parts yourself. Demo shop on port 9000, gateway on port 8088, risk service on port 9100. Run each in its own terminal.
.venv/bin/python -m uvicorn riskgate.demo_api.app:app --port 9000 --no-access-log --timeout-keep-alive 75
TRUSTED_PROXIES=127.0.0.1 ./build/riskgate_gateway
.venv/bin/python -m riskgate.service       # SCORER=rules for rules instead of the model

curl -i http://127.0.0.1:8088/products/1

# Simulated clients, legitimate and abusive. Labels go to .scratch/traffic/labels.jsonl.gz
.venv/bin/python -m riskgate.traffic.runner --split bootstrap --seed 1 --seconds 45 --out .scratch/traffic

curl -s http://127.0.0.1:9100/clients       # riskiest clients, with reasons
curl -s http://127.0.0.1:8088/__gateway/metrics
```
Settings are environment variables, listed in `gateway/src/config.cpp` and `riskgate/service/app.py`. `make train` trains the models again from the recordings described in [data/README.md](data/README.md).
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
│   └── final_benchmark.cpp             # Standalone std::chrono benchmark suite
├── benchmark_results/                  # Recorded benchmark outputs
│   ├── baseline.json                   # Baseline benchmark data
│   └── final.json                      # Final 64-shard results
├── gateway/                            # RiskGate C++ gateway: include, src, lua, tests
├── riskgate/                           # RiskGate Python package: features, risk service, training, demo
├── models/                             # Trained models and rules, with metadata
├── tests_py/                           # Python unit and integration tests
├── scripts/                            # Setup, local Redis and clock check
└── docs/riskgate/                      # RiskGate roadmap (in development)
```

---

## Live Demo

An interactive benchmark visualization and project overview is available at:

**[https://high-performance-rate-limiter.vercel.app/](https://high-performance-rate-limiter.vercel.app/)**