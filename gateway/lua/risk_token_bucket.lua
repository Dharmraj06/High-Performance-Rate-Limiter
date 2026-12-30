-- Reads the client's risk tier, refills its token bucket with that tier's
-- limits and takes one token, all atomically. Login requests also need a token
-- from a second bucket; no token is taken unless every needed bucket has one.
--
-- KEYS: 1 bucket, 2 risk tier, 3 login bucket
-- ARGV: 1 use tiers (1 or 0), 2 is login (1 or 0),
--       3-8 capacity and rate for NORMAL, THROTTLE, RESTRICT, 9-10 for login
-- Returns {allowed, remaining, retry after in seconds, tier, refusing bucket}

local EPSILON = 1e-9

local time = redis.call('TIME')
local now = tonumber(time[1]) + tonumber(time[2]) / 1000000

local tier = 'NORMAL'
if ARGV[1] == '1' then
    local value = redis.pcall('GET', KEYS[2])
    if value == 'THROTTLE' or value == 'RESTRICT' then
        tier = value
    end
end

local offset = 3
if tier == 'THROTTLE' then offset = 5 elseif tier == 'RESTRICT' then offset = 7 end

local function load(key, capacity, rate)
    local data = redis.call('HMGET', key, 'tokens', 'last_refill')
    local tokens, last = tonumber(data[1]), tonumber(data[2])
    if not tokens or not last then
        tokens = capacity
    else
        -- max(0, ...): the wall clock can be stepped back.
        tokens = math.min(capacity, tokens + math.max(0, now - last) * rate)
    end
    return { key = key, tokens = tokens, capacity = capacity, rate = rate }
end

local function save(bucket)
    redis.call('HSET', bucket.key, 'tokens', bucket.tokens, 'last_refill', now)
    -- The expiry must come from the limits in use. If it were shorter than the
    -- time to refill, a client could pause and come back to a full bucket.
    redis.call('EXPIRE', bucket.key, math.max(10, math.ceil(2 * bucket.capacity / bucket.rate)))
end

local base = load(KEYS[1], tonumber(ARGV[offset]), tonumber(ARGV[offset + 1]))
local buckets = { base }
if ARGV[2] == '1' then
    buckets[2] = load(KEYS[3], tonumber(ARGV[9]), tonumber(ARGV[10]))
end

local refused, retry = 'none', 0
for i, bucket in ipairs(buckets) do
    if bucket.tokens < 1 - EPSILON then
        local wait = math.ceil((1 - bucket.tokens) / bucket.rate - EPSILON)
        if wait > retry then
            retry = wait
            refused = (i == 1) and 'base' or 'login'
        end
    end
end

local remaining = math.huge
for _, bucket in ipairs(buckets) do
    if refused == 'none' then
        bucket.tokens = math.max(0, bucket.tokens - 1)
    end
    remaining = math.min(remaining, math.floor(bucket.tokens + EPSILON))
    save(bucket)
end

return { refused == 'none' and 1 or 0, refused == 'none' and remaining or 0, retry, tier, refused }
