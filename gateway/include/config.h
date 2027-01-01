#pragma once

#include <cstddef>
#include <functional>
#include <string>
#include <vector>

namespace riskgate
{

enum class Mode
{
    Passthrough,  // no limits; used to measure proxy overhead
    Conventional, // base and login limits only; risk tiers are ignored
    Adaptive      // limits follow the client's risk tier
};

struct TierLimit
{
    double capacity; // tokens, i.e. the largest burst
    double rate;     // tokens per second
};

struct Config
{
    std::string listenHost = "127.0.0.1";
    int listenPort = 8088;
    std::string upstreamHost = "127.0.0.1";
    int upstreamPort = 9000;
    int upstreamTimeoutMs = 5000; // for the complete response
    int workerThreads = 64;
    int requestTimeoutMs = 15000;     // for the client to send a complete request
    int maxConnectionsPerClient = 32; // default: half of the worker threads; trusted proxies are exempt
    std::vector<std::string> trustedProxies; // exact addresses allowed to set X-Forwarded-For

    Mode mode = Mode::Adaptive;
    TierLimit normal{20, 3}; // this and login: chosen from pilot traffic, results/limits.json
    TierLimit throttle{5, 0.75}; // rate is always 0.25 x the normal rate
    TierLimit restricted{2, 0.1};
    TierLimit login{10, 0.05}; // extra bucket for POST loginPath
    std::string loginPath = "/login";

    std::string redisHost = "127.0.0.1";
    int redisPort = 6390;
    std::string redisPrefix = "rg:"; // of all keys; lets separate systems share one Redis
    int redisTimeoutMs = 50; // connect and command timeout on the request path
    int redisRetryMs = 500;  // how long to stay on the local fallback before probing again

    std::size_t eventQueueCapacity = 10000;
    long eventStreamMaxLen = 200000;
};

const char *modeName(Mode mode);

using EnvLookup = std::function<const char *(const char *)>;

// Reads the configuration from environment variables. Throws
// std::invalid_argument with a readable message if a value is malformed or if
// a stricter tier would not actually be stricter.
Config loadConfig(const EnvLookup &env);
Config loadConfig(); // from the process environment

} // namespace riskgate
