"""Where replay takes a trip's schedule from: the GTFS or the package."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from gtfs_zone_rt_delay_estimator import replay as replay_module
from gtfs_zone_rt_delay_estimator.replay import FeedDay
from gtfs_zone_rt_delay_estimator.timestamps import iso
from gtfs_zone_rt_delay_estimator.trip_math import parse_gtfs_time
from tests.feed_day import HEADWAY, STOPS, TRIPS, gtfs, hms, tables


def _load(visits):
    performed, _, locations = tables()
    return FeedDay.from_rows(performed, visits, locations, gtfs())


def _times(day, trip):
    [found] = [t for t in day.trips if t.trip_id_performed == trip]
    assert found.stops == found.all_stops
    return [(s["arrival_time"], s["departure_time"]) for s in found.stops]


def _due(start):
    return [(hms(start + HEADWAY * i),) * 2 for i in range(STOPS)]


def test_a_corrected_trip_takes_the_packages_times():
    day = _load(tables()[1])
    for trip, (start, _, _) in TRIPS.items():
        assert _times(day, trip) == _due(start)


def test_without_scheduled_times_the_gtfs_is_used():
    assert _times(_load([]), "T4") == _due(TRIPS["T4"][0] + 3600)


@pytest.mark.parametrize("left_out", ["row", "time"])
def test_a_corrected_trip_never_mixes_in_gtfs_times(left_out):
    visits = tables()[1]
    [row] = [
        r
        for r in visits
        if r["trip_id_performed"] == "T4" and r["trip_stop_sequence"] == "3"
    ]
    if left_out == "row":
        visits.remove(row)
    else:
        row.update(schedule_arrival_time="", schedule_departure_time="")
    expected = _due(TRIPS["T4"][0])
    expected[2] = (None, None)
    assert _times(_load(visits), "T4") == expected


def test_a_missing_row_changes_nothing_on_a_trip_that_agrees():
    visits = [r for r in tables()[1] if r["trip_stop_sequence"] != "3"]
    assert _times(_load(visits), "T1") == _due(TRIPS["T1"][0])


def test_actual_times_never_reach_the_schedule():
    visits = tables()[1]
    before = [t.stops for t in _load(visits).trips]
    for r in visits:
        r.update(actual_arrival_time=iso(1), actual_departure_time=iso(2))
    assert [t.stops for t in _load(visits).trips] == before


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1), date(2026, 7, 1)])
@pytest.mark.parametrize("from_noon", [True, False])
def test_the_packages_day_start_is_recognised(day, from_noon):
    tz = ZoneInfo("America/New_York")
    midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
    noon = midnight.replace(hour=12).astimezone(UTC)
    start = int((noon - timedelta(hours=12) if from_noon else midnight).timestamp())
    stops = [
        {"stop_sequence": i, "arrival_time": t, "departure_time": t}
        for i, t in enumerate(("08:00:00", "08:10:00", "08:20:00"))
    ]
    # The last stop is corrected by an hour.
    times = {i: (start + s,) * 2 for i, s in enumerate((28800, 29400, 33600))}
    key, name = "T", day.isoformat()
    starts = replay_module._package_day_starts(
        {key: (name, key)}, {key: times}, {key: stops}, tz
    )
    assert starts == {name: start}


def test_times_before_the_service_day_survive():
    text = replay_module._gtfs_text(-600)
    assert parse_gtfs_time(text) == -600
