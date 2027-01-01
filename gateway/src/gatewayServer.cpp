#include "gatewayServer.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <memory>
#include <random>
#include <sstream>

#include "requestIdentity.h"

namespace riskgate
{

namespace
{

using Clock = std::chrono::steady_clock;
using httplib::Request;
using httplib::Response;
using HandlerResponse = httplib::Server::HandlerResponse;

constexpr std::size_t maxBodyBytes = 1024 * 1024;
constexpr std::size_t maxPathLength = CPPHTTPLIB_REGEX_ROUTE_PATH_MAX_LENGTH;
constexpr int keepAliveSeconds = 2; // an idle connection occupies a worker thread
constexpr const char *json = "application/json";

// What is known about the request the current worker thread is handling.
// httplib runs all callbacks of a request on one thread.
struct RequestContext
{
    bool active = false;
    bool bodyIsIntact = false; // read completely, or not at all so that httplib can skip it
    Clock::time_point start;
    Event event;
};
thread_local RequestContext context;

std::string randomHex()
{
    std::random_device source;
    char text[17];
    std::snprintf(text, sizeof(text), "%08x%08x", source(), source());
    return text;
}

bool equalsIgnoreCase(const std::string &a, const std::string &b)
{
    return httplib::detail::case_ignore::equal(a, b);
}

// Headers that concern one connection only, that the gateway sets itself, or in
// which a client could claim another address (see also X-Forwarded-For below).
bool isRequestHeaderForwarded(const std::string &name)
{
    for (const char *skipped : {"Connection", "Keep-Alive", "Proxy-Connection", "Transfer-Encoding", "TE", "Trailer",
                                "Upgrade", "Content-Length", "Expect", "X-Forwarded-For", "Range", "If-Range",
                                "Forwarded", "X-Real-IP", "X-Client-IP", "X-Cluster-Client-IP", "True-Client-IP",
                                "CF-Connecting-IP", "X-Original-Forwarded-For"})
    {
        if (equalsIgnoreCase(name, skipped))
        {
            return false;
        }
    }
    return true;
}

bool isResponseHeaderForwarded(const std::string &name, bool isHead)
{
    for (const char *skipped : {"Connection", "Keep-Alive", "Proxy-Connection", "Transfer-Encoding", "TE", "Trailer",
                                "Upgrade", "X-Request-Id", "Accept-Ranges"})
    {
        if (equalsIgnoreCase(name, skipped))
        {
            return false;
        }
    }
    // httplib computes the length from the body, except for HEAD.
    return isHead || !equalsIgnoreCase(name, "Content-Length");
}

void setError(Response &res, int status, const char *code)
{
    res.status = status;
    res.set_content(std::string("{\"error\":\"") + code + "\"}", json);
}

bool isLoopback(const std::string &address)
{
    return address == "127.0.0.1" || address == "::1" || address == "::ffff:127.0.0.1";
}

} // namespace

GatewayServer::GatewayServer(const Config &config)
    : config_(config), loginKey_(loginKey(config.loginPath)), loginTemplate_(describePath(config.loginPath).tpl),
      limiter_(config), publisher_(config), server_(config), requestIdPrefix_(randomHex())
{
    const std::size_t threads = static_cast<std::size_t>(config_.workerThreads);
    server_.new_task_queue = [threads] { return new httplib::ThreadPool(threads, threads); };
    server_.set_keep_alive_timeout(keepAliveSeconds);
    server_.set_keep_alive_max_count(1000000);
    server_.set_payload_max_length(maxBodyBytes);
    server_.set_tcp_nodelay(true);

    server_.set_pre_routing_handler([this](const Request &req, Response &res) { return beforeRouting(req, res); });

    const char *anyPath = "[\\s\\S]*"; // unlike '.', this also matches an encoded line break
    const auto forwardHandler = [this](const Request &req, Response &res) { forward(req, res); };
    server_.Get(anyPath, forwardHandler); // also HEAD
    server_.Post(anyPath, forwardHandler);
    server_.Put(anyPath, forwardHandler);
    server_.Patch(anyPath, forwardHandler);
    server_.Delete(anyPath, forwardHandler);
    server_.Options(anyPath, forwardHandler);

    // httplib asks clients to disconnect after every 4xx and 5xx. Here those are
    // ordinary answers, and a new connection for each would distort latency. If
    // a body was read only in part, the rest could pass for another request.
    server_.set_post_routing_handler([](const Request &req, Response &res) {
        if (context.active && context.bodyIsIntact && !httplib::detail::is_websocket_upgrade(req) &&
            res.status != httplib::StatusCode::PayloadTooLarge_413 &&
            !equalsIgnoreCase(req.get_header_value("Connection"), "close") && req.version != "HTTP/1.0")
        {
            res.headers.erase("Connection");
        }
    });
    server_.set_logger([this](const Request &, const Response &res) { afterResponse(res); });
}

bool GatewayServer::run()
{
    return server_.listen(config_.listenHost, config_.listenPort);
}

void GatewayServer::stop()
{
    server_.wait_until_ready(); // otherwise a signal during startup would be lost
    server_.stop();
}

std::string GatewayServer::newRequestId()
{
    char counter[17];
    std::snprintf(counter, sizeof(counter), "%012llx", static_cast<unsigned long long>(++requestCounter_));
    return requestIdPrefix_ + counter;
}

HandlerResponse GatewayServer::beforeRouting(const Request &req, Response &res)
{
    context.active = false;

    if (req.path == "/__gateway/health")
    {
        res.set_content("{\"status\":\"ok\"}", json);
        return HandlerResponse::Handled;
    }
    if (req.path == "/__gateway/metrics")
    {
        // The socket peer or, behind a trusted proxy, the real client.
        if (isLoopback(req.remote_addr))
        {
            res.set_content(metrics(), "text/plain; version=0.0.4");
        }
        else
        {
            setError(res, 404, "not_found");
        }
        return HandlerResponse::Handled;
    }

    context.active = true;
    context.bodyIsIntact = false;
    context.start = Clock::now();
    Event &event = context.event;
    event = Event{};
    event.timestampMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::system_clock::now().time_since_epoch())
                            .count();
    event.requestId = newRequestId();
    event.client = clientKey(req.remote_addr);
    event.method = req.method;
    RouteInfo route = describePath(req.path);
    const bool isLogin = req.method == "POST" && loginKey(req.path) == loginKey_;
    event.tpl = isLogin ? loginTemplate_ : std::move(route.tpl);
    event.pathHash = std::move(route.pathHash);
    event.objectId = std::move(route.objectId);
    res.set_header("X-Request-Id", event.requestId);

