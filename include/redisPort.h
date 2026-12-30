#pragma once

#include <cerrno>
#include <cstdlib>
#include <iostream>

// Redis port for the programs in this repository: REDIS_PORT if set, otherwise
// 6390. The default is deliberately not 6379, so that running a test, benchmark
// or the demo server never touches an unrelated Redis on the standard port.
// An invalid value stops the program instead of falling back to another port.
inline int redisPortFromEnv()
{
    const int defaultPort = 6390;

    const char *value = std::getenv("REDIS_PORT");
    if (!value)
    {
        return defaultPort;
    }

    char *end = nullptr;
    errno = 0;
    long port = std::strtol(value, &end, 10);

    if (errno != 0 || end == value || *end != '\0' || port < 1 || port > 65535)
    {
        std::cerr << "Error: REDIS_PORT must be a number from 1 to 65535, got '" << value << "'." << std::endl;
        std::exit(2);
    }

    return (int)port;
}
