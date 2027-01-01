#pragma once

#include <string>

namespace riskgate
{

struct RouteInfo
{
    std::string tpl;      // route template, e.g. /orders/{id}; printable ASCII, bounded length
    std::string objectId; // last numeric path segment, or empty
    std::string pathHash; // 64-bit FNV-1a hash of the full path, 16 hex digits
};

// Describes an already percent-decoded path (without query string). Repeated
// and trailing slashes are ignored, so /login and //login/ share a template.
RouteInfo describePath(const std::string &path);

// Equal for all spellings of a path that an API might treat as the same: an
// address in front (http://host/login), dot segments, other capitals, a path
// parameter or a zero byte at the end. Only for recognising the login path,
// where a wrong match costs little and a missed one would avoid the limit.
std::string loginKey(const std::string &path);

// The key a client is limited by: an IPv4 address, or the /64 network of an
// IPv6 address. Anything that is not an IP address shares the key "unknown".
std::string clientKey(const std::string &address);

} // namespace riskgate