    const auto refuse = [&res](int status, const char *code) {
        context.bodyIsIntact = true;
        setError(res, status, code);
        return HandlerResponse::Handled;
    };

    if (config_.mode != Mode::Passthrough)
    {
        const Decision decision = limiter_.decide(event.client, isLogin);
        event.allowed = decision.allowed;
        event.tier = decision.tier;
        res.set_header("X-RateLimit-Remaining", std::to_string(decision.remaining));
        if (!decision.allowed)
        {
            refused_[static_cast<int>(decision.tier)]++;
            res.set_header("Retry-After", std::to_string(std::max(1, decision.retryAfter)));
            return refuse(429, "rate_limited");
        }
    }
    allowed_++;

    if (!hasValidLength(req))
    {
        setError(res, 400, "invalid_content_length"); // and the connection is closed
        return HandlerResponse::Handled;
    }
    if (req.has_header("Upgrade") && equalsIgnoreCase(req.get_header_value("Upgrade"), "websocket"))
    {
        return refuse(501, "websocket_not_supported");
    }
    if (req.path.size() > maxPathLength)
    {
        return refuse(414, "path_too_long");
    }
    if (req.is_multipart_form_data())
    {
        return refuse(415, "multipart_not_supported");
    }
    return HandlerResponse::Unhandled;
}

