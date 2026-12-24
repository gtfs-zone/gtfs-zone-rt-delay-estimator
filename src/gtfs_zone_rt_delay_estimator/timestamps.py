"""TIDES timestamps to and from epoch seconds."""

from datetime import UTC, datetime
from functools import lru_cache


def epoch(value: str | None) -> int | None:
    if not value:
        return None
    return int(datetime.fromisoformat(value).timestamp())


# One feed-day repeats the same few hundred thousand seconds in millions of rows.
@lru_cache(maxsize=300_000)
def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
