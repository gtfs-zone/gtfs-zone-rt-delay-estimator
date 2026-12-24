"""Turns seconds per remaining segment into a prediction for every stop ahead."""

from collections.abc import Callable

from gtfs_zone_rt_delay_estimator.predictors.base import Context, Prediction
from gtfs_zone_rt_delay_estimator.trip_math import (
    scheduled_arrival,
    scheduled_departure,
)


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
