#include <csignal>
#include <exception>
#include <iostream>
#include <locale>
#include <thread>

#include <pthread.h>

#include "gatewayServer.h"

int main()
{
    riskgate::Config config;
    try
    {
        config = riskgate::loadConfig();
    }
    catch (const std::exception &error)
    {
        std::cerr << "Configuration error: " << error.what() << std::endl;
        return 2;
    }

    // libstdc++ fills this character table on first use without locking, and
    // httplib compiles regular expressions on its worker threads.
    const auto &characters = std::use_facet<std::ctype<char>>(std::locale());
    for (int c = 1; c < 256; c++)
    {
        characters.narrow(static_cast<char>(c), '\0');
    }

    // Block the signals before any thread starts; one thread waits for them.
    sigset_t signals;
    sigemptyset(&signals);
    sigaddset(&signals, SIGINT);
    sigaddset(&signals, SIGTERM);
    pthread_sigmask(SIG_BLOCK, &signals, nullptr);

    bool listened = false;
    {
        riskgate::GatewayServer gateway(config);
        std::thread([&signals, &gateway] {
            int signal = 0;
            sigwait(&signals, &signal);
            gateway.stop();
        }).detach();

        std::cout << "RiskGate gateway on " << config.listenHost << ":" << config.listenPort << " -> "
                  << config.upstreamHost << ":" << config.upstreamPort << ", mode " << riskgate::modeName(config.mode)
                  << ", Redis " << config.redisHost << ":" << config.redisPort << ", base limit "
                  << config.normal.capacity << " + " << config.normal.rate << "/s, " << config.workerThreads
                  << " threads" << std::endl;
        listened = gateway.run();
    } // sends the remaining events

    if (!listened)
    {
        std::cerr << "Error: could not listen on " << config.listenHost << ":" << config.listenPort << std::endl;
        return 1;
    }
    return 0;
}
