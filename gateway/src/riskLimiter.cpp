#include "riskLimiter.h"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <sstream>

#include "hiredis.h"
#include "riskTokenBucketScript.h" // generated from gateway/lua by CMake
#include "tokenBucketLimiter.h"

namespace riskgate
{

namespace
{

using ReplyPtr = std::unique_ptr<redisReply, decltype(&freeReplyObject)>;

std::int64_t steadyNowMs()
{
    return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch())
        .count();
}

ReplyPtr command(redisContext *context, const std::vector<std::string> &args)
{
    std::vector<const char *> values;
    std::vector<std::size_t> lengths;
    for (const std::string &arg : args)
    {
        values.push_back(arg.data());
        lengths.push_back(arg.size());
    }
    void *reply = redisCommandArgv(context, static_cast<int>(args.size()), values.data(), lengths.data());
    return ReplyPtr(static_cast<redisReply *>(reply), freeReplyObject);
}

std::string formatNumber(double value)
{
    std::ostringstream text;
    text.precision(17);
    text << value;
    return text.str();
}

} // namespace

RiskLimiter::Connection::~Connection()
{
    if (context)
    {
        redisFree(context);
    }
}

RiskLimiter::RiskLimiter(const Config &config)
    : config_(config),
      localBase_(std::make_unique<tokenBucketLimiter>(config.normal.capacity, config.normal.rate)),
      localLogin_(std::make_unique<tokenBucketLimiter>(config.login.capacity, config.login.rate))
{
    for (const TierLimit &limit : {config.normal, config.throttle, config.restricted, config.login})
    {
        limitArgs_.push_back(formatNumber(limit.capacity));
        limitArgs_.push_back(formatNumber(limit.rate));
    }
}

RiskLimiter::~RiskLimiter() = default;

std::unique_ptr<RiskLimiter::Connection> RiskLimiter::connect() const
{
    const timeval timeout{config_.redisTimeoutMs / 1000, (config_.redisTimeoutMs % 1000) * 1000};

    auto connection = std::make_unique<Connection>();
    connection->context = redisConnectWithTimeout(config_.redisHost.c_str(), config_.redisPort, timeout);
    if (!connection->context || connection->context->err ||
        redisSetTimeout(connection->context, timeout) != REDIS_OK)
    {
        return nullptr;
    }

    const ReplyPtr reply = command(connection->context, {"SCRIPT", "LOAD", riskTokenBucketScript});
    if (!reply || reply->type != REDIS_REPLY_STRING)
    {
        return nullptr;
    }
    connection->scriptSha.assign(reply->str, reply->len);
    return connection;
}

std::unique_ptr<RiskLimiter::Connection> RiskLimiter::borrow()
{
    {
        std::lock_guard<std::mutex> lock(poolMutex_);
        if (!idle_.empty())
        {
            auto connection = std::move(idle_.back());
            idle_.pop_back();
            return connection;
        }
    }
    return connect();
}

void RiskLimiter::giveBack(std::unique_ptr<Connection> connection)
{
    connection->fresh = false;
    std::lock_guard<std::mutex> lock(poolMutex_);
    idle_.push_back(std::move(connection));
}

RiskLimiter::Outcome RiskLimiter::evaluate(const std::string &client, bool isLogin, Decision &decision)
{
    auto connection = borrow();
    if (!connection)
    {
        return Outcome::Failed;
    }

    std::vector<std::string> args = {"EVALSHA",
                                     connection->scriptSha,
                                     "3",
                                     config_.redisPrefix + "tb:" + client,
                                     config_.redisPrefix + "risk:" + client,
                                     config_.redisPrefix + "tb:login:" + client,
                                     config_.mode == Mode::Adaptive ? "1" : "0",
                                     isLogin ? "1" : "0"};
    args.insert(args.end(), limitArgs_.begin(), limitArgs_.end());

    ReplyPtr reply = command(connection->context, args);
    if (reply && reply->type == REDIS_REPLY_ERROR && std::strncmp(reply->str, "NOSCRIPT", 8) == 0)
    {
        // The script cache was cleared. EVAL runs the script and caches it again.
        args[0] = "EVAL";
        args[1] = riskTokenBucketScript;
        reply = command(connection->context, args);
    }

    if (!reply)
    {
        // Redis was probably restarted if a connection that used to work is now
        // closed. A timeout is different: retrying would double the delay.
        const int error = connection->context->err;
        const bool closed = error == REDIS_ERR_EOF ||
                            (error == REDIS_ERR_IO && (errno == ECONNRESET || errno == EPIPE));
        return closed && !connection->fresh ? Outcome::Stale : Outcome::Failed;
    }

    if (reply->type != REDIS_REPLY_ARRAY || reply->elements != 5 || reply->element[0]->type != REDIS_REPLY_INTEGER ||
        reply->element[1]->type != REDIS_REPLY_INTEGER || reply->element[2]->type != REDIS_REPLY_INTEGER ||
        reply->element[3]->type != REDIS_REPLY_STRING)
    {
        return Outcome::Failed; // for example LOADING, OOM or READONLY
    }

    decision.allowed = reply->element[0]->integer == 1;
    decision.remaining = static_cast<int>(reply->element[1]->integer);
    decision.retryAfter = static_cast<int>(reply->element[2]->integer);
    const std::string tier(reply->element[3]->str, reply->element[3]->len);
    decision.tier = tier == "THROTTLE" ? Tier::Throttle : tier == "RESTRICT" ? Tier::Restrict : Tier::Normal;

    giveBack(std::move(connection));
    return Outcome::Ok;
}

bool RiskLimiter::mayUseRedis()
{
    std::int64_t retryAt = retryAtMs_;
    if (retryAt == 0)
    {
        return true;
    }
    const std::int64_t now = steadyNowMs();
    // Only the thread that moves the deadline probes Redis; the others keep
    // using the fallback without waiting.
    return now >= retryAt && retryAtMs_.compare_exchange_strong(retryAt, now + config_.redisRetryMs);
}

Decision RiskLimiter::fallback(const std::string &client, bool isLogin)
{
    fallbacks_++;
    const auto now = std::chrono::steady_clock::now();

    RateLimitResult result = localBase_->allow(client, now);
    if (result.allowed && isLogin)
    {
        const RateLimitResult login = localLogin_->allow(client, now);
        if (login.allowed)
        {
            result.remaining = std::min(result.remaining, login.remaining);
        }
        else
        {
            result = login;
        }
    }

    Decision decision;
    decision.allowed = result.allowed;
    decision.remaining = result.remaining;
    decision.retryAfter = result.retryAfter;
    decision.usedFallback = true;
    return decision;
}

Decision RiskLimiter::decide(const std::string &client, bool isLogin)
{
    if (mayUseRedis())
    {
        Decision decision;
        Outcome outcome = evaluate(client, isLogin, decision);
        if (outcome == Outcome::Stale)
        {
            {
                std::lock_guard<std::mutex> lock(poolMutex_);
                idle_.clear(); // the other idle connections are closed as well
            }
            outcome = evaluate(client, isLogin, decision);
        }
        if (outcome == Outcome::Ok)
        {
            retryAtMs_ = 0;
            return decision;
        }

        redisErrors_++;
        retryAtMs_ = steadyNowMs() + config_.redisRetryMs;
        std::lock_guard<std::mutex> lock(poolMutex_);
        idle_.clear();
    }
    return fallback(client, isLogin);
}

} // namespace riskgate
