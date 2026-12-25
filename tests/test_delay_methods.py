"""gps-decay and gps-slack, against gps on the same fix."""

import pytest

from gtfs_zone_rt_delay_estimator.predictors.base import Context, Fix
from gtfs_zone_rt_delay_estimator.variants import Variant

EIGHT = 8 * 3600


def _stops(dwell):
    """Four stops 0.1 degrees and 10 min apart, `dwell` s at each."""

    def hms(t):
        return f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"

    return [
        {
            "stop_id": f"S{i}",
            "stop_sequence": i,
            "arrival_time": hms(EIGHT + 600 * i),
            "departure_time": hms(EIGHT + 600 * i + dwell),
            "stop_lat": 45.0 + 0.1 * i,
            "stop_lon": -73.0,
        }
        for i in range(4)
    ]


def _delays(method, late, dwell=0, **params):
    """(arrival, departure) delays at stops 1 to 3 of a vehicle halfway to stop 1."""
    now = EIGHT + dwell + (600 - dwell) // 2 + late
    ctx = Context(now, 1, "T", 0, _stops(dwell), Fix(now, 45.05, -73.0))
    variant = Variant.build(method, params)
    updates = variant.method.predict(ctx, variant.params).stop_time_updates
    assert [u["stop_sequence"] for u in updates] == [1, 2, 3]
    return [(u["arrival_delay"], u["departure_delay"]) for u in updates]


@pytest.mark.parametrize("late", [-120, 0, 240])
@pytest.mark.parametrize("floor_early", [True, False])
def test_without_slack_or_decay_both_are_gps(late, floor_early):
    expected = _delays("gps", late, floor_early=floor_early)
    assert _delays("gps-slack", late, floor_early=floor_early) == expected
    never = {"half_life": 1e12, "floor_early": floor_early}
    assert _delays("gps-decay", late, **never) == expected


def test_decay_halves_the_delay_every_half_life():
    # The stops are 300, 900 and 1500 scheduled seconds ahead.
    delays = _delays("gps-decay", 240, half_life=600)
    assert delays == [(170, 170), (85, 85), (42, 42)]


def test_decay_applies_to_earliness_when_it_is_not_floored():
    assert _delays("gps-decay", -240, half_life=600, floor_early=False) == [
        (-170, -170),
        (-85, -85),
        (-42, -42),
    ]
    assert _delays("gps-decay", -240, half_life=600) == [(-170, 0), (0, 0), (0, 0)]


def test_decay_never_goes_back_in_time():
    delays = _delays("gps-decay", 7200, half_life=60)
    arrivals = [600 * (i + 1) + d for i, (d, _) in enumerate(delays)]
    assert arrivals[0] >= 300 + 7200 and arrivals == sorted(arrivals)


def test_slack_is_used_up_stop_by_stop():
    assert _delays("gps-slack", 90, dwell=60) == [(90, 30), (30, 0), (0, 0)]


def test_running_slack():
    # A tenth of 300 s to the next stop, then of 600 s.
    delays = _delays("gps-slack", 100, running_slack=0.1)
    assert delays == [(70, 70), (10, 10), (0, 0)]
