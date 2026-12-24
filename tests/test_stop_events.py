import pytest

from gtfs_zone_rt_delay_estimator.stop_events import MAX_GAP, StopEventDetector
from tests.feed_day import HEADWAY, MIDNIGHT, hms, lat

START = 8 * 3600


def _stops(positions, step=HEADWAY):
    return [
        {
            "stop_id": f"S{p}",
            "stop_sequence": i + 1,
            "arrival_time": hms(START + step * i),
            "departure_time": hms(START + step * i),
            "stop_lat": lat(p),
            "stop_lon": -73.0,
        }
        for i, p in enumerate(positions)
    ]


def _run(stops, fixes):
    """(kind, stop_index, time, known_at, approx), times from the trip's start."""
    detector = StopEventDetector(7, stops)
    base = MIDNIGHT + START
    out = []
    for t, where in fixes:
        for e in detector.observe(base + t, lat(where), -73.0, MIDNIGHT):
            assert e.run == 7
            assert e.delay == e.time - base - HEADWAY * e.stop_index
            out.append(
                (e.kind, e.stop_index, e.time - base, e.known_at - base, e.approx)
            )
    return out


def test_a_departure_is_known_only_at_the_next_fix():
    fixes = [(-60, 0), (0, 0), (30, 0.3), (180, 1), (200, 1), (230, 1.5)]
    assert _run(_stops([0, 1, 2]), fixes) == [
        ("departure", 0, 0, 30, False),
        ("arrival", 1, 180, 180, False),
        ("departure", 1, 200, 230, False),
    ]


def test_a_stop_passed_between_fixes_is_interpolated():
    events = _run(_stops([0, 1, 2]), [(0, 0), (120, 0.5), (240, 1.5)])
    assert events[1:] == [
        ("arrival", 1, 180, 240, True),
        ("departure", 1, 180, 240, True),
    ]


def test_no_interpolation_across_a_long_gap():
    fixes = [(0, 0), (60, 0.5), (61 + MAX_GAP, 1.5), (100 + MAX_GAP, 2)]
    assert [e[:2] for e in _run(_stops([0, 1, 2]), fixes)] == [
        ("departure", 0),
        ("arrival", 2),
    ]


def test_an_old_fix_reveals_nothing():
    assert len(_run(_stops([0, 1, 2]), [(0, 0), (30, 0.5), (30, 1), (10, 2)])) == 1


def test_a_wait_before_the_trip_is_not_an_arrival_at_its_end():
    # A loop: the last stop is the first one.
    events = _run(_stops([0, 1, 2, 1, 0]), [(-600, 0), (-300, 0), (0, 0), (60, 0.4)])
    assert events == [("departure", 0, 0, 60, False)]


def test_an_out_and_back_trip_counts_each_pass_once():
    where = (0, 0.5, 1, 1.5, 2, 1.5, 1, 0.5)
    fixes = [(90 * n, p) for n, p in enumerate(where)]
    events = _run(_stops([0, 1, 2, 1, 0]), fixes)
    assert [(k, i) for k, i, *_ in events] == [
        ("departure", 0),
        ("arrival", 1),
        ("departure", 1),
        ("arrival", 2),
        ("departure", 2),
        ("arrival", 3),
        ("departure", 3),
    ]


def test_a_gps_jump_is_ignored():
    # 7 km in 30 s, and back.
    fixes = [(0, 0), (60, 0.4), (90, 8), (120, 0.7), (180, 1)]
    assert _run(_stops(range(9)), fixes) == [
        ("departure", 0, 0, 60, False),
        ("arrival", 1, 180, 180, False),
    ]


@pytest.mark.parametrize("known", range(1, 6))
def test_nothing_is_dated_after_it_became_known(known):
    fixes = [(t, t / 170) for t in range(0, 1000, 20 * known)]
    events = _run(_stops(range(6)), fixes)
    assert events
    assert all(time <= known_at for _, _, time, known_at, _ in events)
