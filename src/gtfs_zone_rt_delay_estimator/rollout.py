"""Turns seconds per remaining segment into a prediction for every stop ahead."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtfs_zone_rt_delay_estimator.trip_math import (
    TripProgress,
    find_segment_and_ratio,
    scheduled_arrival,
    scheduled_departure,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from gtfs_zone_rt_delay_estimator.predictors.base import Context, Prediction


def rollout(
    ctx: Context,
    next_index: int,
    to_next: float,
    segment_seconds: Callable[[int], float],
    dwell_seconds: Callable[[int], float] = lambda k: 0,
    *,
    hold_early: bool = False,
) -> Prediction | None:
    """Drive the rest of the trip from `ctx.now`.

    next_index: index into `ctx.stops` of the next stop, `to_next` s away.
    segment_seconds(k): travel time from stop k to stop k + 1.
    dwell_seconds(k): time spent at stop k.
    hold_early: a vehicle waits for the scheduled departure at every stop.

    None when no stop is left.
    """
    # Methods import this module while the package that holds `base` is loading.
    from gtfs_zone_rt_delay_estimator.predictors.base import Prediction

    updates: list[dict] = []
    clock = ctx.now + max(0.0, to_next)
    for k in range(next_index, len(ctx.stops)):
        stop = ctx.stops[k]
        arrival = round(clock)
        clock += max(0.0, dwell_seconds(k))
        due = scheduled_departure(stop)
        if hold_early and due is not None:
            clock = max(clock, ctx.base_epoch + due)
        update = {
            "stop_sequence": stop["stop_sequence"],
            "stop_id": stop["stop_id"],
            "arrival_time": arrival,
            "departure_time": round(clock),
        }
        planned = scheduled_arrival(stop)
        if planned is not None and due is not None:
            update["arrival_delay"] = arrival - ctx.base_epoch - planned
            update["departure_delay"] = round(clock) - ctx.base_epoch - due
        updates.append(update)
        if k + 1 < len(ctx.stops):
            clock += max(0.0, segment_seconds(k))
    if not updates:
        return None
    first = updates[0]
    return Prediction(updates, first.get("arrival_delay", 0), first["stop_sequence"])


def planned_seconds(stops: list[dict], k: int) -> float:
    """The timetable's seconds from leaving stop k to reaching stop k + 1.

    Between untimed stops, an even share of the time between the nearest timed
    ones. 0 when there is none on either side.
    """
    left, due = scheduled_departure(stops[k]), scheduled_arrival(stops[k + 1])
    if left is not None and due is not None:
        return due - left
    first, last = k, k + 1
    while first > 0 and scheduled_departure(stops[first]) is None:
        first -= 1
    while last < len(stops) - 1 and scheduled_arrival(stops[last]) is None:
        last += 1
    left, due = scheduled_departure(stops[first]), scheduled_arrival(stops[last])
    if left is None or due is None:
        return 0
    return (due - left) / (last - first)


def planned_dwell(stop: dict) -> int:
    """The timetable's seconds at a stop, 0 if it is untimed."""
    arrival, departure = scheduled_arrival(stop), scheduled_departure(stop)
    return 0 if arrival is None or departure is None else departure - arrival


def rollout_from(
    ctx: Context,
    progress: TripProgress,
    segment_seconds: Callable[[int], float],
    dwell_seconds: Callable[[int], float],
    *,
    hold_early: bool,
) -> Prediction | None:
    """`rollout` from where the latest fix puts the vehicle.

    The segment it is on takes the share of its time that the distance left to
    the next stop is of the segment. A vehicle still at the origin leaves on
    time, or now if that has passed.
    """
    k = progress.next_index
    if k == 0:
        due = scheduled_departure(ctx.stops[0])
        to_next = 0 if due is None else ctx.base_epoch + due - ctx.now
        return rollout(
            ctx,
            0,
            to_next,
            segment_seconds,
            lambda i: dwell_seconds(i) if i else 0,
            hold_early=hold_early,
        )
    assert ctx.fix is not None
    ends = ctx.stops[k - 1 : k + 1]
    _, done = find_segment_and_ratio(
        ctx.fix.lat,
        ctx.fix.lon,
        [s["stop_lat"] for s in ends],
        [s["stop_lon"] for s in ends],
    )
    to_next = (1 - done) * segment_seconds(k - 1)
    return rollout(
        ctx, k, to_next, segment_seconds, dwell_seconds, hold_early=hold_early
    )
