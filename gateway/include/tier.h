#pragma once

namespace riskgate
{

enum class Tier
{
    Normal,
    Throttle,
    Restrict
};

inline const char *tierName(Tier tier)
{
    switch (tier)
    {
    case Tier::Throttle:
        return "THROTTLE";
    case Tier::Restrict:
        return "RESTRICT";
    default:
        return "NORMAL";
    }
}

} // namespace riskgate
