"""Builds the `History` of a feed from earlier days' published `stop_visits`.

A day's `stop_visits` appear only after its nightly build, so a live worker on
day D would have the days up to D - build_lag_days - 1 and no later ones. The
same bound applies here, or a replay would know more than the worker did.
"""

from collections.abc import Iterable, Iterator, Mapping
from datetime import date, datetime, timedelta, tzinfo
from itertools import pairwise

from gtfs_zone_rt_delay_estimator.segments import Dwell, History, Observed, SegmentRun
from gtfs_zone_rt_delay_estimator.timestamps import epoch
from gtfs_zone_rt_delay_estimator.trip_math import service_day_start

MIN_BUILD_LAG_DAYS = 1

Row = Mapping[str, str]


def newest_history_date(day: date, build_lag_days: int = MIN_BUILD_LAG_DAYS) -> date:
    """The last service day already published when `day` began."""
    return day - timedelta(days=build_lag_days + 1)


def history_dates(
    day: date, count: int, build_lag_days: int = MIN_BUILD_LAG_DAYS
) -> list[date]:
    """The `count` service days to learn from on `day`, oldest first."""
    newest = newest_history_date(day, build_lag_days)
    return [newest - timedelta(days=i) for i in reversed(range(count))]


def service_day_of(base_epoch: int, tz: tzinfo) -> date:
    """The service day that starts (`service_day_start`) at `base_epoch`."""
    return datetime.fromtimestamp(base_epoch + 12 * 3600, tz).date()


def load_day(rows: Iterable[Row], service_date: date, tz: tzinfo) -> History:
    """What one day's `stop_visits` say. `History.joined` puts days together."""
    return History(_observed(rows, service_day_start(service_date, tz)))


def load_history(
    visits: Iterable[tuple[date, Iterable[Row]]],
    day: date,
    tz: tzinfo,
    build_lag_days: int = MIN_BUILD_LAG_DAYS,
) -> History:
    """What a method may know on service day `day`.

    visits: each earlier service date with its `stop_visits` rows, oldest first.
    Read lazily, one day at a time.
    tz: the agency's zone.
    Raises ValueError for a date after `newest_history_date`.
    """
    newest = newest_history_date(day, build_lag_days)
    days = []
    for service_date, rows in visits:
        if service_date > newest:
            raise ValueError(
                f"history for {service_date} was not published yet (newest: {newest})"
            )
        days.append(load_day(rows, service_date, tz))
    return History.joined(days)


def _observed(rows: Iterable[Row], base: int) -> Iterator[Observed]:
    trips: dict[str, list[Row]] = {}
    for row in rows:
        if row.get("actual_arrival_time") or row.get("actual_departure_time"):
            trips.setdefault(row["trip_id_performed"], []).append(row)
    for trip in trips.values():
        trip.sort(key=_sequence)
        yield from _trip_observed(trip, base)


def _sequence(row: Row) -> int:
    return int(row["trip_stop_sequence"])


def _times(row: Row, kind: str) -> tuple[int | None, int | None]:
    """(arrival, departure), each filled from the other."""
    arrival = epoch(row.get(f"{kind}_arrival_time"))
    departure = epoch(row.get(f"{kind}_departure_time"))
    return (
        departure if arrival is None else arrival,
        arrival if departure is None else departure,
    )


def _trip_observed(trip: list[Row], base: int) -> Iterator[Observed]:
    for row in trip:
        if row.get("actual_arrival_time") and row.get("actual_departure_time"):
            arrived, departed = _times(row, "actual")
            assert arrived is not None and departed is not None
            yield row["stop_id"], Dwell(arrived, departed, base)
    for a, b in pairwise(trip):
        departed, arrived = _times(a, "actual")[1], _times(b, "actual")[0]
        if _sequence(b) != _sequence(a) + 1 or departed is None or arrived is None:
            continue
        # Stops closer together than the archive's "at the stop" radius overlap.
        if arrived < departed:
            continue
        left, due = _times(a, "schedule")[1], _times(b, "schedule")[0]
        scheduled = None if left is None or due is None else due - left
        yield (
            (a["stop_id"], b["stop_id"]),
            SegmentRun(departed, arrived, scheduled, base),
        )
