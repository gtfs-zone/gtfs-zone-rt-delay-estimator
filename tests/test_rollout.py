import subprocess
import sys

from gtfs_zone_rt_delay_estimator.predictors.base import Context
from gtfs_zone_rt_delay_estimator.rollout import (
    planned_dwell,
    planned_seconds,
    rollout,
)
from tests.test_trip_math import EIGHT, THREE_STOPS

# Arrive and leave at 08:00/08:01, 08:10/08:11 and 08:20/08:21.
CTX = Context(EIGHT + 240, 1, "T", 0, THREE_STOPS)


def test_adds_up_segments_and_dwells():
    p = rollout(CTX, 1, 60.4, lambda k: 100, lambda k: 20)
    times = [(u["arrival_time"], u["departure_time"]) for u in p.stop_time_updates]
    at = EIGHT + 240
    assert times == [(at + 60, at + 80), (at + 180, at + 200)]
    assert p.stop_sequence == 2
    assert p.delay == p.stop_time_updates[0]["arrival_delay"] == -300


def test_hold_early_waits_for_the_scheduled_departure():
    p = rollout(CTX, 1, 60, lambda k: 100, hold_early=True)
    first, second = p.stop_time_updates
    assert first["departure_time"] == EIGHT + 660
    assert second["arrival_time"] == EIGHT + 760


def test_no_stop_left():
    assert rollout(CTX, 3, 0, lambda k: 100) is None


def _untimed(*indexes):
    times = [("08:00:00", "08:00:00"), ("08:04:00", "08:05:00"), ("08:10:00",) * 2]
    return [
        {
            "arrival_time": None if i in indexes else a,
            "departure_time": None if i in indexes else d,
        }
        for i, (a, d) in enumerate(times)
    ]


def test_the_timetables_seconds():
    stops = _untimed()
    assert [planned_seconds(stops, k) for k in (0, 1)] == [240, 300]
    assert [planned_dwell(s) for s in stops] == [0, 60, 0]


def test_untimed_stops_share_the_time_between_timed_ones():
    stops = _untimed(1)
    assert [planned_seconds(stops, k) for k in (0, 1)] == [300, 300]
    assert planned_dwell(stops[1]) == 0
    assert planned_seconds(_untimed(0, 1, 2), 0) == 0


def test_can_be_imported_before_the_methods():
    code = "import gtfs_zone_rt_delay_estimator.rollout"
    subprocess.run([sys.executable, "-c", code], check=True)
