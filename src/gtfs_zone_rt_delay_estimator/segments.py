"""Observed travel and dwell times, for methods that learn from other trips.

`Recent` holds one service day as it happens and `History` holds earlier days.
Both answer the same questions, keyed by a `Segment`: two consecutive stops of a
trip, in order, shared by every route that runs between them.
"""

from array import array
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator, Sequence
from typing import Any, Literal, NamedTuple

# (stop_id, stop_id of the next stop)
Segment = tuple[str, str]


class StopEvent(NamedTuple):
    """A vehicle arriving at or departing from a stop.

    run: the trip run, as in `Context.run`.
    stop_index: index into that trip's stops.
    time: when it happened. known_at: the fix that revealed it, never earlier.
    delay: seconds behind the schedule, None at an untimed stop.
    approx: interpolated between two fixes rather than seen at the stop.
    """

    run: int
    stop_index: int
    stop_id: str
    kind: Literal["arrival", "departure"]
    time: int
    known_at: int
    base_epoch: int
    delay: int | None
    approx: bool


class SegmentRun(NamedTuple):
    """One vehicle's trip over a segment, departure to arrival.

    scheduled: the timetable's seconds for it, None if either stop is untimed.
    base_epoch: the service day's start, so `departed - base_epoch` is the
    time of day on the schedule's clock.
    """

    departed: int
    arrived: int
    scheduled: int | None
    base_epoch: int

    @property
    def seconds(self) -> int:
        return self.arrived - self.departed


class Dwell(NamedTuple):
    """One vehicle's stay at a stop. 0 s when it was only seen passing."""

    arrived: int
    departed: int
    base_epoch: int

    @property
    def seconds(self) -> int:
        return self.departed - self.arrived


class Recent:
    """What the fleet did so far on one service day. Grows as fixes come in."""

    def __init__(self) -> None:
        self._events: defaultdict[int, list[StopEvent]] = defaultdict(list)
        self._runs: defaultdict[Segment, list[SegmentRun]] = defaultdict(list)
        self._dwells: defaultdict[str, list[Dwell]] = defaultdict(list)
        self._memo: defaultdict[Segment, dict[Hashable, Any]] = defaultdict(dict)

    def add(self, event: StopEvent) -> None:
        events = self._events[event.run]
        last = events[-1] if events else None
        events.append(event)
        if last is None:
            return
        if event.kind == "arrival":
            if last.kind == "departure" and last.stop_index + 1 == event.stop_index:
                scheduled = None
                if event.delay is not None and last.delay is not None:
                    scheduled = (event.time - event.delay) - (last.time - last.delay)
                segment = (last.stop_id, event.stop_id)
                self._runs[segment].append(
                    SegmentRun(last.time, event.time, scheduled, event.base_epoch)
                )
                self._memo.pop(segment, None)
        elif last.kind == "arrival" and last.stop_index == event.stop_index:
            self._dwells[event.stop_id].append(
                Dwell(last.time, event.time, event.base_epoch)
            )

    def events(self, run: int) -> Sequence[StopEvent]:
        """The stop events of one trip run, oldest first."""
        return self._events.get(run, ())

    def runs(self, segment: Segment) -> Sequence[SegmentRun]:
        """Completed runs of `segment`, in the order they became known."""
        return self._runs.get(segment, ())

    def dwells(self, stop_id: str) -> Sequence[Dwell]:
        """Completed stays at a stop, in the order they became known."""
        return self._dwells.get(stop_id, ())

    def memo[T](
        self,
        segment: Segment,
        key: Hashable,
        compute: Callable[[Sequence[SegmentRun]], T],
    ) -> T:
        """`compute(runs(segment))`, repeated only after a new run of the segment.

        key: tells apart what is computed, params included.
        """
        memo = self._memo[segment]
        if key not in memo:
            memo[key] = compute(self.runs(segment))
        return memo[key]


# A run with its segment, or a dwell with its stop_id.
Observed = tuple[Segment, SegmentRun] | tuple[str, Dwell]

_NO_SCHEDULE = -(2**31)
_EMPTY = array("q")


class History:
    """Runs and dwells of earlier service days. Never changes once built.

    `history.load_history` builds one from published packages.
    """

    def __init__(self, observed: Iterable[Observed] = ()) -> None:
        """observed: runs by segment and dwells by stop_id, oldest day first."""
        # Flat integers: weeks of a feed's runs as tuples would take gigabytes.
        self._runs: defaultdict[Any, array[int]] = defaultdict(lambda: array("q"))
        self._dwells: defaultdict[Any, array[int]] = defaultdict(lambda: array("q"))
        self._parts: tuple[History, ...] = (self,)
        self._memo: dict[Hashable, Any] = {}
        # Newest service day seen, by its start.
        self.latest_base: int | None = None
        for key, value in observed:
            if isinstance(value, SegmentRun):
                scheduled = value.scheduled
                if scheduled is None:
                    scheduled = _NO_SCHEDULE
                self._runs[key].extend((*value[:2], scheduled, value.base_epoch))
            else:
                self._dwells[key].extend(value)
            if self.latest_base is None or value.base_epoch > self.latest_base:
                self.latest_base = value.base_epoch

    @classmethod
    def joined(cls, days: "Iterable[History]") -> "History":
        """One history of several, oldest first. It shares their data."""
        out = cls()
        out._parts = tuple(part for day in days for part in day._parts)
        out.latest_base = max(
            (p.latest_base for p in out._parts if p.latest_base is not None),
            default=None,
        )
        return out

    def runs(self, segment: Segment) -> Sequence[SegmentRun]:
        """Runs of `segment` in the order they were supplied, oldest day first."""
        return [
            SegmentRun(dep, arr, None if sched == _NO_SCHEDULE else sched, base)
            for part in self._parts
            for dep, arr, sched, base in _chunks(part._runs.get(segment, _EMPTY), 4)
        ]

    def dwells(self, stop_id: str) -> Sequence[Dwell]:
        """Stays at a stop in the order they were supplied, oldest day first."""
        return [
            Dwell(arr, dep, base)
            for part in self._parts
            for arr, dep, base in _chunks(part._dwells.get(stop_id, _EMPTY), 3)
        ]

    def memo[T](
        self,
        segment: Segment,
        key: Hashable,
        compute: Callable[[Sequence[SegmentRun]], T],
    ) -> T:
        """`compute(runs(segment))`, worked out once.

        key: tells apart what is computed, params included.
        """
        full = (segment, key)
        if full not in self._memo:
            self._memo[full] = compute(self.runs(segment))
        return self._memo[full]


def _chunks(flat: array[int], size: int) -> Iterator[tuple[int, ...]]:
    it = iter(flat)
    return zip(*[it] * size, strict=True)
