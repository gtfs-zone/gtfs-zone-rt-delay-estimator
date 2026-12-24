from datetime import UTC, date, datetime

from gtfs_zone_rt_delay_estimator.engine import DAY_KEPT, Fleet
from gtfs_zone_rt_delay_estimator.predictors.base import Fix, Need
from tests.feed_day import MIDNIGHT, STOPS, hms, lat

HOUR = 3600
# A trip of 70 hours, 10 between stops.
LONG = [
    {
        "stop_id": f"S{i}",
        "stop_sequence": i,
        "arrival_time": hms(8 * HOUR + 10 * HOUR * i),
        "departure_time": hms(8 * HOUR + 10 * HOUR * i),
        "stop_lat": lat(i),
        "stop_lon": -73.0,
    }
    for i in range(STOPS)
]
DATE = datetime.fromtimestamp(MIDNIGHT, UTC).date()


def _fleet():
    return Fleet(UTC, {Need.FIXES, Need.RECENT})


def _base(fleet, hours, service_date):
    fix = Fix(MIDNIGHT + hours * HOUR, lat((hours - 8) / 10), -73.0)
    seen = fleet.observe("k", "T", LONG, fix, service_date)
    return seen._context.base_epoch


def test_the_service_date_wins_over_the_search():
    # 34 h into the trip's day is also 10 h into the next one.
    assert _base(_fleet(), 34, DATE) == MIDNIGHT
    assert _base(_fleet(), 34, None) == MIDNIGHT + 24 * HOUR
    assert _base(_fleet(), 34, date(2026, 7, 25)) == MIDNIGHT + 24 * HOUR


def test_a_running_trips_events_outlive_its_day():
    fleet = _fleet()
    _base(fleet, 9, DATE)
    late = DAY_KEPT // HOUR + 6
    _base(fleet, late, DATE)
    kept = fleet._recent[MIDNIGHT]
    fleet.prune(MIDNIGHT + late * HOUR)
    assert fleet._recent == {MIDNIGHT: kept}
    other = Fix(MIDNIGHT + (late + 7) * HOUR, lat(0), -73.0)
    fleet.observe("other", "T", LONG, other, date(2026, 7, 26))
    fleet.prune(other.timestamp)
    assert MIDNIGHT not in fleet._recent
