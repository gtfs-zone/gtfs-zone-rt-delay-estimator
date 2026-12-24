"""The current delay plus the delay vehicles usually gain or lose from here on.

The delay at a stop is the one measured from the latest GPS fix, plus, for every
segment left, the median over earlier days of the observed time less the scheduled
time.

Choices made here: the last delay is the one at the latest fix, and the segment
the vehicle is on counts for the distance left. Segments are shared across routes,
so a change is measured against the timetable of the trip that made it. Standing
at a stop also changes the delay, by the usual time there less the scheduled one;
that is a capped mean, since most vehicles pass and the median is 0. A segment
nobody drove on changes nothing.

Credit: Transitmap.
"""

from collections.abc import Sequence
from statistics import median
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
from gtfs_zone_rt_delay_estimator.predictors.segment_history import usual_dwell
from gtfs_zone_rt_delay_estimator.rollout import planned_seconds, rollout_from
from gtfs_zone_rt_delay_estimator.segments import SegmentRun


class DelayDriftParams(GpsParams):
    max_dwell: int = param(
        120,
        unit="s",
        ge=0,
        en="Longest time at a stop that is counted; longer ones count as this.",
        fr="Durée maximale comptée à un arrêt ; les arrêts plus longs comptent "
        "pour cette durée.",
        de="Längste Haltezeit, die gezählt wird; längere zählen als diese.",
    )


def _median_drift(runs: Sequence[SegmentRun]) -> float:
    changes = [r.seconds - r.scheduled for r in runs if r.scheduled is not None]
    return median(changes) if changes else 0


@method
class DelayDrift:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="delay-drift",
        version=1,
        name={
            "en": "Usual delay change",
            "fr": "Évolution habituelle du retard",
            "de": "Übliche Verspätungsänderung",
        },
        summary={
            "en": "Starts from the current GPS delay and adds what vehicles usually "
            "gained or lost on earlier days between each pair of stops ahead.",
            "fr": "Part du retard GPS actuel et y ajoute ce que les véhicules ont "
            "habituellement gagné ou perdu les jours précédents entre les arrêts "
            "restants.",
            "de": "Geht von der aktuellen GPS-Verspätung aus und addiert, was "
            "Fahrzeuge an früheren Tagen zwischen den folgenden Halten üblicherweise "
            "verloren oder aufgeholt haben.",
        },
        needs=frozenset({Need.FIXES, Need.HISTORY}),
        credits=(
            Credit(
                project="Transitmap",
                authors="Fabian Zeiher, Jonathan Arns",
                license="MIT",
                url="https://github.com/fabianzeiher/transitmap",
                idea="The last delay plus the median delay change of each remaining "
                "segment.",
            ),
        ),
    )
    Params: ClassVar[type[DelayDriftParams]] = DelayDriftParams

    def predict(self, ctx: Context, params: DelayDriftParams) -> Prediction | None:
        progress = locate(ctx, params)
        history = ctx.history
        if progress is None or history is None:
            return None

        def segment(k: int) -> float:
            stretch = (ctx.stops[k]["stop_id"], ctx.stops[k + 1]["stop_id"])
            drift = history.memo(stretch, "median drift", _median_drift)
            return planned_seconds(ctx.stops, k) + drift

        return rollout_from(
            ctx,
            progress,
            segment,
            lambda k: usual_dwell(history, ctx.stops[k], params.max_dwell),
            hold_early=params.floor_early,
        )
