from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from gtfs_zone_rt_delay_estimator.trip_math import (
    DEPART_DIST,
    DEPART_DIST_MOVING,
    build_stop_time_updates,
    compute_progress,
    find_segment_and_ratio,
    parse_gtfs_time,
    scheduled_position,
    scheduled_span,
    service_day_start,
)
from gtfs_zone_rt_delay_estimator.trip_math import (
    service_day_base as _service_day_base,
)


def service_day_base(fix, tz, stops):
    return _service_day_base(fix, tz, scheduled_span(stops))


# ---------------------------------------------------------------------------
# parse_gtfs_time
# ---------------------------------------------------------------------------


def test_parse_gtfs_time_normal():
    assert parse_gtfs_time("08:30:00") == 8 * 3600 + 30 * 60


def test_parse_gtfs_time_past_midnight():
    # GTFS allows times past 24:00 for trips that run after midnight
    assert parse_gtfs_time("25:05:30") == 25 * 3600 + 5 * 60 + 30


def test_parse_gtfs_time_midnight():
    assert parse_gtfs_time("00:00:00") == 0


# ---------------------------------------------------------------------------
# find_segment_and_ratio
# ---------------------------------------------------------------------------

# Three stops along a meridian (same lon, increasing lat):
#   stop 0: lat=45.0, lon=-73.0
#   stop 1: lat=45.1, lon=-73.0
#   stop 2: lat=45.2, lon=-73.0
LATS = [45.0, 45.1, 45.2]
LONS = [-73.0, -73.0, -73.0]


def test_find_segment_midpoint_first_segment():
    seg, t = find_segment_and_ratio(45.05, -73.0, LATS, LONS)
    assert seg == 0
    assert t == pytest.approx(0.5, abs=1e-6)


def test_find_segment_midpoint_second_segment():
    seg, t = find_segment_and_ratio(45.15, -73.0, LATS, LONS)
    assert seg == 1
    assert t == pytest.approx(0.5, abs=1e-6)


def test_find_segment_at_first_stop():
    seg, t = find_segment_and_ratio(45.0, -73.0, LATS, LONS)
    assert seg == 0
    assert t == pytest.approx(0.0, abs=1e-6)


def test_find_segment_at_last_stop():
    seg, t = find_segment_and_ratio(45.2, -73.0, LATS, LONS)
    assert seg == 1
    assert t == pytest.approx(1.0, abs=1e-6)


def test_find_segment_before_first_stop_clamps():
    # Point south of all stops should clamp to segment 0, t=0
    seg, t = find_segment_and_ratio(44.9, -73.0, LATS, LONS)
    assert seg == 0
    assert t == pytest.approx(0.0, abs=1e-6)


def test_find_segment_after_last_stop_clamps():
    # Point north of all stops should clamp to segment 1, t=1
    seg, t = find_segment_and_ratio(45.3, -73.0, LATS, LONS)
    assert seg == 1
    assert t == pytest.approx(1.0, abs=1e-6)


def test_find_segment_nearest_to_a_stop_ends_the_segment_before():
    # Off to the side of stop 1, where both segments are exactly as near.
    seg, t = find_segment_and_ratio(45.1, -73.001, LATS, LONS)
    assert (seg, round(t, 9)) == (0, 1)


def test_find_segment_on_a_retraced_line_is_the_first_pass():
    for step in range(1, 100):
        lat = 45.0 + step / 1000
        seg, _ = find_segment_and_ratio(lat, -73.0003, [45.0, 45.1, 45.0], LONS)
        assert seg == 0


# ---------------------------------------------------------------------------
# compute_progress
# ---------------------------------------------------------------------------


def _stops(departure_0, arrival_1):
    """Two stops along the meridian with given schedule times."""
    return [
        {
            "stop_sequence": 1,
            "stop_id": "A",
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": departure_0,
            "departure_time": departure_0,
        },
        {
            "stop_sequence": 2,
            "stop_id": "B",
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": arrival_1,
            "departure_time": arrival_1,
        },
    ]


