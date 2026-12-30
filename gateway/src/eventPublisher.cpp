#include "eventPublisher.h"

#include <algorithm>
#include <chrono>
#include <iterator>

#include "hiredis.h"

namespace riskgate
{

namespace
{

constexpr auto flushInterval = std::chrono::milliseconds(100);
constexpr auto reconnectDelay = std::chrono::milliseconds(500);
constexpr std::size_t wakeBatch = 200;
constexpr std::size_t maxBatch = 1000;
constexpr timeval redisTimeout{0, 500000}; // background only, so it can be patient

} // namespace

EventPublisher::EventPublisher(const Config &config) : config_(config), streamKey_(config.redisPrefix + "events")
{
    thread_ = std::thread([this] { run(); });
}

EventPublisher::~EventPublisher()
{
    {
        std::lock_guard<std::mutex> lock(mutex_);
        stopping_ = true;
    }
    wake_.notify_all();
    thread_.join();
    disconnect();
}

void EventPublisher::push(Event event)
{
    bool wake = false;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (queue_.size() >= config_.eventQueueCapacity)
        {
            dropped_++;
            return;
        }
        queue_.push_back(std::move(event));
        wake = queue_.size() == wakeBatch;
    }
    if (wake)
    {
        wake_.notify_one();
    }
}

std::size_t EventPublisher::queueSize() const
{
    std::lock_guard<std::mutex> lock(mutex_);
    return queue_.size();
}

void EventPublisher::disconnect()
{
    if (context_)
    {
        redisFree(context_);
        context_ = nullptr;
    }
}

bool EventPublisher::ensureConnected()
{
    if (context_)
    {
        return true;
    }
    context_ = redisConnectWithTimeout(config_.redisHost.c_str(), config_.redisPort, redisTimeout);
    if (!context_ || context_->err || redisSetTimeout(context_, redisTimeout) != REDIS_OK)
    {
        disconnect();
        return false;
    }
    return true;
}

std::size_t EventPublisher::send(const std::vector<Event> &batch)
{
    const std::string maxLen = std::to_string(config_.eventStreamMaxLen);

    for (const Event &event : batch)
    {
        const std::string fields[] = {"XADD",     streamKey_,        "MAXLEN", "~",
                                      maxLen,     "*",
                                      "rid",      event.requestId,
                                      "ts",       std::to_string(event.timestampMs),
                                      "ip",       event.client,
                                      "method",   event.method,
                                      "tpl",      event.tpl,
                                      "path_h",   event.pathHash,
                                      "obj_id",   event.objectId,
                                      "status",   std::to_string(event.status),
                                      "decision", event.allowed ? "allow" : "deny",
                                      "tier",     tierName(event.tier),
                                      "lat_us",   std::to_string(event.latencyUs)};
        constexpr std::size_t count = std::size(fields);
        const char *values[count];
        std::size_t lengths[count];
        for (std::size_t i = 0; i < count; i++)
        {
            values[i] = fields[i].data();
            lengths[i] = fields[i].size();
        }
        if (redisAppendCommandArgv(context_, static_cast<int>(count), values, lengths) != REDIS_OK)
        {
            disconnect();
            return 0;
        }
    }

    std::size_t stored = 0;
    for (std::size_t i = 0; i < batch.size(); i++)
    {
        void *reply = nullptr;
        if (redisGetReply(context_, &reply) != REDIS_OK)
        {
            disconnect(); // replies still outstanding belong to this batch
            return stored;
        }
        if (static_cast<redisReply *>(reply)->type == REDIS_REPLY_STRING)
        {
            stored++;
        }
        freeReplyObject(reply);
    }
    return stored;
}

void EventPublisher::run()
{
    std::vector<Event> batch;
    while (true)
    {
        bool stopping = false;
        batch.clear();
        {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_.wait_for(lock, flushInterval, [this] { return stopping_ || queue_.size() >= wakeBatch; });
            stopping = stopping_;
            if (queue_.empty())
            {
                if (stopping)
                {
                    return;
                }
                continue;
            }
        }

        // Connect before taking events, so that a short outage leaves them in
        // the queue instead of losing them.
        if (!ensureConnected())
        {
            std::unique_lock<std::mutex> lock(mutex_);
            if (stopping)
            {
                dropped_ += queue_.size();
                queue_.clear();
                return;
            }
            wake_.wait_for(lock, reconnectDelay, [this] { return stopping_; });
            continue;
        }

        {
            std::lock_guard<std::mutex> lock(mutex_);
            const std::size_t count = std::min(queue_.size(), maxBatch);
            batch.assign(std::make_move_iterator(queue_.begin()), std::make_move_iterator(queue_.begin() + count));
            queue_.erase(queue_.begin(), queue_.begin() + count);
        }

        const std::size_t stored = send(batch);
        published_ += stored;
        dropped_ += batch.size() - stored;
    }
}

} // namespace riskgate
