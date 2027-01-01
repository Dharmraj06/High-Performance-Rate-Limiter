#include <map>
#include <stdexcept>
#include <string>

#include "config.h"
#include "requestIdentity.h"
#include "testCheck.h"

using namespace riskgate;

namespace
{

Config configFrom(const std::map<std::string, std::string> &values)
{
    return loadConfig([&values](const char *name) -> const char * {
        const auto it = values.find(name);
        return it == values.end() ? nullptr : it->second.c_str();
    });
}

std::string errorFrom(const std::map<std::string, std::string> &values)
{
    try
    {
        configFrom(values);
        return "";
    }
    catch (const std::invalid_argument &error)
    {
        return error.what();
    }
}

void testPaths()
{
    CHECK_EQUAL(describePath("/orders/1042").tpl, "/orders/{id}");
    CHECK_EQUAL(describePath("/orders/1042").objectId, "1042");
    CHECK_EQUAL(describePath("/users/7/orders/42").tpl, "/users/{id}/orders/{id}");
    CHECK_EQUAL(describePath("/users/7/orders/42").objectId, "42");
    CHECK_EQUAL(describePath("/items/123e4567-e89b-12d3-a456-426614174000").tpl, "/items/{id}");
    CHECK_EQUAL(describePath("/items/123e4567-e89b-12d3-a456-426614174000").objectId, "");
    CHECK_EQUAL(describePath("/f/0123456789abcdef0").tpl, "/f/{id}");
    CHECK_EQUAL(describePath("/f/abcdef").tpl, "/f/abcdef"); // short words are not IDs
    CHECK_EQUAL(describePath("/v2/products").tpl, "/v2/products");

    CHECK_EQUAL(describePath("/").tpl, "/");
    CHECK_EQUAL(describePath("").tpl, "/");
    CHECK_EQUAL(describePath("//login/").tpl, "/login");
    CHECK_EQUAL(describePath("//login/").pathHash, describePath("/login").pathHash);
    CHECK(describePath("/orders/1").pathHash != describePath("/orders/2").pathHash);
    CHECK_EQUAL(describePath("/orders/1").pathHash.size(), std::size_t(16));

    // An ID too long for a 64-bit number is still a template, without a number.
    CHECK_EQUAL(describePath("/orders/99999999999999999999").tpl, "/orders/{id}");
    CHECK_EQUAL(describePath("/orders/99999999999999999999").objectId, "");
    CHECK_EQUAL(describePath("/a\n\xff b").tpl, "/a???b");
    CHECK_EQUAL(describePath("/" + std::string(5000, 'x')).tpl.size(), std::size_t(128));
}

void testLoginKeys()
{
    for (const std::string &same :
         {std::string("/login"), std::string("/login/"), std::string("//login"), std::string("/./login"),
          std::string("/x/../login"), std::string("/../login"), std::string("/LOGIN"), std::string("/Login;v=1"),
          std::string("/login\0", 7), std::string("/login\0.js", 10), std::string("/login "), std::string("\\login"),
          std::string("http://a/login"), std::string("HTTPS://a:80/x/../login")})
    {
        CHECK_EQUAL(loginKey(same), "/login");
    }
    for (const char *other : {"/", "", "/login/help", "/a/login", "/logins", "/login/..", "http://login", "/login.html"})
    {
        CHECK(loginKey(other) != "/login");
    }
    CHECK_EQUAL(loginKey("/Users/7/login"), "/users/{id}/login"); // LOGIN_PATH may be a template
    CHECK_EQUAL(loginKey("/Users/{id}/login"), "/users/{id}/login");
}

void testClientKeys()
{
    CHECK_EQUAL(clientKey("10.20.0.17"), "10.20.0.17");
    CHECK_EQUAL(clientKey("::ffff:10.20.0.17"), "10.20.0.17");
    CHECK_EQUAL(clientKey("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), "2001:db8:1:2::/64");
    CHECK_EQUAL(clientKey("2001:db8:1:2::1"), clientKey("2001:0DB8:1:2:ffff::9"));
    CHECK(clientKey("2001:db8:1:2::1") != clientKey("2001:db8:1:3::1"));
    CHECK_EQUAL(clientKey("fe80::1%eth0"), "fe80::/64");
    CHECK_EQUAL(clientKey(""), "unknown");
    CHECK_EQUAL(clientKey("10.0.0.1:80"), "unknown");
    CHECK_EQUAL(clientKey("x} rg:risk:*"), "unknown");
}

void testConfig()
{
    const Config defaults = configFrom({});
    CHECK_EQUAL(defaults.redisPort, 6390);
    CHECK_EQUAL(defaults.throttle.rate, 0.75);
    CHECK(defaults.trustedProxies.empty());
    CHECK(defaults.mode == Mode::Adaptive);
    CHECK_EQUAL(defaults.maxConnectionsPerClient, 32);
    CHECK_EQUAL(configFrom({{"WORKER_THREADS", "16"}}).maxConnectionsPerClient, 8);
    CHECK_EQUAL(configFrom({{"WORKER_THREADS", "1"}}).maxConnectionsPerClient, 1);
    CHECK_EQUAL(configFrom({{"MAX_CONNECTIONS_PER_CLIENT", "5"}}).maxConnectionsPerClient, 5);

    const Config custom = configFrom({{"BASE_RATE", "8"},
                                      {"BASE_CAPACITY", "30"},
                                      {"GATEWAY_MODE", "conventional"},
                                      {"TRUSTED_PROXIES", " 10.0.0.1, ::1 ,"}});
    CHECK_EQUAL(custom.throttle.rate, 2.0);
    CHECK(custom.mode == Mode::Conventional);
    CHECK_EQUAL(custom.trustedProxies.size(), std::size_t(2));
    CHECK_EQUAL(custom.trustedProxies.at(0), "10.0.0.1");
    CHECK_EQUAL(custom.trustedProxies.at(1), "::1");

    CHECK(errorFrom({{"GATEWAY_PORT", "0"}}).find("GATEWAY_PORT") != std::string::npos);
    CHECK(errorFrom({{"GATEWAY_PORT", "80x"}}).find("80x") != std::string::npos);
    CHECK(!errorFrom({{"GATEWAY_PORT", ""}}).empty());
    CHECK(!errorFrom({{"BASE_RATE", "nan"}}).empty());
    CHECK(!errorFrom({{"BASE_RATE", "-1"}}).empty());
    CHECK(!errorFrom({{"BASE_CAPACITY", "0.5"}}).empty()); // could never allow a request
    CHECK(!errorFrom({{"GATEWAY_MODE", "Adaptive"}}).empty());
    CHECK(!errorFrom({{"REDIS_HOST", ""}}).empty());

    // A stricter tier must be stricter.
    CHECK(errorFrom({{"BASE_CAPACITY", "4"}}).find("THROTTLE") != std::string::npos);
    CHECK(errorFrom({{"BASE_RATE", "0.4"}}).find("RESTRICT") != std::string::npos);
}

} // namespace

int main()
{
    testPaths();
    testLoginKeys();
    testClientKeys();
    testConfig();
    return testResult("gateway unit test");
}