def test_compute_progress_on_time():
    # Vehicle exactly halfway, exactly on schedule → delay 0
    stops = _stops("08:00:00", "08:10:00")
    # Halfway = 8:05:00 local = 29100 s
    progress = compute_progress(45.05, -73.0, 8 * 3600 + 5 * 60, stops)
    assert progress.delay == 0


def test_compute_progress_late():
    stops = _stops("08:00:00", "08:10:00")
    # Vehicle halfway but 2 minutes late
    progress = compute_progress(45.05, -73.0, 8 * 3600 + 7 * 60, stops)
    assert progress.delay == 2 * 60


def test_compute_progress_early():
    stops = _stops("08:00:00", "08:10:00")
    # Vehicle halfway but 1 minute early
    progress = compute_progress(45.05, -73.0, 8 * 3600 + 4 * 60, stops)
    assert progress.delay == -60


def test_compute_progress_at_first_stop():
    # At stop 0 exactly, scheduled time = departure of stop 0 = 28800
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(45.0, -73.0, 8 * 3600, stops)
    assert progress.delay == 0


def test_compute_progress_at_last_stop():
    # At stop 1 exactly, scheduled time = arrival of stop 1 = 29400
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(45.1, -73.0, 8 * 3600 + 10 * 60, stops)
    assert progress.delay == 0


