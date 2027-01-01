#include "config.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <sstream>
#include <stdexcept>

namespace riskgate
{

namespace
{

class Reader
{
public:
    explicit Reader(const EnvLookup &env) : env_(env) {}

    void text(const char *name, std::string &out) const
    {
        if (const char *value = env_(name))
        {
            if (!*value)
            {
                throw std::invalid_argument(std::string(name) + " must not be empty");
            }
            out = value;
        }
    }

    void integer(const char *name, long min, long max, long &out) const
    {
        const char *value = env_(name);
        if (!value)
        {
            return;
        }
        std::size_t used = 0;
        long parsed = 0;
        try
        {
            parsed = std::stol(value, &used);
        }
        catch (const std::exception &)
        {
            used = 0;
        }
        if (used == 0 || value[used] != '\0' || parsed < min || parsed > max)
        {
            throw std::invalid_argument(std::string(name) + " must be a whole number from " + std::to_string(min) +
                                        " to " + std::to_string(max) + ", got '" + value + "'");
        }
        out = parsed;
    }

    void integer(const char *name, long min, long max, int &out) const
    {
        long value = out;
        integer(name, min, max, value);
        out = static_cast<int>(value);
    }

    void number(const char *name, double min, double max, double &out) const
    {
        const char *value = env_(name);
        if (!value)
        {
            return;
        }
        std::size_t used = 0;
        double parsed = 0;
        try
        {
            parsed = std::stod(value, &used);
        }
        catch (const std::exception &)
        {
            used = 0;
        }
        // Written so that NaN is rejected too.
        if (used == 0 || value[used] != '\0' || !(parsed >= min && parsed <= max))
        {
            std::ostringstream message;
            message << name << " must be a number from " << min << " to " << max << ", got '" << value << "'";
            throw std::invalid_argument(message.str());
        }
        out = parsed;
    }

private:
    const EnvLookup &env_;
};

void requireStricter(const char *stricterName, const TierLimit &stricter, const char *looserName,
                     const TierLimit &looser)
{
    if (stricter.capacity > looser.capacity || stricter.rate >= looser.rate)
    {
        std::ostringstream message;
        message << stricterName << " (capacity " << stricter.capacity << ", rate " << stricter.rate
                << "/s) must be stricter than " << looserName << " (capacity " << looser.capacity << ", rate "
                << looser.rate << "/s)";
        throw std::invalid_argument(message.str());
    }
}

} // namespace

const char *modeName(Mode mode)
{
    switch (mode)
    {
    case Mode::Passthrough:
        return "passthrough";
    case Mode::Conventional:
        return "conventional";
    default:
        return "adaptive";
    }
}

Config loadConfig(const EnvLookup &env)
{
    Config config;
    Reader read(env);

    read.text("GATEWAY_HOST", config.listenHost);
    read.integer("GATEWAY_PORT", 1, 65535, config.listenPort);
    read.text("UPSTREAM_HOST", config.upstreamHost);
    read.integer("UPSTREAM_PORT", 1, 65535, config.upstreamPort);
    read.integer("UPSTREAM_TIMEOUT_MS", 10, 600000, config.upstreamTimeoutMs);
    read.integer("WORKER_THREADS", 1, 1024, config.workerThreads);
    read.integer("REQUEST_TIMEOUT_MS", 100, 600000, config.requestTimeoutMs);
    config.maxConnectionsPerClient = std::max(1, config.workerThreads / 2);
    read.integer("MAX_CONNECTIONS_PER_CLIENT", 1, 1000000, config.maxConnectionsPerClient);

    if (const char *value = env("TRUSTED_PROXIES"))
    {
        std::istringstream list(value);
        std::string item;
        while (std::getline(list, item, ','))
        {
            item.erase(0, item.find_first_not_of(" \t"));
            item.erase(item.find_last_not_of(" \t") + 1);
            if (!item.empty())
            {
                config.trustedProxies.push_back(item);
            }
        }
    }

    std::string mode = modeName(config.mode);
    read.text("GATEWAY_MODE", mode);
    if (mode == "passthrough")
    {
        config.mode = Mode::Passthrough;
    }
    else if (mode == "conventional")
    {
        config.mode = Mode::Conventional;
    }
    else if (mode == "adaptive")
    {
        config.mode = Mode::Adaptive;
    }
    else
    {
        throw std::invalid_argument("GATEWAY_MODE must be passthrough, conventional or adaptive, got '" + mode + "'");
    }

    // A bucket that holds less than one token could never allow a request.
    read.number("BASE_CAPACITY", 1, 1e9, config.normal.capacity);
    read.number("BASE_RATE", 0.001, 1e9, config.normal.rate);
    read.number("LOGIN_CAPACITY", 1, 1e9, config.login.capacity);
    read.number("LOGIN_RATE", 0.001, 1e9, config.login.rate);
    read.text("LOGIN_PATH", config.loginPath);
    config.throttle.rate = 0.25 * config.normal.rate;

    requireStricter("THROTTLE", config.throttle, "NORMAL", config.normal);
    requireStricter("RESTRICT", config.restricted, "THROTTLE", config.throttle);

    read.text("REDIS_HOST", config.redisHost);
    read.integer("REDIS_PORT", 1, 65535, config.redisPort);
    read.text("REDIS_PREFIX", config.redisPrefix);
    read.integer("REDIS_TIMEOUT_MS", 1, 60000, config.redisTimeoutMs);
    read.integer("REDIS_RETRY_MS", 1, 600000, config.redisRetryMs);

    long queueCapacity = static_cast<long>(config.eventQueueCapacity);
    read.integer("EVENT_QUEUE_CAPACITY", 1, 10000000, queueCapacity);
    config.eventQueueCapacity = static_cast<std::size_t>(queueCapacity);
    read.integer("EVENT_STREAM_MAXLEN", 1, 100000000, config.eventStreamMaxLen);

    return config;
}

Config loadConfig()
{
    return loadConfig([](const char *name) { return std::getenv(name); });
}

} // namespace riskgate
