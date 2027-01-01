#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include <unordered_map>

#include "config.h"
#include "httplib.h"

namespace riskgate
{

// False if a Content-Length is not a plain number. httplib reads "+5" or "5, 5"
// as no body at all, so the body would be taken for the next request.
bool hasValidLength(const httplib::Request &req);

// httplib's server with what a gateway on a hostile network needs in addition.
// A connection occupies one worker thread, so without bounds a few slow ones
// would stop the gateway for everybody.
//
// - A request must arrive completely within config.requestTimeoutMs. httplib's
//   own read timeout starts again with every byte.
// - One address may hold at most config.maxConnectionsPerClient connections;
//   further ones get a 503. Trusted proxies are exempt, as they carry many clients.
// - All X-Forwarded-For lines of a trusted proxy are evaluated. httplib reads
//   only the first, which may come from the client.
// - After a request whose end is not certain, the connection is closed, so that
//   no part of it can be taken for the next request.
class BoundedServer : public httplib::Server
{
public:
    explicit BoundedServer(const Config &config);

    std::uint64_t refusedConnections() const { return refusedConnections_; }

private:
    bool process_and_close_socket(socket_t sock) override;
    bool openConnection(const std::string &client);
    void closeConnection(const std::string &client);
    void identifyClient(httplib::Request &req) const;

    const int requestTimeoutMs_;
    const int maxConnectionsPerClient_;
    std::atomic<std::uint64_t> refusedConnections_{0};
    std::mutex mutex_;
    std::unordered_map<std::string, int> connections_; // open ones, by client key
};

} // namespace riskgate
