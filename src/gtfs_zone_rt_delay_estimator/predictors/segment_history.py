"""The usual time over each segment ahead, learned from earlier days.

For every segment and time of day, the mean time of earlier vehicles after
repeatedly dropping the value furthest from the mean, for as long as its ratio to
the mean is outside `keep_ratio` to 1 / `keep_ratio`. With too few runs at that
time of day it is the mean over the whole day, and without any it is the
timetable's time.

Choices made here:

- The time of day is that of the scheduled departure, shifted by the current delay.
- Weekends are kept apart from weekdays, since a mix of the two is too slow for one
  and too fast for the other. Where the same kind of day has too few runs, all days
  count. `split_weekend` turns this off.
- The time standing at a stop is the plain mean over all days, capped per visit. Most
  vehicles pass without stopping, and the ratio rule would then drop every one that
  did stop.

Credit: TheTransitClock, and bus_arrival_prediction for the same idea.
"""

from collections.abc import Iterable, Sequence
from typing import ClassVar, NamedTuple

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
from gtfs_zone_rt_delay_estimator.segments import History, Segment, SegmentRun
from gtfs_zone_rt_delay_estimator.trip_math import scheduled_departure

DAY = 86400


def is_weekend(base_epoch: int) -> bool:
    """Whether a service day is a Saturday or Sunday."""
    # Its 13:00 has the same date in UTC in every zone from UTC-10 to UTC+13, and
    # 1970-01-01 was a Thursday.
    return ((base_epoch + 13 * 3600) // DAY + 3) % 7 >= 5


class SegmentHistoryParams(GpsParams):
    time_of_day: int = param(
        3600,
        unit="s",
        gt=0,
        en="Length of the parts of the day that are averaged separately.",
        fr="Durée des tranches de la journée dont la moyenne est faite séparément.",
        de="Länge der Tagesabschnitte, die getrennt gemittelt werden.",
    )
    split_weekend: bool = param(
        True,
        en="Learn weekends and weekdays separately.",
        fr="Apprendre séparément les week-ends et les jours de semaine.",
        de="Wochenenden und Werktage getrennt lernen.",
    )
    min_runs: int = param(
        3,
        ge=1,
        en="Earlier vehicles needed in a part of the day. With fewer, the whole day "
        "is averaged.",
        fr="Nombre de véhicules passés nécessaire dans une tranche. En dessous, la "
        "moyenne porte sur toute la journée.",
        de="Nötige Zahl früherer Fahrzeuge in einem Tagesabschnitt. Bei weniger wird "
        "über den ganzen Tag gemittelt.",
    )
    keep_ratio: float = param(
        0.7,
        gt=0,
        le=1,
        en="How far below the mean, as a ratio, a travel time may be before it is "
        "dropped as an outlier. Its inverse is the limit above the mean.",
        fr="Rapport à la moyenne en dessous duquel un temps de parcours est écarté. "
        "Son inverse est la limite au-dessus de la moyenne.",
        de="Verhältnis zum Mittelwert, unter dem eine Fahrzeit als Ausreißer gilt. "
        "Der Kehrwert ist die Grenze nach oben.",
    )
    max_dwell: int = param(
        120,
        unit="s",
        ge=0,
        en="Longest time at a stop that is counted; longer ones count as this.",
        fr="Durée maximale comptée à un arrêt ; les arrêts plus longs comptent "
        "pour cette durée.",
        de="Längste Haltezeit, die gezählt wird; längere zählen als diese.",
    )


class EarlyParams(SegmentHistoryParams):
    early_share: float | None = param(
        None,
        ge=0,
        lt=1,
        en="Share taken off the usual times, so that a vehicle is predicted early "
        "rather than late. Riders wait longer but miss fewer vehicles. Empty for none.",
        fr="Part retirée des temps habituels, pour prévoir un véhicule plutôt en "
        "avance qu'en retard. On attend plus, mais on manque moins de véhicules. "
        "Vide : aucune.",
        de="Anteil, der von den üblichen Zeiten abgezogen wird, um ein Fahrzeug eher "
        "zu früh als zu spät vorherzusagen. Man wartet länger, verpasst aber "
        "weniger Fahrzeuge. Leer: keiner.",
    )


class Usual(NamedTuple):
    """Mean and variance of a segment's seconds."""

    mean: float
    variance: float


def without_outliers(values: Iterable[float], keep_ratio: float) -> list[float]:
    """What is left after dropping the value furthest from the mean, repeatedly.

    Stops once that value is between `keep_ratio` times the mean and its inverse.
    """
    kept = sorted(values)
    total = sum(kept)
    lo, hi = 0, len(kept)
    while hi - lo > 1:
        mean = total / (hi - lo)
        low, high = kept[lo], kept[hi - 1]
        furthest = low if mean - low > high - mean else high
        if keep_ratio * mean <= furthest <= mean / keep_ratio:
            break
        total -= furthest
        if furthest == low:
            lo += 1
        else:
            hi -= 1
    return kept[lo:hi]


def usual_seconds(
    history: History, ctx: Context, k: int, delay: int, params: SegmentHistoryParams
) -> Usual | None:
    """What segment k of the trip usually takes, or None if no one ever drove it."""
    a, b = ctx.stops[k : k + 2]
    left = scheduled_departure(a)
    offset = ctx.now - ctx.base_epoch if left is None else left + delay
    segment = (a["stop_id"], b["stop_id"])
    return usual_at(history, segment, ctx.base_epoch, offset, params)


def usual_at(
    history: History,
    segment: Segment,
    base_epoch: int,
    offset: int,
    params: SegmentHistoryParams,
) -> Usual | None:
    """What a segment usually takes, `offset` s into the service day `base_epoch`."""
    means = history.memo(
        segment,
        (
            "usual",
            params.time_of_day,
            params.split_weekend,
            params.min_runs,
            params.keep_ratio,
        ),
        lambda runs: _means(runs, params),
    )
    kind = params.split_weekend and is_weekend(base_epoch)
    part = offset % DAY // params.time_of_day
    return means.get((kind, part)) or means.get((kind, None)) or means.get(None)


def _means(
    runs: Sequence[SegmentRun], params: SegmentHistoryParams
) -> dict[tuple[bool, int | None] | None, Usual]:
    """By kind of day and part of it, by kind of day, and over everything (None)."""
    groups: dict[tuple[bool, int | None] | None, list[float]] = {}
    for run in runs:
        kind = params.split_weekend and is_weekend(run.base_epoch)
        part = (run.departed - run.base_epoch) % DAY // params.time_of_day
        for key in ((kind, part), (kind, None), None):
            groups.setdefault(key, []).append(run.seconds)
    out = {}
    for key, values in groups.items():
        if key is not None and len(values) < params.min_runs:
            continue
        kept = without_outliers(values, params.keep_ratio)
        mean = sum(kept) / len(kept)
        out[key] = Usual(mean, sum((v - mean) ** 2 for v in kept) / len(kept))
    return out


def usual_dwell(history: History, stop: dict, max_dwell: int) -> float:
    """What a vehicle usually spends at a stop, the timetable's time if unknown."""

    def mean(_: Sequence[SegmentRun]) -> float | None:
        dwells = [min(max_dwell, d.seconds) for d in history.dwells(stop["stop_id"])]
        return sum(dwells) / len(dwells) if dwells else None

    known = history.memo((stop["stop_id"], ""), ("dwell", max_dwell), mean)
    return planned_dwell(stop) if known is None else known


@method
class SegmentHistory:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="segment-history",
        version=1,
        name={
            "en": "Usual travel times",
            "fr": "Temps de parcours habituels",
            "de": "Übliche Fahrzeiten",
        },
        summary={
            "en": "Adds up the time vehicles usually took on earlier days for each "
            "stretch between two stops still ahead, at that time of day.",
            "fr": "Additionne le temps que les véhicules ont mis les jours précédents "
            "entre chaque paire d'arrêts restante, à cette heure de la journée.",
            "de": "Addiert die Zeit, die Fahrzeuge an früheren Tagen zu dieser "
            "Tageszeit für jeden noch folgenden Abschnitt zwischen zwei Halten "
            "brauchten.",
        },
        needs=frozenset({Need.FIXES, Need.HISTORY}),
        credits=(
            Credit(
                project="TheTransitClock",
                authors="Michael Smith, Sean Og Crudden, Simon Berrebi and others",
                license="GPL-3.0-or-later",
                url="https://github.com/TheTransitClock/transitime",
                idea="Mean travel time per segment and time of day, after dropping "
                "outliers by their ratio to the mean.",
            ),
            Credit(
                project="bus_arrival_prediction",
                authors="Jun Wang",
                license="MIT",
                url="https://github.com/JoshuaW1990/bus_arrival_prediction",
                idea="Historical average travel time per segment.",
            ),
        ),
    )
    Params: ClassVar[type[EarlyParams]] = EarlyParams

    def predict(self, ctx: Context, params: EarlyParams) -> Prediction | None:
        progress = locate(ctx, params)
        history = ctx.history
        if progress is None or history is None:
            return None
        kept = 1 - (params.early_share or 0)

        def segment(k: int) -> float:
            usual = usual_seconds(history, ctx, k, progress.delay, params)
            mean = planned_seconds(ctx.stops, k) if usual is None else usual.mean
            return kept * mean

        return rollout_from(
            ctx,
            progress,
            segment,
            lambda k: kept * usual_dwell(history, ctx.stops[k], params.max_dwell),
            hold_early=params.floor_early,
        )