def test_compute_progress_next_index_is_the_stop_ahead():
    stops = [
        {
            "stop_sequence": 1,
            "stop_id": "A",
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
        },
        {
            "stop_sequence": 2,
            "stop_id": "B",
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
        {
            "stop_sequence": 3,
            "stop_id": "C",
            "stop_lat": 45.2,
            "stop_lon": -73.0,
            "arrival_time": "08:20:00",
            "departure_time": "08:20:00",
        },
    ]
    # Between stops 2 and 3 → heading for stop 3, which is index 2
    progress = compute_progress(45.15, -73.0, 8 * 3600 + 15 * 60, stops)
    assert progress.next_index == 2
    assert progress.stops[progress.next_index]["stop_sequence"] == 3


def test_compute_progress_returns_stops_sorted():
    stops = [
        {
            "stop_sequence": 2,
            "stop_id": "B",
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
        {
            "stop_sequence": 1,
            "stop_id": "A",
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
        },
    ]
    progress = compute_progress(45.05, -73.0, 8 * 3600 + 5 * 60, stops)
    assert [s["stop_sequence"] for s in progress.stops] == [1, 2]


def test_compute_progress_missing_coordinates():
    stops = [
        {
            "stop_sequence": 1,
            "stop_lat": None,
            "stop_lon": -73.0,
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
        },
        {
            "stop_sequence": 2,
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
    ]
    assert compute_progress(45.05, -73.0, 8 * 3600 + 5 * 60, stops) is None


def test_compute_progress_single_stop_returns_none():
    stops = [
        {
            "stop_sequence": 1,
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
        },
    ]
    assert compute_progress(45.0, -73.0, 8 * 3600, stops) is None


def test_compute_progress_missing_time_returns_none():
    stops = [
        {
            "stop_sequence": 1,
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": None,
            "departure_time": None,
        },
        {
            "stop_sequence": 2,
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
    ]
    assert compute_progress(45.05, -73.0, 8 * 3600 + 5 * 60, stops) is None


def test_compute_progress_unsorted_stop_sequence():
    # Stops provided out of order, should still work
    stops = [
        {
            "stop_sequence": 2,
            "stop_lat": 45.1,
            "stop_lon": -73.0,
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
        {
            "stop_sequence": 1,
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
        },
    ]
    progress = compute_progress(45.05, -73.0, 8 * 3600 + 5 * 60, stops)
    assert progress.delay == 0


# ---------------------------------------------------------------------------
# compute_progress: holding at the origin
# ---------------------------------------------------------------------------

# Metres per degree of latitude, for placing fixes north of stop A.
M_PER_DEG = 111_195
EIGHT = 8 * 3600


def _north(metres):
    return 45.0 + metres / M_PER_DEG


def test_origin_hold_before_departure():
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(45.0, -73.0, EIGHT - 5 * 60, stops)
    assert progress.next_index == 0
    assert progress.delay == 0


def test_origin_hold_after_departure_time_is_late():
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(_north(50), -73.0, EIGHT + 3 * 60, stops)
    assert progress.next_index == 0
    assert progress.delay == 3 * 60


def test_origin_hold_beside_the_stop():
    # Far from the origin but sideways, so no closer to the next stop.
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(45.0, -73.0 + 0.005, EIGHT - 60, stops)
    assert progress.next_index == 0
    assert progress.delay == 0


def test_departed_past_depart_dist_can_be_early():
    stops = _stops("08:00:00", "08:10:00")
    progress = compute_progress(_north(DEPART_DIST + 50), -73.0, EIGHT - 60, stops)
    assert progress.next_index == 1
    assert progress.delay < 0


def test_departed_sooner_when_moving_toward_next_stop():
    stops = _stops("08:00:00", "08:10:00")
    lat = _north(DEPART_DIST_MOVING + 10)
    assert compute_progress(lat, -73.0, EIGHT, stops, 0.0, 8.0).next_index == 1
    # Same spot: no heading, pointing away, or too slow all keep it held.
    assert compute_progress(lat, -73.0, EIGHT, stops).next_index == 0
    assert compute_progress(lat, -73.0, EIGHT, stops, 180.0, 8.0).next_index == 0
    assert compute_progress(lat, -73.0, EIGHT, stops, 0.0, 0.5).next_index == 0


def test_short_first_segment_departs_at_half_its_length():
    leg = DEPART_DIST  # shorter than 2 * DEPART_DIST
    stops = _stops("08:00:00", "08:02:00")
    stops[1]["stop_lat"] = _north(leg)
    assert compute_progress(_north(leg * 0.4), -73.0, EIGHT, stops).next_index == 0
    assert compute_progress(_north(leg * 0.6), -73.0, EIGHT, stops).next_index == 1


def test_loop_trip_back_at_origin_is_not_held():
    stops = [
        *_stops("08:00:00", "08:10:00"),
        {
            "stop_sequence": 3,
            "stop_id": "A",
            "stop_lat": 45.0,
            "stop_lon": -73.0,
            "arrival_time": "08:20:00",
            "departure_time": "08:20:00",
        },
    ]
    assert compute_progress(_north(20), -73.0, EIGHT - 60, stops).next_index == 0
    assert compute_progress(_north(20), -73.0, EIGHT + 19 * 60, stops).next_index != 0


def _out_and_back():
    """A, B, A, B, C 10 min apart, from 08:00."""
    lats = {"A": 45.0, "B": 45.1, "C": 45.2}
    return [
        {
            "stop_sequence": i,
            "stop_id": s,
            "stop_lat": lats[s],
            "stop_lon": -73.0,
            "arrival_time": f"08:{10 * i:02d}:00",
            "departure_time": f"08:{10 * i + 2:02d}:00",
        }
        for i, s in enumerate("ABABC")
    ]


@pytest.mark.parametrize(
    ("minutes", "position"),
    [(-5, 0), (1, 0), (6, 0.5), (10, 1), (11, 1), (16, 1.5), (40, 4), (99, 4)],
)
def test_scheduled_position(minutes, position):
    assert scheduled_position(_out_and_back(), EIGHT + 60 * minutes) == position


def test_limits_pick_the_pass_the_schedule_allows():
    stops, limits = _out_and_back(), {"max_early": 300, "max_late": 300}

    def next_index(minutes, **limits):
        at = EIGHT + 60 * minutes
        return compute_progress(45.05, -73.0, at, stops, **limits).next_index

    assert [next_index(m) for m in (6, 16, 26)] == [1, 1, 1]
    assert [next_index(m, **limits) for m in (6, 16, 26)] == [1, 2, 3]


def test_a_vehicle_far_off_before_it_can_have_left_is_held_at_the_origin():
    progress = compute_progress(45.05, -73.0, EIGHT - 600, _out_and_back(), max_early=0)
    assert (progress.delay, progress.next_index) == (0, 0)


# ---------------------------------------------------------------------------
# service_day_base
# ---------------------------------------------------------------------------

TZ = ZoneInfo("America/New_York")


def _epoch(year, month, day, hour, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp())


def _midnight(year, month, day):
    return int(datetime(year, month, day, 0, 0, tzinfo=TZ).timestamp())


def test_service_day_base_daytime_uses_own_date():
    stops = _stops("08:00:00", "08:10:00")
    fix = _epoch(2026, 7, 24, 8, 5)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 24)


def test_service_day_base_after_midnight_uses_previous_date():
    # Trip runs 23:00 -> 25:30 (i.e. 01:30 the next calendar day)
    stops = _stops("23:00:00", "25:30:00")
    fix = _epoch(2026, 7, 25, 1, 0)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 24)


def test_service_day_base_after_midnight_gives_a_sane_delay():
    stops = _stops("23:00:00", "25:30:00")
    # Halfway between the two stops = 24:15:00 on the service day = 00:15 local
    fix = _epoch(2026, 7, 25, 0, 15)
    base = service_day_base(fix, TZ, stops)
    progress = compute_progress(45.05, -73.0, fix - base, stops)
    assert progress.delay == 0


def test_service_day_base_looks_back_as_far_as_the_trip_runs():
    # Runs on the third day, 60:00 to 62:00.
    stops = _stops("60:00:00", "62:00:00")
    fix = _epoch(2026, 7, 24, 13)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 22)
    # Fits no day: 02:00 is 50 h after the start of two days before.
    fix = _epoch(2026, 7, 24, 2)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 24)


def test_service_day_base_falls_back_to_own_date_when_nothing_fits():
    stops = _stops("08:00:00", "08:10:00")
    # Middle of the night, nowhere near the trip's span on either candidate day
    fix = _epoch(2026, 7, 24, 3, 0)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 24)


