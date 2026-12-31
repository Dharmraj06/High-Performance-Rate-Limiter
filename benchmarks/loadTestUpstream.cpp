// The API behind the gateway in load tests: a fixed 100-byte answer, as fast as
// possible. The gateway keeps one connection per worker open, so this needs at
// least as many threads; httplib's default of 8 would block the others.
#include "httplib.h"

#include <cstdlib>
#include <iostream>
#include <string>

int main(int argc, char **argv)
{
    if (argc != 2)
    {
        std::cerr << "Usage: load_test_upstream PORT\n";
        return 1;
    }
    httplib::Server server;
    server.new_task_queue = [] { return new httplib::ThreadPool(128, 128); };
    server.set_keep_alive_max_count(1000000000);
    server.set_keep_alive_timeout(60);
    server.set_tcp_nodelay(true);
    const std::string body = "{\"data\":\"" + std::string(89, 'x') + "\"}";
    server.Get(".*", [&body](const httplib::Request &, httplib::Response &res) {
        res.set_content(body, "application/json");
    });
    return server.listen("127.0.0.1", std::atoi(argv[1])) ? 0 : 1;
}