void GatewayServer::forward(const Request &req, Response &res)
{
    context.bodyIsIntact = true;

    // One upstream connection per worker thread, kept open between requests.
    thread_local std::unique_ptr<httplib::Client> upstream;
    if (!upstream)
    {
        upstream = std::make_unique<httplib::Client>(config_.upstreamHost, config_.upstreamPort);
        const auto timeout = std::chrono::milliseconds(config_.upstreamTimeoutMs);
        upstream->set_connection_timeout(timeout);
        upstream->set_read_timeout(timeout);
        upstream->set_write_timeout(timeout);
        upstream->set_max_timeout(timeout); // in total; the read timeout starts again with every byte
        upstream->set_keep_alive(true);
        upstream->set_tcp_nodelay(true);
        upstream->set_path_encode(false); // the target is sent exactly as received
        upstream->set_decompress(false);
        upstream->set_follow_location(false);
    }

    Request out;
    out.method = req.method;
    out.path = req.target;
    out.body = req.body;
    for (const auto &[name, value] : req.headers)
    {
        if (isRequestHeaderForwarded(name))
        {
            out.headers.emplace(name, value);
        }
    }
    out.headers.emplace("X-Forwarded-For", req.remote_addr);

    const bool isHead = req.method == "HEAD";
    const bool mayRepeat = isHead || req.method == "GET";
    auto started = Clock::now();
    out.start_time_ = started; // set_max_timeout() counts from here
    auto result = upstream->send(out);
    auto timedOut = [&] {
        return result.error() == httplib::Error::Timeout || result.error() == httplib::Error::ConnectionTimeout ||
               Clock::now() - started >= std::chrono::milliseconds(config_.upstreamTimeoutMs * 9 / 10);
    };
    if (!result && mayRepeat && !timedOut() && result.error() != httplib::Error::Connection)
    {
        // The upstream may have closed the idle connection just as it was used.
        started = Clock::now();
        out.start_time_ = started;
        result = upstream->send(out);
    }

    if (!result)
    {
        upstreamErrors_++;
        timedOut() ? setError(res, 504, "upstream_timeout") : setError(res, 502, "upstream_unavailable");
        return;
    }

    res.status = result->status;
    for (const auto &[name, value] : result->headers)
    {
        if (isResponseHeaderForwarded(name, isHead))
        {
            res.headers.emplace(name, value);
        }
    }
    res.body = std::move(result->body);
}

void GatewayServer::afterResponse(const Response &res)
{
    if (!context.active)
    {
        return;
    }
    context.active = false;
    context.event.status = res.status;
    context.event.latencyUs =
        std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - context.start).count();
    publisher_.push(std::move(context.event));
}

std::string GatewayServer::metrics() const
{
    std::ostringstream out;
    const auto line = [&out](const char *name, const char *type, const char *help) {
        out << "# HELP " << name << ' ' << help << "\n# TYPE " << name << ' ' << type << '\n';
    };

    line("gateway_requests_allowed_total", "counter", "Requests that passed the limit");
    out << "gateway_requests_allowed_total " << allowed_ << '\n';
    line("gateway_requests_refused_total", "counter", "Requests answered with 429, by risk tier");
    for (Tier tier : {Tier::Normal, Tier::Throttle, Tier::Restrict})
    {
        out << "gateway_requests_refused_total{tier=\"" << tierName(tier) << "\"} "
            << refused_[static_cast<int>(tier)] << '\n';
    }
    line("gateway_connections_refused_total", "counter", "Connections over the limit per address, answered with 503");
    out << "gateway_connections_refused_total " << server_.refusedConnections() << '\n';
    line("gateway_limiter_fallback_total", "counter", "Decisions made by the in-memory fallback");
    out << "gateway_limiter_fallback_total " << limiter_.fallbackCount() << '\n';
    line("gateway_redis_errors_total", "counter", "Failed limiter calls to Redis");
    out << "gateway_redis_errors_total " << limiter_.redisErrorCount() << '\n';
    line("gateway_redis_available", "gauge", "1 if the limiter is using Redis");
    out << "gateway_redis_available " << (limiter_.redisAvailable() ? 1 : 0) << '\n';
    line("gateway_upstream_errors_total", "counter", "Requests answered with 502 or 504");
    out << "gateway_upstream_errors_total " << upstreamErrors_ << '\n';
    line("gateway_events_published_total", "counter", "Events stored in the Redis stream");
    out << "gateway_events_published_total " << publisher_.publishedCount() << '\n';
    line("gateway_events_dropped_total", "counter", "Events lost to a full queue or a Redis failure");
    out << "gateway_events_dropped_total " << publisher_.droppedCount() << '\n';
    line("gateway_event_queue_size", "gauge", "Events waiting to be sent");
    out << "gateway_event_queue_size " << publisher_.queueSize() << '\n';
    return out.str();
}

} // namespace riskgate
