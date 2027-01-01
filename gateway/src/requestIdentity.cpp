#include "requestIdentity.h"

#include <algorithm>
#include <arpa/inet.h>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sstream>
#include <vector>

namespace riskgate
{

namespace
{

constexpr std::size_t maxTemplateLength = 128;
constexpr std::size_t maxObjectIdDigits = 18; // fits in a signed 64-bit integer
constexpr std::size_t minHexIdLength = 16;

bool isDigit(char c) { return c >= '0' && c <= '9'; }

bool isHexDigit(char c) { return isDigit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }

bool isNumber(const std::string &segment)
{
    for (char c : segment)
    {
        if (!isDigit(c))
        {
            return false;
        }
    }
    return !segment.empty();
}

bool isUuid(const std::string &segment)
{
    if (segment.size() != 36)
    {
        return false;
    }
    for (std::size_t i = 0; i < segment.size(); i++)
    {
        const bool dash = (i == 8 || i == 13 || i == 18 || i == 23);
        if (dash ? segment[i] != '-' : !isHexDigit(segment[i]))
        {
            return false;
        }
    }
    return true;
}

bool isLongHex(const std::string &segment)
{
    if (segment.size() < minHexIdLength)
    {
        return false;
    }
    for (char c : segment)
    {
        if (!isHexDigit(c))
        {
            return false;
        }
    }
    return true;
}

std::string hashPath(const std::string &path)
{
    std::uint64_t hash = 14695981039346656037ULL;
    for (unsigned char c : path)
    {
        hash ^= c;
        hash *= 1099511628211ULL;
    }
    char text[17];
    std::snprintf(text, sizeof(text), "%016llx", static_cast<unsigned long long>(hash));
    return text;
}

} // namespace

RouteInfo describePath(const std::string &path)
{
    RouteInfo info;
    std::string canonical; // path with single slashes and no trailing slash

    std::size_t pos = 0;
    while (pos < path.size())
    {
        std::size_t end = path.find('/', pos);
        if (end == std::string::npos)
        {
            end = path.size();
        }
        if (end > pos)
        {
            const std::string segment = path.substr(pos, end - pos);
            canonical += '/';
            canonical += segment;
            info.tpl += '/';

            if (isNumber(segment))
            {
                info.tpl += "{id}";
                info.objectId = segment.size() <= maxObjectIdDigits ? segment : "";
            }
            else if (isUuid(segment) || isLongHex(segment))
            {
                info.tpl += "{id}";
            }
            else
            {
                for (char c : segment)
                {
                    info.tpl += (c > ' ' && c < 127) ? c : '?';
                }
            }
        }
        pos = end + 1;
    }

    if (canonical.empty())
    {
        canonical = info.tpl = "/";
    }
    if (info.tpl.size() > maxTemplateLength)
    {
        info.tpl.resize(maxTemplateLength);
    }
    info.pathHash = hashPath(canonical);
    return info;
}

std::string loginKey(const std::string &path)
{
    std::string text = path;
    for (char &c : text)
    {
        c = c == '\\' ? '/' : (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c;
    }
    for (const char *scheme : {"http://", "https://"})
    {
        if (text.starts_with(scheme))
        {
            const std::size_t slash = text.find('/', std::strlen(scheme));
            text = slash == std::string::npos ? "/" : text.substr(slash);
            break;
        }
    }

    std::vector<std::string> segments;
    std::istringstream parts(text);
    std::string segment;
    while (std::getline(parts, segment, '/'))
    {
        // Everything from a path parameter or control character on is dropped.
        const auto end = std::find_if(segment.begin(), segment.end(),
                                      [](unsigned char c) { return c == ';' || c < ' ' || c == 127; });
        segment.erase(end, segment.end());
        segment.erase(segment.find_last_not_of(' ') + 1);
        if (segment == "..")
        {
            if (!segments.empty())
            {
                segments.pop_back();
            }
        }
        else if (!segment.empty() && segment != ".")
        {
            segments.push_back(segment);
        }
    }

    std::string normal;
    for (const std::string &s : segments)
    {
        normal += '/' + s;
    }
    return describePath(normal).tpl;
}

std::string clientKey(const std::string &address)
{
    char text[INET6_ADDRSTRLEN];

    in_addr v4{};
    if (inet_pton(AF_INET, address.c_str(), &v4) == 1)
    {
        return inet_ntop(AF_INET, &v4, text, sizeof(text));
    }

    in6_addr v6{};
    const std::string withoutZone = address.substr(0, address.find('%'));
    if (inet_pton(AF_INET6, withoutZone.c_str(), &v6) == 1)
    {
        if (IN6_IS_ADDR_V4MAPPED(&v6))
        {
            std::memcpy(&v4, v6.s6_addr + 12, sizeof(v4));
            return inet_ntop(AF_INET, &v4, text, sizeof(text));
        }
        std::memset(v6.s6_addr + 8, 0, 8);
        return std::string(inet_ntop(AF_INET6, &v6, text, sizeof(text))) + "/64";
    }

    return "unknown";
}

} // namespace riskgate
