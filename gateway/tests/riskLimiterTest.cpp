// Needs RiskGate's Redis (scripts/dev_up.sh). Uses unique client names and
// removes the keys it creates.
#include <arpa/inet.h>
#include <atomic>
#include <chrono>
#include <cmath>
#include <string>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>
#include <vector>

#include "hiredis.h"
#include "redisPort.h"
#include "riskLimiter.h"
#include "testCheck.h"

using namespace riskgate;
using Clock = std::chrono::steady_clock;

namespace
{

redisContext *redis = nullptr;
int clientNumber = 0;
std::vector<std::string> clients;

std::string newClient()
{
    static const std::string prefix =
        "test-" + std::to_string(getpid()) + "-" + std::to_string(Clock::now().time_since_epoch().count()) + "-";
    clients.push_back(prefix + std::to_string(clientNumber++));
    return clients.back();
}

long long integer(const std::string &command)
{
    auto *reply = static_cast<redisReply *>(redisCommand(redis, command.c_str()));
    const long long value = reply && reply->type == REDIS_REPLY_INTEGER ? reply->integer : -999;
    freeReplyObject(reply);
    return value;
}

void run(const std::string &command)
{
    freeReplyObject(redisCommand(redis, command.c_str()));
}

void setTier(const std::string &client, const std::string &tier)
{
    run("SET rg:risk:" + client + " " + tier + " EX 60");
}

Config testConfig()
{
    Config config;
    config.redisPort = redisPortFromEnv();
    config.redisTimeoutMs = 1000; // a busy machine must not turn this into a fallback test
    config.normal = {8, 0.5};     // slow refill, so the counts below are exact
    config.throttle = {5, 0.125};
    return config;
}

int countAllowed(RiskLimiter &limiter, const std::string &client, int requests, bool isLogin = false)
{
    int allowed = 0;
    for (int i = 0; i < requests; i++)
    {
        allowed += limiter.decide(client, isLogin).allowed ? 1 : 0;
    }
    return allowed;
}

void testTiers()
{
    RiskLimiter limiter(testConfig());

    const std::string normal = newClient();
    CHECK_EQUAL(limiter.decide(normal, false).remaining, 7);
    CHECK_EQUAL(countAllowed(limiter, normal, 20), 7);
    CHECK(limiter.decide(normal, false).retryAfter >= 1);
    CHECK(limiter.decide(normal, false).retryAfter <= 2);

    const std::string throttled = newClient();
    setTier(throttled, "THROTTLE");
    CHECK(limiter.decide(throttled, false).tier == Tier::Throttle);
    CHECK_EQUAL(countAllowed(limiter, throttled, 20), 4);

    const std::string restricted = newClient();
    setTier(restricted, "RESTRICT");
    CHECK_EQUAL(countAllowed(limiter, restricted, 20), 2);
    const Decision refused = limiter.decide(restricted, false);
    CHECK(refused.tier == Tier::Restrict);
    CHECK(refused.retryAfter >= 9 && refused.retryAfter <= 10);

    // Unknown or malformed tiers mean NORMAL.
    const std::string invalid = newClient();
    setTier(invalid, "BANNED");
    CHECK_EQUAL(countAllowed(limiter, invalid, 20), 8);
    const std::string wrongType = newClient();
    run("LPUSH rg:risk:" + wrongType + " RESTRICT");
    CHECK_EQUAL(countAllowed(limiter, wrongType, 20), 8);

    CHECK_EQUAL(limiter.fallbackCount(), std::uint64_t(0));
}

void testTierChange()
{
    RiskLimiter limiter(testConfig());
    const std::string client = newClient();
    CHECK_EQUAL(countAllowed(limiter, client, 1), 1); // 7 tokens left

    setTier(client, "RESTRICT"); // saved-up tokens must not survive
    CHECK_EQUAL(countAllowed(limiter, client, 20), 2);

    run("DEL rg:risk:" + client); // release does not hand out a full bucket either
    CHECK(countAllowed(limiter, client, 20) <= 1);
}

void testConventionalModeIgnoresTiers()
{
    Config config = testConfig();
    config.mode = Mode::Conventional;
    RiskLimiter limiter(config);
    const std::string client = newClient();
    setTier(client, "RESTRICT");
    CHECK_EQUAL(countAllowed(limiter, client, 20), 8);
}

void testLoginBucket()
{
    Config config = testConfig();
    config.login = {3, 0.05};
    RiskLimiter limiter(config);

    const std::string client = newClient();
    CHECK_EQUAL(countAllowed(limiter, client, 10, true), 3);
    const Decision refused = limiter.decide(client, true);
    CHECK(refused.retryAfter >= 15 && refused.retryAfter <= 20); // waits for the login bucket
    // Refused logins took nothing from the base bucket: 8 - 3 = 5 are left.
    CHECK_EQUAL(countAllowed(limiter, client, 20, false), 5);

    // The reverse: an empty base bucket must not use up login tokens.
    const std::string other = newClient();
    CHECK_EQUAL(countAllowed(limiter, other, 20, false), 8);
    CHECK_EQUAL(countAllowed(limiter, other, 5, true), 0);
    run("DEL rg:tb:" + other);
    CHECK_EQUAL(countAllowed(limiter, other, 10, true), 3);
}

void testExpiryFollowsTier()
{
    RiskLimiter limiter(testConfig());
    const std::string client = newClient();
    limiter.decide(client, false);
    CHECK_EQUAL(integer("TTL rg:tb:" + client), 32LL); // 2 x 8 / 0.5
    setTier(client, "RESTRICT");
    limiter.decide(client, false);
    CHECK_EQUAL(integer("TTL rg:tb:" + client), 40LL); // 2 x 2 / 0.1

    Config fast = testConfig();
    fast.normal = {8, 100};
    fast.throttle = {5, 25};
    RiskLimiter fastLimiter(fast);
    const std::string quick = newClient();
    fastLimiter.decide(quick, false);
    CHECK_EQUAL(integer("TTL rg:tb:" + quick), 10LL); // never below 10 s
}

void testRefill()
{
    Config config = testConfig();
    config.normal = {2, 5};
    config.throttle = {2, 1.25};
    RiskLimiter limiter(config);

    // As in redisTokenBucketLimiterTest: repeat if the wall clock was stepped.
    for (int attempt = 0; attempt < 5; attempt++)
    {
        const std::string client = newClient();
        const auto steady = Clock::now();
        const auto wall = std::chrono::system_clock::now();
        const int before = countAllowed(limiter, client, 3);
        std::this_thread::sleep_for(std::chrono::milliseconds(300));
        const int after = countAllowed(limiter, client, 3);
        const std::chrono::duration<double> drift =
            (std::chrono::system_clock::now() - wall) - (Clock::now() - steady);
        if (std::abs(drift.count()) < 0.02)
        {
            CHECK_EQUAL(before, 2);
            CHECK_EQUAL(after, 1);
            return;
        }
    }
    CHECK(!"no attempt without a wall clock step");
}

void testConcurrency()
{
    Config config = testConfig();
    config.normal = {100, 0.5};
    RiskLimiter first(config), second(config); // two gateways sharing one Redis
    const std::string client = newClient();

    std::atomic<int> allowed{0};
    std::vector<std::thread> threads;
    for (int i = 0; i < 8; i++)
    {
        threads.emplace_back([&, i] { allowed += countAllowed(i % 2 ? first : second, client, 100); });
    }
    for (std::thread &thread : threads)
    {
        thread.join();
    }
    CHECK(allowed >= 100 && allowed <= 102); // at most 1 token refills per 2 s
    CHECK_EQUAL(first.fallbackCount() + second.fallbackCount(), std::uint64_t(0));
}

void testScriptCacheCleared()
{
    RiskLimiter limiter(testConfig());
    const std::string client = newClient();
    CHECK_EQUAL(countAllowed(limiter, client, 2), 2);
    run("SCRIPT FLUSH");
    CHECK_EQUAL(countAllowed(limiter, client, 20), 6);
    CHECK_EQUAL(limiter.fallbackCount(), std::uint64_t(0));
}

void testFallback()
{
    // Accepts connections but never answers, like a stalled Redis.
    const int silent = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    socklen_t length = sizeof(address);
    CHECK(bind(silent, reinterpret_cast<sockaddr *>(&address), length) == 0 && listen(silent, 16) == 0);
    getsockname(silent, reinterpret_cast<sockaddr *>(&address), &length);

    Config config = testConfig();
    config.redisPort = ntohs(address.sin_port);
    config.redisTimeoutMs = 50;
    config.redisRetryMs = 60000; // one attempt only
    config.login = {3, 0.05};
    RiskLimiter stalled(config);

    const auto start = Clock::now();
    CHECK(stalled.decide("client", false).usedFallback);
    const auto first = Clock::now() - start;
    CHECK(first >= std::chrono::milliseconds(45) && first < std::chrono::milliseconds(150));

    const auto later = Clock::now();
    CHECK_EQUAL(countAllowed(stalled, "client", 20), 7); // the conventional limit still holds
    CHECK(Clock::now() - later < std::chrono::milliseconds(20)); // and Redis is not waited for
    CHECK_EQUAL(countAllowed(stalled, "login client", 6, true), 3);
    CHECK_EQUAL(stalled.redisErrorCount(), std::uint64_t(1));
    CHECK(!stalled.redisAvailable());
    close(silent);

    // Nothing listens on this port any more.
    RiskLimiter refusedConnection(config);
    CHECK(refusedConnection.decide("client", false).usedFallback);
}

} // namespace

int main()
{
    const int port = redisPortFromEnv();
    redis = redisConnect("127.0.0.1", port);
    if (!redis || redis->err)
    {
        std::cerr << "Error: no Redis on 127.0.0.1:" << port << ". Run scripts/dev_up.sh first." << std::endl;
        return 1;
    }

    testTiers();
    testTierChange();
    testConventionalModeIgnoresTiers();
    testLoginBucket();
    testExpiryFollowsTier();
    testRefill();
    testConcurrency();
    testScriptCacheCleared();
    testFallback();

    for (const std::string &client : clients)
    {
        run("DEL rg:tb:" + client + " rg:tb:login:" + client + " rg:risk:" + client);
    }
    redisFree(redis);
    return testResult("risk limiter test");
}
