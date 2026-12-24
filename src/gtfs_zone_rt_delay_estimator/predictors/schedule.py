"""The timetable as published, with no delay.

Credit: gtfs.zone.
"""

from typing import ClassVar

from gtfs_zone_rt_delay_estimator.predictors.base import (
    Context,
    MethodMeta,
    Need,
    Prediction,
    PredictorParams,
    method,
    own_credit,
)
from gtfs_zone_rt_delay_estimator.trip_math import build_stop_time_updates


class ScheduleParams(PredictorParams):
    pass


@method
class Schedule:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="schedule",
        version=1,
        name={"en": "Schedule", "fr": "Horaire", "de": "Fahrplan"},
        summary={
            "en": "The timetable, as if every trip ran exactly on time.",
            "fr": "L'horaire, comme si chaque trajet était exactement à l'heure.",
            "de": "Der Fahrplan, als wäre jede Fahrt genau pünktlich.",
        },
        needs=frozenset({Need.SCHEDULE}),
        credits=(own_credit("The timetable as the reference to beat."),),
    )
    Params: ClassVar[type[ScheduleParams]] = ScheduleParams

    def predict(self, ctx: Context, params: ScheduleParams) -> Prediction | None:
        updates = build_stop_time_updates(ctx.stops, 0, ctx.base_epoch, 0)
        if not updates:
            return None
        return Prediction(updates, 0, updates[0]["stop_sequence"])
