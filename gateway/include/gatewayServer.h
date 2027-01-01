#pragma once

#include <atomic>
#include <cstdint>
#include <string>

#include "boundedServer.h"
#include "config.h"
#include "eventPublisher.h"
#include "httplib.h"
#include "riskLimiter.h"

namespace riskgate
{

// Reverse proxy: identifies the client, applies the limit, forwards allowed
// requests to the upstream and records one event per request.
//
// Not supported, and answered with an error instead of being forwarded wrongly:
// WebSockets (501), multipart bodies (415), bodies over 1 MB (413) and paths
// over 2048 characters (414). Range requests receive the full response,
// and the '?' of an empty query is dropped.
class GatewayServer
{
public:
    explicit GatewayServer(const Config &config);

    bool run();  // blocks; returns false if the address could not be used
    void stop(); // may be called from another thread

private:
    httplib::Server::HandlerResponse beforeRouting(const httplib::Request &req, httplib::Response &res);
    void forward(const httplib::Request &req, httplib::Response &res);
    void afterResponse(const httplib::Response &res);
    std::string newRequestId();
    std::string metrics() const;

    const Config config_;
    const std::string loginKey_;
    const std::string loginTemplate_;
    RiskLimiter limiter_;
    EventPublisher publisher_;
    BoundedServer server_;

    const std::string requestIdPrefix_;
    std::atomic<std::uint64_t> requestCounter_{0};
    std::atomic<std::uint64_t> allowed_{0};
    std::atomic<std::uint64_t> refused_[3] = {}; // by tier
    std::atomic<std::uint64_t> upstreamErrors_{0};
};

} // namespace riskgate
