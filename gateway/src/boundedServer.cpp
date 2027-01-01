#include "boundedServer.h"

#include <algorithm>
#include <chrono>
#include <string_view>

#include <sys/socket.h>

#include "requestIdentity.h"

namespace riskgate
{

bool hasValidLength(const httplib::Request &req)
{
    for (const auto &[name, value] : req.headers)
    {
        if (httplib::detail::case_ignore::equal(name, "Content-Length") &&
            (value.empty() || value.find_first_not_of("0123456789") != std::string::npos))
        {
            return false;
        }
    }
    return true;
}

BoundedServer::BoundedServer(const Config &config)
    : requestTimeoutMs_(config.requestTimeoutMs), maxConnectionsPerClient_(config.maxConnectionsPerClient)
{
    set_trusted_proxies(config.trustedProxies);
}

bool BoundedServer::openConnection(const std::string &client)
{
    std::lock_guard<std::mutex> lock(mutex_);
    int &open = connections_[client];
    if (open >= maxConnectionsPerClient_)
    {
        return false;
    }
    open++;
    return true;
}

void BoundedServer::closeConnection(const std::string &client)
{
    std::lock_guard<std::mutex> lock(mutex_);
    const auto it = connections_.find(client);
    if (--it->second == 0)
    {
        connections_.erase(it);
    }
}

void BoundedServer::identifyClient(httplib::Request &req) const
{
    // Several lines mean the same as one line with all values in this order.
    std::string addresses;
    for (const auto &[name, value] : req.headers)
    {
        if (httplib::detail::case_ignore::equal(name, "X-Forwarded-For"))
        {
            addresses += addresses.empty() ? value : "," + value;
        }
    }
    const std::string client = httplib::get_client_ip(addresses, trusted_proxies_);
    if (!client.empty())
    {
        req.remote_addr = client;
    }
}

// Follows httplib::Server::process_and_close_socket() of the version in external/.
bool BoundedServer::process_and_close_socket(socket_t sock)
{
    std::string peer;
    std::string local;
    int peerPort = 0;
    int localPort = 0;
    httplib::detail::get_remote_ip_and_port(sock, peer, peerPort);
    httplib::detail::get_local_ip_and_port(sock, local, localPort);

    const bool trusted = std::find(trusted_proxies_.begin(), trusted_proxies_.end(), peer) != trusted_proxies_.end();
    const std::string client = clientKey(peer);
    if (!trusted && !openConnection(client))
    {
        refusedConnections_++;
        constexpr std::string_view answer = "HTTP/1.1 503 Service Unavailable\r\n"
                                            "Connection: close\r\n"
                                            "Retry-After: 1\r\n"
                                            "Content-Type: application/json\r\n"
                                            "Content-Length: 32\r\n"
                                            "\r\n"
                                            "{\"error\":\"too_many_connections\"}";
        static_assert(answer.ends_with("}") && answer.size() - answer.find("\r\n\r\n") - 4 == 32);
        // Never wait here, or refused connections would occupy the threads after all.
        [[maybe_unused]] const ssize_t sent = ::send(sock, answer.data(), answer.size(), MSG_DONTWAIT | MSG_NOSIGNAL);
        httplib::detail::shutdown_socket(sock);
        httplib::detail::close_socket(sock);
        return false;
    }

    const bool result = httplib::detail::process_server_socket_core(
        svr_sock_, sock, keep_alive_max_count_, keep_alive_timeout_sec_,
        [&](bool closeConnection, bool &connectionClosed) {
            // The first bytes of a request are there, so its time starts now.
            httplib::detail::SocketStream stream(sock, read_timeout_sec_, read_timeout_usec_, write_timeout_sec_,
                                                 write_timeout_usec_, requestTimeoutMs_,
                                                 std::chrono::steady_clock::now());
            stream.set_readable_hint();

            // httplib calls this once the headers are complete and valid. After
            // other requests, and after an upgrade request, whose body it never
            // reads, the position in the stream is not certain.
            bool reusable = false;
            const auto prepare = [&](httplib::Request &req) {
                reusable = hasValidLength(req) && !httplib::detail::is_websocket_upgrade(req);
                if (trusted)
                {
                    identifyClient(req);
                }
            };
            const bool ok = process_request(stream, peer, peerPort, local, localPort, closeConnection,
                                            connectionClosed, prepare);
            connectionClosed = connectionClosed || !reusable;
            return ok;
        });

    httplib::detail::drain_and_close_socket(sock);
    if (!trusted)
    {
        closeConnection(client);
    }
    return result;
}

} // namespace riskgate
