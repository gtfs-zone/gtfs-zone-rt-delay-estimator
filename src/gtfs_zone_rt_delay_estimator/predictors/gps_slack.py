"""Schedule plus the current GPS delay, less the slack a late vehicle can use.

A vehicle that is d late with S seconds of slack before a stop is `max(0, d - S)`
late there. The slack is the time the timetable has it standing at the stops on
the way, so where arrival equals departure throughout, this is `gps`.

Choices made here: an early vehicle is treated as `gps` treats it, and
`running_slack` can count a share of the running time as slack too, for
timetables that keep their margin there. It is 0 by default.

Credit: onebusaway-application-modules, for the slack rule.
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
    rollout,
    rollout_from,
)
from gtfs_zone_rt_delay_estimator.trip_math import scheduled_arrival


class GpsSlackParams(GpsParams):
    running_slack: float = param(
        0.0,
        ge=0,
        lt=1,
        en="Share of the scheduled running time that a late vehicle can make up.",
        fr="Part du temps de parcours prévu qu'un véhicule en retard peut rattraper.",
        de="Anteil der geplanten Fahrzeit, den ein verspätetes Fahrzeug aufholen kann.",
    )


@method
class GpsSlack:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="gps-slack",
        version=1,
        name={
            "en": "GPS delay with slack",
            "fr": "Retard GPS avec marge",
            "de": "GPS-Verspätung mit Puffer",
        },
        summary={
            "en": "Measures the delay from the latest GPS fix and lets a late vehicle "
            "make it up with the slack in the timetable ahead.",
            "fr": "Mesure le retard à partir de la dernière position GPS et suppose "
            "qu'un véhicule en retard le rattrape grâce aux marges de l'horaire.",
            "de": "Misst die Verspätung an der letzten GPS-Position und lässt ein "
            "verspätetes Fahrzeug sie mit den Puffern im Fahrplan aufholen.",
        },
        needs=frozenset({Need.FIXES}),
        credits=(
            Credit(
                project="onebusaway-application-modules",
                authors="Brian Ferris, University of South Florida",
                license="Apache-2.0",
                url="https://github.com/camsys/onebusaway-application-modules",
                idea="A late vehicle recovers by using the slack in the schedule.",
            ),
        ),
    )
    Params: ClassVar[type[GpsSlackParams]] = GpsSlackParams

    def predict(self, ctx: Context, params: GpsSlackParams) -> Prediction | None:
        progress = locate(ctx, params)
        if progress is None:
            return None
        stops = ctx.stops
        if progress.delay < 0:
            return rollout_from(
                ctx,
                progress,
                lambda k: planned_seconds(stops, k),
                lambda k: planned_dwell(stops[k]),
                hold_early=params.floor_early,
            )
        # A vehicle still at the origin is as late as its departure is, so the
        # origin's own dwell is not slack any more.
        first = progress.next_index
        late: float = progress.delay
        due = scheduled_arrival(stops[first])
        position = ctx.now - ctx.base_epoch - progress.delay
        to_next: float = 0 if due is None else max(0, due - position)
        made_up = min(late, params.running_slack * to_next)
        to_next -= made_up
        late -= made_up
        seconds: dict[int, float] = {}
        for k in range(first, len(stops) - 1):
            late = max(0, late - (planned_dwell(stops[k]) if k else 0))
            planned = planned_seconds(stops, k)
            made_up = min(late, params.running_slack * planned)
            seconds[k] = planned - made_up
            late -= made_up
        return rollout(
            ctx, first, to_next, seconds.__getitem__, lambda k: 0, hold_early=True
        )
