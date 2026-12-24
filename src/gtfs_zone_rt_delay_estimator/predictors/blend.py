"""Mixes the vehicle in front with the usual travel time, segment by segment.

A Kalman filter in its simplest form. With L the latest vehicle's time, H and V
the mean and variance of earlier days, and e the error carried from the vehicle
before:

    g = (e + V) / (e + 2 V),  t = (1 - g) L + g H,  e' = g V

so g is the weight of history. It settles near 0.62 within a few vehicles, which
is why `history_weight` can fix it instead.

Choices made here: e starts at 0 each service day, for each segment, and takes
one step per vehicle seen, with the V of that vehicle's time of day. When both e
and V are 0 the two sides weigh the same. A segment with only one side known uses
it alone, and with neither the timetable. The time standing at a stop is the
usual one.

Credit: TheTransitClock.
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
from gtfs_zone_rt_delay_estimator.predictors.gps import locate
from gtfs_zone_rt_delay_estimator.predictors.last_vehicle import latest_seconds
from gtfs_zone_rt_delay_estimator.predictors.segment_history import (
    SegmentHistoryParams,
    usual_at,
    usual_dwell,
    usual_seconds,
)
from gtfs_zone_rt_delay_estimator.rollout import planned_seconds, rollout_from
from gtfs_zone_rt_delay_estimator.segments import SegmentRun


class BlendParams(SegmentHistoryParams):
    max_age: int = param(
        3600,
        unit="s",
        gt=0,
        en="How long ago the vehicle in front may have finished a segment.",
        fr="Ancienneté maximale du passage du véhicule précédent sur un segment.",
        de="Wie lange es her sein darf, dass das vorige Fahrzeug einen Abschnitt "
        "beendet hat.",
    )
    history_weight: float | None = param(
        None,
        ge=0,
        le=1,
        en="Fixed weight of the usual travel time against the vehicle in front. "
        "Empty to let the filter work it out.",
        fr="Poids fixe du temps habituel face au véhicule précédent. Vide : le "
        "filtre le calcule.",
        de="Festes Gewicht der üblichen Fahrzeit gegenüber dem vorigen Fahrzeug. "
        "Leer: der Filter bestimmt es.",
    )


# Vehicles after which the error no longer remembers where it started.
SETTLED = 20


def gain(error: float, variance: float) -> float:
    """The weight of history, from the carried error and history's variance."""
    if error + variance == 0:
        return 0.5
    return (error + variance) / (error + 2 * variance)


@method
class Blend:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="blend",
        version=1,
        name={
            "en": "Usual times and vehicle in front",
            "fr": "Temps habituels et véhicule précédent",
            "de": "Übliche Zeiten und voriges Fahrzeug",
        },
        summary={
            "en": "Mixes the usual travel time between two stops with that of the "
            "latest vehicle. The usual time has the larger share once a few "
            "vehicles have passed.",
            "fr": "Combine le temps habituel entre deux arrêts et celui du dernier "
            "véhicule. Le temps habituel prend la plus grande part après quelques "
            "passages.",
            "de": "Mischt die übliche Fahrzeit zwischen zwei Halten mit der des "
            "letzten Fahrzeugs. Nach einigen Durchfahrten überwiegt die übliche "
            "Zeit.",
        },
        needs=frozenset({Need.FIXES, Need.RECENT, Need.HISTORY}),
        credits=(
            Credit(
                project="TheTransitClock",
                authors="Michael Smith, Sean Og Crudden, Simon Berrebi and others",
                license="GPL-3.0-or-later",
                url="https://github.com/TheTransitClock/transitime",
                idea="A Kalman filter per segment over the last vehicle's time and "
                "the historical mean and variance.",
            ),
        ),
    )
    Params: ClassVar[type[BlendParams]] = BlendParams

    def predict(self, ctx: Context, params: BlendParams) -> Prediction | None:
        progress = locate(ctx, params)
        history, recent = ctx.history, ctx.recent
        if progress is None or history is None or recent is None:
            return None

        def carried_error(k: int) -> float:
            stretch = (ctx.stops[k]["stop_id"], ctx.stops[k + 1]["stop_id"])

            def step_through(runs: Sequence[SegmentRun]) -> float:
                error = 0.0
                for run in runs[-SETTLED:-1]:
                    offset = run.departed - run.base_epoch
                    usual = usual_at(history, stretch, run.base_epoch, offset, params)
                    if usual is not None:
                        error = gain(error, usual.variance) * usual.variance
                return error

            key = (
                "error",
                params.time_of_day,
                params.split_weekend,
                params.min_runs,
                params.keep_ratio,
            )
            return recent.memo(stretch, key, step_through)

        def segment(k: int) -> float:
            usual = usual_seconds(history, ctx, k, progress.delay, params)
            latest = latest_seconds(ctx, k, params.max_age)
            if usual is None:
                return planned_seconds(ctx.stops, k) if latest is None else latest
            if latest is None:
                return usual.mean
            weight = params.history_weight
            if weight is None:
                weight = gain(carried_error(k), usual.variance)
            return (1 - weight) * latest + weight * usual.mean

        return rollout_from(
            ctx,
            progress,
            segment,
            lambda k: usual_dwell(history, ctx.stops[k], params.max_dwell),
            hold_early=params.floor_early,
        )