def test_service_day_base_untimed_stops_falls_back():
    stops = [
        {"stop_sequence": 1, "arrival_time": None, "departure_time": None},
        {"stop_sequence": 2, "arrival_time": None, "departure_time": None},
    ]
    fix = _epoch(2026, 7, 24, 8, 5)
    assert service_day_base(fix, TZ, stops) == _midnight(2026, 7, 24)


@pytest.mark.parametrize("day", [(2026, 3, 8), (2026, 11, 1)])
def test_schedule_times_are_right_on_a_day_the_clocks_change(day):
    stops = _stops("08:00:00", "08:10:00")
    fix = _epoch(*day, 8, 5)
    base = service_day_base(fix, TZ, stops)
    assert base == service_day_start(date(*day), TZ) == _epoch(*day, 12) - 12 * 3600
    assert base != _midnight(*day)
    updates = build_stop_time_updates(stops, 0, base, 0)
    assert [u["arrival_time"] for u in updates] == [
        _epoch(*day, 8),
        _epoch(*day, 8, 10),
    ]


@pytest.mark.parametrize("day", [(2026, 3, 7), (2026, 10, 31)])
def test_a_trip_running_into_the_clock_change_keeps_its_own_day(day):
    stops = _stops("23:00:00", "26:30:00")
    fix = _epoch(*day, 23) + 3 * 3600
    base = service_day_base(fix, TZ, stops)
    assert base == _midnight(*day)
    assert fix - base == 26 * 3600


