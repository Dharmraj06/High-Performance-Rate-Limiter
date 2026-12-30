#pragma once

#include <iostream>

// Unlike assert, CHECK works in every build type and reports all failures.
inline int failedChecks = 0;

#define CHECK(condition)                                                                                               \
    do                                                                                                                 \
    {                                                                                                                  \
        if (!(condition))                                                                                              \
        {                                                                                                              \
            failedChecks++;                                                                                            \
            std::cerr << __FILE__ << ":" << __LINE__ << ": check failed: " << #condition << std::endl;                 \
        }                                                                                                              \
    } while (false)

#define CHECK_EQUAL(actual, expected)                                                                                  \
    do                                                                                                                 \
    {                                                                                                                  \
        const auto actualValue = (actual);                                                                             \
        const decltype(actualValue) expectedValue = (expected);                                                        \
        if (!(actualValue == expectedValue))                                                                           \
        {                                                                                                              \
            failedChecks++;                                                                                            \
            std::cerr << __FILE__ << ":" << __LINE__ << ": " << #actual << " is '" << actualValue                      \
                      << "', expected '" << expectedValue << "'" << std::endl;                                         \
        }                                                                                                              \
    } while (false)

inline int testResult(const char *name)
{
    if (failedChecks == 0)
    {
        std::cout << name << " passed" << std::endl;
        return 0;
    }
    std::cerr << name << ": " << failedChecks << " checks failed" << std::endl;
    return 1;
}
