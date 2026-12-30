"""The event stream written by the C++ gateway (gateway/src/eventPublisher.cpp)."""

from typing import NamedTuple

from riskgate.config import REDIS_PREFIX

STREAM_KEY = f"{REDIS_PREFIX}events"

# Every stream entry has exactly these fields, all as text.
EVENT_FIELDS = (
    "rid", "ts", "ip", "method", "tpl", "path_h", "obj_id",
    "status", "decision", "tier", "lat_us",
)


class Event(NamedTuple):
    """The part of an event that the risk service may use.

    The tier is left out on purpose: a score must not depend on earlier scores.
    """

    ts: int  # milliseconds
    client: str
    method: str
    template: str
    path_hash: str
    object_id: int | None
    status: int
    admitted: bool


def parse_event(fields: dict[str, str]) -> Event:
    """Raises KeyError or ValueError if the fields are not a valid event."""
    if fields["decision"] not in ("allow", "deny"):
        raise ValueError(f"Unknown decision {fields['decision']!r}")
    return Event(
        ts=int(fields["ts"]),
        client=fields["ip"],
        method=fields["method"],
        template=fields["tpl"],
        path_hash=fields["path_h"],
        object_id=int(fields["obj_id"]) if fields["obj_id"] else None,
        status=int(fields["status"]),
        admitted=fields["decision"] == "allow",
    )


def id_milliseconds(stream_id: str) -> int:
    return int(stream_id.split("-")[0])