# ---------------------------------------------------------------------------
# build_stop_time_updates
# ---------------------------------------------------------------------------

THREE_STOPS = [
    {
        "stop_sequence": 1,
        "stop_id": "A",
        "arrival_time": "08:00:00",
        "departure_time": "08:01:00",
    },
    {
        "stop_sequence": 2,
        "stop_id": "B",
        "arrival_time": "08:10:00",
        "departure_time": "08:11:00",
    },
    {
        "stop_sequence": 3,
        "stop_id": "C",
        "arrival_time": "08:20:00",
        "departure_time": "08:21:00",
    },
]
BASE = _midnight(2026, 7, 24)


def test_build_stop_time_updates_starts_at_next_index():
    updates = build_stop_time_updates(THREE_STOPS, 1, BASE, 0)
    assert [u["stop_sequence"] for u in updates] == [2, 3]
    assert [u["stop_id"] for u in updates] == ["B", "C"]


def test_build_stop_time_updates_times_are_absolute_and_delayed():
    delay = 120
    updates = build_stop_time_updates(THREE_STOPS, 1, BASE, delay)
    assert updates[0]["arrival_time"] == BASE + parse_gtfs_time("08:10:00") + delay
    assert updates[0]["departure_time"] == BASE + parse_gtfs_time("08:11:00") + delay
    assert updates[0]["arrival_delay"] == delay
    assert updates[0]["departure_delay"] == delay


def test_build_stop_time_updates_times_increase_along_the_trip():
    updates = build_stop_time_updates(THREE_STOPS, 0, BASE, 60)
    times = [u["arrival_time"] for u in updates]
    assert times == sorted(times)
    assert len(set(times)) == len(times)


def test_build_stop_time_updates_delay_propagates_unchanged():
    updates = build_stop_time_updates(THREE_STOPS, 0, BASE, 45)
    assert {u["arrival_delay"] for u in updates} == {45}


def test_build_stop_time_updates_arrival_only_stop():
    stops = [
        {
            "stop_sequence": 1,
            "stop_id": "A",
            "arrival_time": "08:00:00",
            "departure_time": None,
        },
    ]
    updates = build_stop_time_updates(stops, 0, BASE, 30)
    assert updates[0]["arrival_time"] == BASE + parse_gtfs_time("08:00:00") + 30
    # Departure falls back to the arrival time rather than being dropped
    assert updates[0]["departure_time"] == updates[0]["arrival_time"]


def test_build_stop_time_updates_skips_untimed_stop():
    stops = [
        {
            "stop_sequence": 1,
            "stop_id": "A",
            "arrival_time": None,
            "departure_time": None,
        },
        {
            "stop_sequence": 2,
            "stop_id": "B",
            "arrival_time": "08:10:00",
            "departure_time": "08:10:00",
        },
    ]
    updates = build_stop_time_updates(stops, 0, BASE, 0)
    assert [u["stop_sequence"] for u in updates] == [2]


def test_build_stop_time_updates_at_last_stop_is_single_entry():
    updates = build_stop_time_updates(THREE_STOPS, 2, BASE, 0)
    assert [u["stop_sequence"] for u in updates] == [3]


def test_build_stop_time_updates_early_only_for_next_arrival():
    updates = build_stop_time_updates(THREE_STOPS, 1, BASE, -120)
    assert updates[0]["arrival_delay"] == -120
    assert updates[0]["arrival_time"] == BASE + parse_gtfs_time("08:10:00") - 120
    # The vehicle holds at the next stop, so it leaves and runs on schedule.
    assert updates[0]["departure_delay"] == 0
    assert updates[0]["departure_time"] == BASE + parse_gtfs_time("08:11:00")
    assert updates[1]["arrival_delay"] == 0
    assert updates[1]["arrival_time"] == BASE + parse_gtfs_time("08:20:00")
