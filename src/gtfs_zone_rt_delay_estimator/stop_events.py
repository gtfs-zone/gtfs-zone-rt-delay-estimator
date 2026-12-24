"""Finds stop arrivals and departures while a trip is still running.

The live worker and the replay feed it the same fixes one at a time. An event
comes out only once a fix reveals it, and says when that was, so nothing built
on it can see the future. The archive's `stop_visits` are worked out after the
day is over and are never used here.
"""

import math
from bisect import bisect_right
from typing import Literal

from gtfs_zone_rt_delay_estimator.segments import StopEvent
from gtfs_zone_rt_delay_estimator.trip_math import (
    EARTH_RADIUS,
    scheduled_arrival,
    scheduled_departure,
)

# The first four are rt-archive's rules for `stop_visits`, so that an online
# event and the published actual time mean the same thing.
NEAR = 100  # metres from a stop that count as being at it
ORIGIN_OFFSET = 50  # metres past an origin never seen up close that mean departed
MAX_GAP = 300  # seconds; no interpolation between fixes further apart
MAX_SPEED = 40  # metres/second a vehicle can move along the trip
BACKTRACK = 50  # metres a fix may fall back along the trip (GPS jitter)
# How far off schedule a vehicle can be when its first fix is placed on the trip,
# and how early it can ever be. Without it, a fix on a loop or an out-and-back
# trip lands on the wrong pass, and one before the trip starts lands mid-trip.
MAX_EARLY = 900
MAX_LATE = 3600


