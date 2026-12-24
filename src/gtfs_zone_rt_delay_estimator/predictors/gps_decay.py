"""Schedule plus the delay measured from the latest GPS fix, which fades out.

The delay halves with every `half_life` seconds of the timetable between the
vehicle and the stop. Counting on the timetable's clock rather than the wall
clock is a choice: it makes the delay at a stop depend on the trip still to run
and not on the delay itself. Earliness fades the same way when `floor_early` is
off.

Credit: gtfs.zone.
"""

from typing import ClassVar

from gtfs_zone_rt_delay_estimator.predictors.base import (
    Context,
    MethodMeta,
    Need,
    Prediction,
    method,
    own_credit,
    param,
)
from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams, locate
from gtfs_zone_rt_delay_estimator.rollout import (
    planned_dwell,
    planned_seconds,
    rollout,
)
from gtfs_zone_rt_delay_estimator.trip_math import (
    scheduled_arrival,
    scheduled_departure,
)


class GpsDecayParams(GpsParams):
    half_life: float = param(
        7200.0,
        unit="s",
        gt=0,
        en="Scheduled running time after which half of the delay is left.",
        fr="Temps de parcours prévu au bout duquel il reste la moitié du retard.",
        de="Fahrplanmäßige Fahrzeit, nach der noch die halbe Verspätung übrig ist.",
    )


@method
class GpsDecay:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="gps-decay",
        version=1,
        name={
            "en": "Fading GPS delay",
            "fr": "Retard GPS décroissant",
            "de": "Abklingende GPS-Verspätung",
        },
        summary={
            "en": "Measures the delay from the latest GPS fix, then lets it fade "
            "towards the timetable the further ahead a stop is.",
            "fr": "Mesure le retard à partir de la dernière position GPS, puis le "
            "réduit vers l'horaire à mesure que l'arrêt est éloigné.",
            "de": "Misst die Verspätung an der letzten GPS-Position und lässt sie "
            "zum Fahrplan hin abklingen, je weiter ein Halt entfernt ist.",
        },
        needs=frozenset({Need.FIXES}),
        credits=(own_credit("The current delay relaxing towards the timetable."),),
    )
    Params: ClassVar[type[GpsDecayParams]] = GpsDecayParams

    def predict(self, ctx: Context, params: GpsDecayParams) -> Prediction | None:
        progress = locate(ctx, params)
        if progress is None:
            return None
        delay, next_index, stops = progress
        now = ctx.now - ctx.base_epoch
        position = now - delay
        # After the next stop, a held vehicle has no earliness left to fade.
        held = params.floor_early and delay < 0

        def expected(scheduled: int) -> float:
            lead = max(0, scheduled - position)
            return scheduled + delay * 0.5 ** (lead / params.half_life)

        def segment(k: int) -> float:
            left, due = scheduled_departure(stops[k]), scheduled_arrival(stops[k + 1])
            if held or left is None or due is None:
                return planned_seconds(stops, k)
            return expected(due) - expected(left)

        def dwell(k: int) -> float:
            arrival, departure = (
                scheduled_arrival(stops[k]),
                scheduled_departure(stops[k]),
            )
            if held or arrival is None or departure is None:
                return planned_dwell(stops[k])
            return expected(departure) - expected(arrival)

        due = scheduled_arrival(stops[next_index])
        to_next = 0 if due is None else expected(due) - now
        return rollout(
            ctx, next_index, to_next, segment, dwell, hold_early=params.floor_early
        )
