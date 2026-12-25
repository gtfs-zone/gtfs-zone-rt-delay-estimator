"""Schedule plus the delay measured from the latest GPS fix, held constant.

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
    param,
)
from gtfs_zone_rt_delay_estimator.trip_math import (
    DEPART_DIST,
    DEPART_DIST_MOVING,
    HEADING_TOLERANCE,
    MOVING_SPEED,
    TripProgress,
    build_stop_time_updates,
    compute_progress,
)


class GpsParams(PredictorParams):
    depart_dist: float = param(
        DEPART_DIST,
        unit="m",
        en="Distance from the origin, and gained towards the next stop, at which "
        "a vehicle counts as departed.",
        fr="Distance depuis l'origine, et gagnée vers l'arrêt suivant, à partir de "
        "laquelle un véhicule est considéré comme parti.",
        de="Entfernung vom Startpunkt und Annäherung an den nächsten Halt, ab der "
        "ein Fahrzeug als abgefahren gilt.",
    )
    depart_dist_moving: float = param(
        DEPART_DIST_MOVING,
        unit="m",
        en="The shorter distance used when speed and bearing point at the next stop.",
        fr="Distance plus courte utilisée quand la vitesse et le cap indiquent "
        "l'arrêt suivant.",
        de="Kürzere Entfernung, wenn Geschwindigkeit und Richtung zum nächsten "
        "Halt weisen.",
    )
    moving_speed: float = param(
        MOVING_SPEED,
        unit="m/s",
        en="Speed from which a vehicle counts as moving.",
        fr="Vitesse à partir de laquelle un véhicule est considéré en mouvement.",
        de="Geschwindigkeit, ab der ein Fahrzeug als fahrend gilt.",
    )
    heading_tolerance: float = param(
        HEADING_TOLERANCE,
        unit="deg",
        en="How far the bearing may be off the direction of the next stop.",
        fr="Écart admis entre le cap et la direction de l'arrêt suivant.",
        de="Zulässige Abweichung der Fahrtrichtung von der Richtung zum nächsten Halt.",
    )
    floor_early: bool = param(
        True,
        en="Assume an early vehicle waits at the next stop, so later stops are "
        "never predicted early.",
        fr="Supposer qu'un véhicule en avance attend à l'arrêt suivant : les "
        "arrêts d'après ne sont jamais prévus en avance.",
        de="Annehmen, dass ein verfrühtes Fahrzeug am nächsten Halt wartet, "
        "sodass spätere Halte nie verfrüht vorhergesagt werden.",
    )
    max_early: float | None = param(
        None,
        unit="s",
        en="How early a vehicle can be. Its position is only looked for on the part "
        "of the trip this allows, which tells apart the passes of a loop. Empty "
        "for no limit.",
        fr="Avance maximale d'un véhicule. Sa position n'est cherchée que sur la "
        "partie du trajet que cela permet, ce qui distingue les passages d'une "
        "boucle. Vide : sans limite.",
        de="Größte mögliche Verfrühung. Die Position wird nur auf dem Teil der Fahrt "
        "gesucht, den sie zulässt; das unterscheidet die Durchfahrten einer "
        "Schleife. Leer: keine Grenze.",
    )
    max_late: float | None = param(
        None,
        unit="s",
        en="How late a vehicle can be, used like the limit above.",
        fr="Retard maximal d'un véhicule, utilisé comme la limite ci-dessus.",
        de="Größte mögliche Verspätung, verwendet wie die Grenze oben.",
    )


def locate(ctx: Context, params: GpsParams) -> TripProgress | None:
    """Where the latest fix puts the vehicle on its trip, and how late it is."""
    fix = ctx.fix
    if fix is None:
        return None
    return compute_progress(
        fix.lat,
        fix.lon,
        fix.timestamp - ctx.base_epoch,
        ctx.stops,
        fix.bearing,
        fix.speed,
        depart_dist=params.depart_dist,
        depart_dist_moving=params.depart_dist_moving,
        moving_speed=params.moving_speed,
        heading_tolerance=params.heading_tolerance,
        max_early=params.max_early,
        max_late=params.max_late,
    )


@method
class Gps:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="gps",
        version=1,
        name={"en": "GPS delay", "fr": "Retard GPS", "de": "GPS-Verspätung"},
        summary={
            "en": "Places the latest GPS fix on the line through the trip's stops, "
            "compares it with the schedule there, and keeps that delay for every "
            "stop ahead.",
            "fr": "Place la dernière position GPS sur la ligne passant par les arrêts "
            "du trajet, la compare à l'horaire à cet endroit et conserve ce retard "
            "pour tous les arrêts suivants.",
            "de": "Setzt die letzte GPS-Position auf die Linie durch die Halte der "
            "Fahrt, vergleicht sie dort mit dem Fahrplan und behält diese "
            "Verspätung für alle folgenden Halte bei.",
        },
        needs=frozenset({Need.FIXES}),
        credits=(own_credit("Schedule plus the current delay, held constant."),),
    )
    Params: ClassVar[type[GpsParams]] = GpsParams

    def predict(self, ctx: Context, params: GpsParams) -> Prediction | None:
        progress = locate(ctx, params)
        if progress is None:
            return None
        delay, next_index, stops = progress
        updates = build_stop_time_updates(
            stops,
            next_index,
            ctx.base_epoch,
            delay,
            floor_early=params.floor_early,
        )
        return Prediction(
            stop_time_updates=updates,
            delay=delay,
            stop_sequence=stops[next_index]["stop_sequence"],
        )
