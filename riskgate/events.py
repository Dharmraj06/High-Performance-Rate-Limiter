"""The event stream written by the C++ gateway (gateway/src/eventPublisher.cpp)."""

STREAM_KEY = "rg:events"

# Every stream entry has exactly these fields, all as text.
EVENT_FIELDS = (
    "rid", "ts", "ip", "method", "tpl", "path_h", "obj_id",
    "status", "decision", "tier", "lat_us",
)
