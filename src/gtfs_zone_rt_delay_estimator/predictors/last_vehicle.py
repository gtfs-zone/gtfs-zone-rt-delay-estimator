"""The time the latest vehicle took over each segment ahead.

The latest run of a segment that is complete and no older than `max_age`. If the
vehicle in front is still on the segment, that is the one before it. Without a
recent run, the segment takes the timetable's time.

Choices made here: any vehicle counts, whatever its route, and its age is taken
from when it reached the end of the segment. The time standing at a stop is that
of the latest vehicle to leave it, under the same limit and capped, because a
layover says nothing about the next vehicle.

Credit: TheTransitClock, and bustime for the same idea.
"""

from typing import ClassVar

from gtfs_zone_rt_delay_estimator.predictors.base import (
    Context,
    Credit,
    MethodMeta,
    Need,
    Prediction,
    method,
    param,
)
from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams, locate
from gtfs_zone_rt_delay_estimator.rollout import (
    planned_dwell,
    planned_seconds,
    rollout_from,
)


class LastVehicleParams(GpsParams):
    max_age: int = param(
        600,
        unit="s",
        gt=0,
        en="How long ago the vehicle in front may have finished a segment.",
        fr="Ancienneté maximale du passage du véhicule précédent sur un segment.",
        de="Wie lange es her sein darf, dass das vorige Fahrzeug einen Abschnitt "
        "beendet hat.",
    )
    max_dwell: int = param(
        60,
        unit="s",
        ge=0,
        en="Longest time at a stop that is counted; longer ones count as this.",
        fr="Durée maximale comptée à un arrêt ; les arrêts plus longs comptent "
        "pour cette durée.",
        de="Längste Haltezeit, die gezählt wird; längere zählen als diese.",
    )


def latest_seconds(ctx: Context, k: int, max_age: int) -> int | None:
    """What segment k of the trip took the latest vehicle, None if too long ago."""
    assert ctx.recent is not None
    a, b = ctx.stops[k : k + 2]
    runs = ctx.recent.runs((a["stop_id"], b["stop_id"]))
    if not runs or runs[-1].arrived < ctx.now - max_age:
        return None
    return runs[-1].seconds


@method
class LastVehicle:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="last-vehicle",
        version=1,
        name={
            "en": "Vehicle in front",
            "fr": "Véhicule précédent",
            "de": "Voriges Fahrzeug",
        },
        summary={
            "en": "Assumes the vehicle takes as long between two stops as the latest "
            "one to drive there, on any route.",
            "fr": "Suppose que le véhicule met autant de temps entre deux arrêts que "
            "le dernier à y être passé, toutes lignes confondues.",
            "de": "Nimmt an, dass das Fahrzeug zwischen zwei Halten so lange braucht "
            "wie das letzte, das dort gefahren ist, gleich auf welcher Linie.",
        },
        needs=frozenset({Need.FIXES, Need.RECENT}),
        credits=(
            Credit(
                project="TheTransitClock",
                authors="Michael Smith, Sean Og Crudden, Simon Berrebi and others",
                license="GPL-3.0-or-later",
                url="https://github.com/TheTransitClock/transitime",
                idea="The travel time of the last vehicle over the same segment.",
            ),
            Credit(
                project="bustime",
                authors="Bustime ULDA",
                license="MIT",
                url="https://github.com/bustime-org/bustime",
                idea="Travel times taken from the vehicle in front.",
            ),
        ),
    )
    Params: ClassVar[type[LastVehicleParams]] = LastVehicleParams

    def predict(self, ctx: Context, params: LastVehicleParams) -> Prediction | None:
        progress = locate(ctx, params)
        recent = ctx.recent
        if progress is None or recent is None:
            return None

        def segment(k: int) -> float:
            seconds = latest_seconds(ctx, k, params.max_age)
            return planned_seconds(ctx.stops, k) if seconds is None else seconds

        def dwell(k: int) -> float:
            dwells = recent.dwells(ctx.stops[k]["stop_id"])
            if not dwells or dwells[-1].departed < ctx.now - params.max_age:
                return planned_dwell(ctx.stops[k])
            return min(params.max_dwell, dwells[-1].seconds)

        return rollout_from(
            ctx, progress, segment, dwell, hold_early=params.floor_early
        )
