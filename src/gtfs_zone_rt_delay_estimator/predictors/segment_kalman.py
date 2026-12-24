"""Today's speed on each segment, followed with a Kalman filter.

Each segment has a speed and a variance P. P grows by `(dt q)^2` between two
vehicles, and a vehicle whose speed was seen with error e adds `1 / (psi^2 + e^2)`
to `1 / P`. It is the speed that is filtered and not the travel time.

Choices made here:

- q (`speed_drift`) is the thesis' starting value. Its psi (`vehicle_deviation`),
  1.5 m/s, follows single vehicles too closely on the feeds tried here: 6 m/s did
  better on both.
- Speeds are along the straight line between the two stops. It is shorter than the
  road, but by the same factor when the speed becomes a time again.
- Before the first vehicle of the day the speed is the timetable's, with a
  standard deviation of `start_deviation`.
- The time of a run is off by about `time_error`, so e is the speed times that over
  the run's seconds.
- The time standing at a stop is the mean of the last few vehicles today, capped,
  or the timetable's if there was none.

Credit: TransitNetworkModel, and phd-thesis for the filter's details.
"""

from collections.abc import Sequence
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
from gtfs_zone_rt_delay_estimator.segments import SegmentRun
from gtfs_zone_rt_delay_estimator.trip_math import metres

# Slowest speed a time is worked out from; a jammed segment still ends some time.
MIN_SPEED = 0.5  # metres/second
# Vehicles whose time at a stop is averaged.
RECENT_DWELLS = 5


class SegmentKalmanParams(GpsParams):
    speed_drift: float = param(
        0.0014,
        unit="m/s²",
        ge=0,
        en="How fast the usual speed on a segment can change between vehicles.",
        fr="Rapidité avec laquelle la vitesse d'un segment peut changer entre deux "
        "véhicules.",
        de="Wie schnell sich die Geschwindigkeit auf einem Abschnitt zwischen zwei "
        "Fahrzeugen ändern kann.",
    )
    vehicle_deviation: float = param(
        6.0,
        unit="m/s",
        gt=0,
        en="How much the speeds of vehicles on a segment differ at the same time.",
        fr="Écart entre les vitesses des véhicules d'un segment au même moment.",
        de="Wie sehr sich die Geschwindigkeiten der Fahrzeuge auf einem Abschnitt zur "
        "selben Zeit unterscheiden.",
    )
    start_deviation: float = param(
        3.0,
        unit="m/s",
        gt=0,
        en="How far off the timetable's speed can be before the first vehicle.",
        fr="Écart possible de la vitesse prévue avant le premier véhicule.",
        de="Wie weit die Fahrplangeschwindigkeit vor dem ersten Fahrzeug abweichen "
        "kann.",
    )
    time_error: float = param(
        15.0,
        unit="s",
        ge=0,
        en="Uncertainty of a travel time measured from GPS fixes.",
        fr="Incertitude d'un temps de parcours mesuré à partir de positions GPS.",
        de="Unsicherheit einer aus GPS-Positionen gemessenen Fahrzeit.",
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


def filtered_speed(
    runs: Sequence[SegmentRun],
    distance: float,
    planned: float,
    params: SegmentKalmanParams,
) -> float | None:
    """The speed after every run so far, None with neither a run nor a timetable."""
    speed = distance / planned if planned > 0 else None
    variance = params.start_deviation**2
    before = None
    for run in runs:
        if run.seconds <= 0:
            continue
        seen = distance / run.seconds
        error = seen * params.time_error / run.seconds
        noise = params.vehicle_deviation**2 + error**2
        if speed is None:
            speed, variance = seen, noise
        else:
            if before is not None:
                since = max(0, run.arrived - before)
                variance += (since * params.speed_drift) ** 2
            updated = 1 / (1 / variance + 1 / noise)
            speed += updated / noise * (seen - speed)
            variance = updated
        before = run.arrived
    return speed


@method
class SegmentKalman:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="segment-kalman",
        version=1,
        name={
            "en": "Live segment speeds",
            "fr": "Vitesses en direct par segment",
            "de": "Aktuelle Abschnittsgeschwindigkeiten",
        },
        summary={
            "en": "Follows the speed of today's vehicles between each pair of stops, "
            "starting from the timetable, and drives the rest of the trip at those "
            "speeds.",
            "fr": "Suit la vitesse des véhicules du jour entre chaque paire d'arrêts, "
            "à partir de l'horaire, et parcourt le reste du trajet à ces vitesses.",
            "de": "Verfolgt, ausgehend vom Fahrplan, die Geschwindigkeit der heutigen "
            "Fahrzeuge zwischen je zwei Halten und fährt den Rest der Fahrt mit "
            "diesen Geschwindigkeiten.",
        },
        needs=frozenset({Need.FIXES, Need.RECENT}),
        credits=(
            Credit(
                project="TransitNetworkModel",
                authors="Tom Elliott",
                license="None found: ideas only",
                url="https://github.com/tmelliott/TransitNetworkModel",
                idea="A Kalman filter over the speed on each segment of the network.",
            ),
            Credit(
                project="phd-thesis",
                authors="Tom Elliott",
                license="None found: ideas only",
                url="https://github.com/tmelliott/phd-thesis",
                idea="How the filter's variance grows, and the starting values of its "
                "parameters.",
            ),
        ),
    )
    Params: ClassVar[type[SegmentKalmanParams]] = SegmentKalmanParams

    def predict(self, ctx: Context, params: SegmentKalmanParams) -> Prediction | None:
        progress = locate(ctx, params)
        recent = ctx.recent
        if progress is None or recent is None:
            return None

        def segment(k: int) -> float:
            a, b = ctx.stops[k : k + 2]
            planned = planned_seconds(ctx.stops, k)
            # The timetable's time differs between trips over the same segment.
            key = (
                "speed",
                planned,
                params.speed_drift,
                params.vehicle_deviation,
                params.start_deviation,
                params.time_error,
            )

            def compute(runs: Sequence[SegmentRun]) -> float:
                distance = metres(
                    a["stop_lat"], a["stop_lon"], b["stop_lat"], b["stop_lon"]
                )
                speed = filtered_speed(runs, distance, planned, params)
                if not distance or speed is None:
                    return planned
                return distance / max(MIN_SPEED, speed)

            return recent.memo((a["stop_id"], b["stop_id"]), key, compute)

        def dwell(k: int) -> float:
            dwells = recent.dwells(ctx.stops[k]["stop_id"])[-RECENT_DWELLS:]
            if not dwells:
                return planned_dwell(ctx.stops[k])
            capped = [min(params.max_dwell, d.seconds) for d in dwells]
            return sum(capped) / len(capped)

        return rollout_from(
            ctx, progress, segment, dwell, hold_early=params.floor_early
        )
