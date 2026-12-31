# The C++ gateway. Build context: the repository root.
FROM ubuntu:24.04 AS build
RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends ca-certificates cmake g++ git make \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY . .
# hiredis is linked statically, so the image needs nothing but the program.
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DRL_BUILD_BENCHMARKS=OFF -DBUILD_SHARED_LIBS=OFF \
    && cmake --build build -j4 --target riskgate_gateway gateway_unit_test \
    && ./build/gateway_unit_test

FROM ubuntu:24.04
COPY --from=build /src/build/riskgate_gateway /usr/local/bin/
USER nobody
EXPOSE 8088
# The image has no curl; bash can open the connection itself.
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --start-interval=1s CMD ["bash", "-c", \
    "exec 3<>/dev/tcp/127.0.0.1/8088 && printf 'GET /__gateway/health HTTP/1.0\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q ' 200 '"]
CMD ["riskgate_gateway"]
