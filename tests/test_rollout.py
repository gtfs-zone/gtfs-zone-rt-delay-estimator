from gtfs_zone_rt_delay_estimator.predictors.base import Context
from gtfs_zone_rt_delay_estimator.rollout import rollout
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
