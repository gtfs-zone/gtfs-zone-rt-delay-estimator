"""Schedule plus the delay at the last stop the vehicle left, held constant.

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
from gtfs_zone_rt_delay_estimator.trip_math import (
    build_stop_time_updates,
    scheduled_departure,
)


class LastStopParams(PredictorParams):
    pass


@method
class LastStop:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="last-stop",
        version=1,
        name={
            "en": "Last stop delay",
            "fr": "Retard au dernier arrêt",
            "de": "Verspätung am letzten Halt",
        },
        summary={
            "en": "Keeps the delay the vehicle had when it left its last stop. Before "
            "it leaves the origin, the delay is how late that departure already is.",
            "fr": "Conserve le retard du véhicule au départ de son dernier arrêt. "
            "Avant le départ de l'origine, le retard est celui déjà pris sur ce "
            "départ.",
            "de": "Behält die Verspätung bei, mit der das Fahrzeug den letzten Halt "
            "verlassen hat. Vor der Abfahrt am Startpunkt zählt, wie verspätet "
            "diese Abfahrt bereits ist.",
        },
        needs=frozenset({Need.FIXES, Need.RECENT}),
        credits=(own_credit("Schedule plus the delay at the last stop."),),
    )
    Params: ClassVar[type[LastStopParams]] = LastStopParams

    def predict(self, ctx: Context, params: LastStopParams) -> Prediction | None:
        if ctx.recent is None or not ctx.stops:
            return None
        events = ctx.recent.events(ctx.run)
        next_index = events[-1].stop_index + 1 if events else 0
        delay = next(
            (
                e.delay
                for e in reversed(events)
                if e.kind == "departure" and e.delay is not None
            ),
            None,
        )
        if delay is None:
            origin = scheduled_departure(ctx.stops[0])
            if origin is None:
                return None
            delay = max(0, ctx.now - ctx.base_epoch - origin)
        updates = build_stop_time_updates(
            ctx.stops,
            next_index,
            ctx.base_epoch,
            delay,
            floor_early=False,
            not_before=ctx.now,
        )
        if not updates:
            return None
        return Prediction(updates, delay, updates[0]["stop_sequence"])
