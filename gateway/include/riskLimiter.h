#pragma once

#include <atomic>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "config.h"
#include "tier.h"

struct redisContext;
class tokenBucketLimiter;

namespace riskgate
{

struct Decision
{
    bool allowed = true;
    int remaining = 0;
    int retryAfter = 0; // seconds, when refused
    Tier tier = Tier::Normal;
    bool usedFallback = false;
};

// Token bucket in Redis whose limits follow the client's risk tier.
//
// Safe to call from many threads: each call borrows its own connection. If
// Redis fails or is slower than the timeout, the decision comes from an
// in-memory token bucket with the conventional limits, and Redis is probed
// again after a short delay. Those limits are then per gateway, not global.
class RiskLimiter
{
public:
    explicit RiskLimiter(const Config &config);
    ~RiskLimiter();
    RiskLimiter(const RiskLimiter &) = delete;
    RiskLimiter &operator=(const RiskLimiter &) = delete;

    Decision decide(const std::string &client, bool isLogin);

    std::uint64_t fallbackCount() const { return fallbacks_; }
    std::uint64_t redisErrorCount() const { return redisErrors_; }
    bool redisAvailable() const { return retryAtMs_ == 0; }

private:
    struct Connection
    {
        redisContext *context = nullptr;
        std::string scriptSha;
        bool fresh = true; // not yet used for a decision
        ~Connection();
    };
    enum class Outcome
    {
        Ok,
        Stale, // a reused connection had been closed; worth one immediate retry
        Failed
    };

    std::unique_ptr<Connection> borrow();
    void giveBack(std::unique_ptr<Connection> connection);
    std::unique_ptr<Connection> connect() const;
    Outcome evaluate(const std::string &client, bool isLogin, Decision &decision);
    bool mayUseRedis();
    Decision fallback(const std::string &client, bool isLogin);

    const Config config_;
    std::vector<std::string> limitArgs_;

    std::mutex poolMutex_;
    std::vector<std::unique_ptr<Connection>> idle_;

    // Circuit breaker: 0 while Redis is healthy, otherwise the time (steady
    // clock) of the next probe.
    std::atomic<std::int64_t> retryAtMs_{0};

    std::unique_ptr<tokenBucketLimiter> localBase_;
    std::unique_ptr<tokenBucketLimiter> localLogin_;

    std::atomic<std::uint64_t> fallbacks_{0};
    std::atomic<std::uint64_t> redisErrors_{0};
};

} // namespace riskgate