class StopEventDetector:
    """Follows one trip run along the straight lines between its stops."""

    def __init__(self, run: int, stops: list[dict]) -> None:
        """stops: as in `Context.stops`, at least two, all with coordinates."""
        self._run = run
        self._stops = stops
        self._arrivals = [scheduled_arrival(s) for s in stops]
        self._departures = [scheduled_departure(s) for s in stops]
        self._k_lat = math.radians(1) * EARTH_RADIUS
        self._k_lon = self._k_lat * math.cos(math.radians(stops[0]["stop_lat"]))
        self._x = [s["stop_lon"] * self._k_lon for s in stops]
        self._y = [s["stop_lat"] * self._k_lat for s in stops]
        self._dist = [0.0]
        for i in range(1, len(stops)):
            leg = math.hypot(
                self._x[i] - self._x[i - 1],
                self._y[i] - self._y[i - 1],
            )
            self._dist.append(self._dist[-1] + leg)
        self._timed: list[int] = []
        self._timed_dist: list[float] = []
        for t, d in zip(self._arrivals, self._dist, strict=True):
            if t is not None and (not self._timed or t >= self._timed[-1]):
                self._timed.append(t)
                self._timed_dist.append(d)

        # Time and distance along the trip of the last fix.
        self._last: tuple[int, float] | None = None
        self._next = 0  # first stop not reached yet
        self._at: int | None = None  # the stop the vehicle is at
        self._seen_at = 0  # last fix at that stop

    def observe(
        self, ts: int, lat: float, lon: float, base_epoch: int
    ) -> list[StopEvent]:
        """The events the fix at `ts` reveals, in the order they happened.

        A fix no newer than the last one reveals nothing.
        """
        if self._last is not None and ts <= self._last[0]:
            return []
        x, y = lon * self._k_lon, lat * self._k_lat
        out: list[StopEvent] = []

        if self._at is not None:
            if self._off(self._at, x, y) <= NEAR:
                self._seen_at = ts
                self._last = (ts, self._dist[self._at])
                return []
            if self._at < len(self._stops) - 1:
                out.append(
                    self._event(self._at, "departure", self._seen_at, ts, base_epoch)
                )
            self._at = None

        lo, hi = self._reach(ts, ts - base_epoch)
        near = self._near(x, y, hi)
        if near is not None:
            self._pass(near, self._dist[near], ts, base_epoch, out)
            if near > 0:
                out.append(self._event(near, "arrival", ts, ts, base_epoch))
            self._at, self._seen_at, self._next = near, ts, near + 1
            self._last = (ts, self._dist[near])
            return out

        along = self._project(x, y, lo, hi)
        if along > self._fastest(ts) - 1:
            # Pinned to the speed limit: the fix is really further away, a GPS
            # jump. If it is not, the limit catches up with the next fixes.
            return out
        end = self._next
        while end < len(self._stops) and self._target(end) <= along:
            end += 1
        self._pass(end, along, ts, base_epoch, out)
        self._next = end
        self._last = (ts, max(along, self._last[1] if self._last else 0.0))
        return out

    def _near(self, x: float, y: float, hi: float) -> int | None:
        """The first stop ahead that the fix is at and could have reached."""
        for k in range(self._next, len(self._stops)):
            if self._dist[k] > hi + NEAR:
                return None
            if self._off(k, x, y) <= NEAR:
                return k
        return None

    def _off(self, k: int, x: float, y: float) -> float:
        return math.hypot(x - self._x[k], y - self._y[k])

    def _target(self, k: int) -> float:
        return self._dist[k] + (ORIGIN_OFFSET if k == 0 else 0)

    def _scheduled_dist(self, offset: int) -> float:
        """How far along the trip the schedule is, `offset` s into the service day."""
        times, dists = self._timed, self._timed_dist
        if not times:
            return self._dist[-1]
        i = bisect_right(times, offset)
        if i == 0:
            return 0.0
        if i == len(times):
            return self._dist[-1]
        share = (offset - times[i - 1]) / (times[i] - times[i - 1])
        return dists[i - 1] + share * (dists[i] - dists[i - 1])

    def _reach(self, ts: int, offset: int) -> tuple[float, float]:
        """The stretch of the trip the vehicle can be on at this fix."""
        hi = self._scheduled_dist(offset + MAX_EARLY)
        if self._last is None:
            return self._scheduled_dist(offset - MAX_LATE), hi
        lo = max(0.0, self._last[1] - BACKTRACK)
        return lo, max(lo, min(hi, self._fastest(ts)))

    def _fastest(self, ts: int) -> float:
        if self._last is None:
            return math.inf
        last_ts, last_dist = self._last
        return last_dist + MAX_SPEED * (ts - last_ts) + BACKTRACK

    def _project(self, x: float, y: float, lo: float, hi: float) -> float:
        """Distance along the trip of the point nearest (x, y) within [lo, hi]."""
        best, along = math.inf, lo
        first = max(0, bisect_right(self._dist, lo) - 1)
        for i in range(first, len(self._dist) - 1):
            start = self._dist[i]
            if start > hi:
                break
            leg = self._dist[i + 1] - start
            if leg == 0:
                continue
            dx, dy = self._x[i + 1] - self._x[i], self._y[i + 1] - self._y[i]
            d = ((x - self._x[i]) * dx + (y - self._y[i]) * dy) / leg
            d = max(lo - start, 0.0, min(hi - start, leg, d))
            off = math.hypot(
                x - self._x[i] - dx * d / leg, y - self._y[i] - dy * d / leg
            )
            if off < best:
                best, along = off, start + d
        return along

    def _pass(
        self, end: int, along: float, ts: int, base_epoch: int, out: list[StopEvent]
    ) -> None:
        """Interpolated events for the stops from `_next` up to `end`, exclusive."""
        if self._last is None:
            return
        last_ts, last_dist = self._last
        if ts - last_ts > MAX_GAP:
            return
        for k in range(self._next, end):
            target = self._target(k)
            if not last_dist < target <= along:
                continue
            t = round(
                last_ts + (target - last_dist) / (along - last_dist) * (ts - last_ts)
            )
            if k > 0:
                out.append(self._event(k, "arrival", t, ts, base_epoch, approx=True))
            if k < len(self._stops) - 1:
                out.append(self._event(k, "departure", t, ts, base_epoch, approx=True))

    def _event(
        self,
        k: int,
        kind: Literal["arrival", "departure"],
        time: int,
        known_at: int,
        base_epoch: int,
        *,
        approx: bool = False,
    ) -> StopEvent:
        scheduled = (self._arrivals if kind == "arrival" else self._departures)[k]
        return StopEvent(
            run=self._run,
            stop_index=k,
            stop_id=self._stops[k]["stop_id"],
            kind=kind,
            time=time,
            known_at=known_at,
            base_epoch=base_epoch,
            delay=None if scheduled is None else time - base_epoch - scheduled,
            approx=approx,
        )
