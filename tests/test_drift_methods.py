"""delay-drift and segment-kalman, on the trip of test_history_methods."""

import pytest

from gtfs_zone_rt_delay_estimator.predictors.segment_kalman import (
    SegmentKalmanParams,
    filtered_speed,
)
from gtfs_zone_rt_delay_estimator.segments import Recent, SegmentRun
from tests.test_history_methods import BASE, NOW, S1_S2, _drove, _earlier, _seconds


def test_drift_adds_the_median_change():
    # Scheduled at 600 s, like the trip's own segments.
    history = _earlier(S1_S2, [630, 640, 2000])
    assert _seconds("delay-drift", history) == (640, 600)


def test_drift_ignores_runs_without_a_timetable():
    run = SegmentRun(BASE, BASE + 900, None, BASE)
    assert _seconds("delay-drift", [(S1_S2, run)]) == (600, 600)


def _run(left, seconds):
    return SegmentRun(left, left + seconds, None, 0)


def test_the_filter_follows_the_formulas():
    params = SegmentKalmanParams(
        speed_drift=0.01, vehicle_deviation=1.5, start_deviation=2, time_error=0
    )
    first = filtered_speed([_run(0, 100)], 1000, 200, params)
    # 5 m/s with variance 4 meets 10 m/s with variance 2.25.
    assert first == pytest.approx(5 + 5 * 4 / 6.25)
    variance = 1 / (1 / 4 + 1 / 2.25) + (200 * 0.01) ** 2
    second = filtered_speed([_run(0, 100), _run(200, 100)], 1000, 200, params)
    assert second == pytest.approx(first + (10 - first) * variance / (variance + 2.25))


def test_a_badly_timed_run_counts_less():
    exact = SegmentKalmanParams(time_error=0)
    vague = SegmentKalmanParams(time_error=60)
    runs = [_run(0, 100)]
    assert filtered_speed(runs, 1000, 200, exact) > filtered_speed(
        runs, 1000, 200, vague
    )


def test_the_filter_starts_from_the_first_run_without_a_timetable():
    params = SegmentKalmanParams()
    assert filtered_speed([_run(0, 0), _run(0, 100)], 1000, 0, params) == 10
    assert filtered_speed([], 1000, 0, params) is None


def test_kalman_is_the_timetable_until_a_vehicle_passes():
    assert _seconds("segment-kalman") == (600, 600)
    recent = Recent()
    for run in range(6):
        _drove(recent, run, NOW - 3000 + 100 * run, 1200)
    slower, untouched = _seconds("segment-kalman", recent=recent, vehicle_deviation=1.5)
    assert 1000 < slower < 1200 and untouched == 600
