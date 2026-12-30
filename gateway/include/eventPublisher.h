#pragma once

#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "config.h"
#include "tier.h"

struct redisContext;

namespace riskgate
{

// One request as seen by the gateway. Never contains bodies, credentials,
// query values or labels.
struct Event
{
    std::string requestId;
    std::int64_t timestampMs = 0; // arrival, wall clock
    std::string client;
    std::string method;
    std::string tpl;
    std::string pathHash;
    std::string objectId;
    int status = 0;
    bool allowed = true;
    Tier tier = Tier::Normal;
    std::int64_t latencyUs = 0;
};

// Sends events to the Redis stream from a background thread. push() never
// waits for Redis: when the queue is full the event is dropped and counted.
class EventPublisher
{
public:
    static constexpr const char *streamKey = "rg:events";

    explicit EventPublisher(const Config &config);
    ~EventPublisher(); // sends what is still queued, then stops
    EventPublisher(const EventPublisher &) = delete;
    EventPublisher &operator=(const EventPublisher &) = delete;

    void push(Event event);

    std::uint64_t publishedCount() const { return published_; }
    std::uint64_t droppedCount() const { return dropped_; }
    std::size_t queueSize() const;

private:
    void run();
    bool ensureConnected();
    void disconnect();
    std::size_t send(const std::vector<Event> &batch); // returns how many were stored

    const Config config_;

    mutable std::mutex mutex_;
    std::condition_variable wake_;
    std::deque<Event> queue_;
    bool stopping_ = false;

    redisContext *context_ = nullptr; // used by the background thread only
    std::atomic<std::uint64_t> published_{0};
    std::atomic<std::uint64_t> dropped_{0};
    std::thread thread_;
};

} // namespace riskgate
