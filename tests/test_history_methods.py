"""segment-history, last-vehicle and blend on one trip of four stops."""

import pytest

from gtfs_zone_rt_delay_estimator.predictors.base import Context, Fix
from gtfs_zone_rt_delay_estimator.predictors.blend import gain
from gtfs_zone_rt_delay_estimator.predictors.segment_history import (
    is_weekend,
    without_outliers,
)
from gtfs_zone_rt_delay_estimator.segments import (
    Dwell,
    History,
    Recent,
    SegmentRun,
    StopEvent,
)
from gtfs_zone_rt_delay_estimator.variants import Variant
from tests.test_delay_methods import EIGHT, _stops

DAY = 86400
BASE = 10 * DAY
NOW = BASE + EIGHT + 300
S1_S2, S2_S3 = ("S1", "S2"), ("S2", "S3")


def _earlier(segment, seconds, hour=8, days_ago=7):
    base = BASE - days_ago * DAY
    left = base + hour * 3600
    return [(segment, SegmentRun(left, left + s, 600, base)) for s in seconds]


def _drove(recent, run, left, seconds, start=1):
    """A vehicle over one segment, its arrival known 30 s later."""
    for index, kind, at in [
        (start, "departure", left),
        (start + 1, "arrival", left + seconds),
    ]:
        recent.add(
            StopEvent(run, index, f"S{index}", kind, at, at + 30, BASE, 0, False)
        )


def _seconds(method, history=(), recent=None, **params):
    """Predicted seconds for S1-S2 and S2-S3, for a vehicle halfway to S1."""
    variant = Variant.build(method, {"floor_early": False, **params})
    ctx = Context(
        NOW,
        99,
        "T",
        BASE,
        _stops(0),
        Fix(NOW, 45.05, -73.0),
        recent=recent or Recent(),
        history=History(history),
    )
    s1, s2, s3 = variant.method.predict(ctx, variant.params).stop_time_updates
    assert s1["arrival_time"] == NOW + 300
    return (
        s2["arrival_time"] - s1["departure_time"],
        s3["arrival_time"] - s2["departure_time"],
    )


def test_without_outliers_drops_the_furthest_first():
    assert without_outliers([100, 100, 110, 400], 0.7) == [100, 100, 110]
    # The mean is 87.5, then 103: 40 goes, and 130 is inside 103 / 0.7.
    assert without_outliers([80, 100, 130, 40], 0.7) == [80, 100, 130]
    assert without_outliers([0, 0], 0.7) == [0, 0]
    assert without_outliers([5], 0.7) == [5]


def _arrivals(now, lat, **params):
    history = History(
        [
            *_earlier(("S0", "S1"), [600] * 4),
            *_earlier(S1_S2, [400] * 4),
            *_earlier(S2_S3, [500] * 4),
        ]
    )
    variant = Variant.build("segment-history", {"floor_early": False, **params})
    ctx = Context(now, 99, "T", BASE, _stops(0), Fix(now, lat, -73.0), history=history)
    updates = variant.method.predict(ctx, variant.params).stop_time_updates
    return [u["arrival_time"] for u in updates]


def test_early_share_shortens_the_time_ahead():
    usual = _arrivals(NOW, 45.05)
    assert _arrivals(NOW, 45.05, early_share=0) == usual
    early = _arrivals(NOW, 45.05, early_share=0.25)
    assert [t - NOW for t in early] == pytest.approx(
        [0.75 * (t - NOW) for t in usual], abs=1
    )


def test_early_share_unset_keeps_the_published_hash():
    # Archived replays carry this one; the app marks days with another as older.
    limits = {"max_early": 600, "max_late": 3600}
    assert Variant.build("segment-history", limits).params_hash == "fc086c61"


def test_early_share_leaves_the_departure_from_the_origin():
    now = BASE + EIGHT - 600
    usual, early = (_arrivals(now, 45.0, early_share=s) for s in (0, 0.25))
    assert usual[0] == early[0] == BASE + EIGHT
    assert BASE + EIGHT < early[1] < usual[1]


def test_segment_history_prefers_the_time_of_day():
    history = [
        *_earlier(S1_S2, [400, 410, 420, 2000]),
        *_earlier(S1_S2, [500] * 8, hour=17),
        *_earlier(S2_S3, [500, 520], hour=17),
    ]
    assert _seconds("segment-history", history) == (410, 510)


def test_segment_history_falls_back_to_the_day_then_the_timetable():
    history = _earlier(S1_S2, [400, 420]) + _earlier(S1_S2, [440, 460], hour=17)
    assert _seconds("segment-history", history) == (430, 600)
    assert _seconds("segment-history", history, min_runs=2) == (410, 600)


def test_segment_history_keeps_weekends_apart():
    # The trip runs on Sunday 1970-01-11, five days after a Tuesday.
    assert is_weekend(BASE) and is_weekend(BASE + 4 * 3600)
    assert not is_weekend(BASE - 5 * DAY) and not is_weekend(BASE + DAY)
    history = [
        *_earlier(S1_S2, [400] * 3, days_ago=7),
        *_earlier(S1_S2, [500] * 3, days_ago=5),
        *_earlier(S2_S3, [450] * 3, days_ago=5),
    ]
    assert _seconds("segment-history", history) == (400, 450)
    assert _seconds("segment-history", history, split_weekend=False) == (450, 450)


def test_segment_history_counts_the_time_at_stops():
    history = [("S1", Dwell(0, d, 0)) for d in (0, 40, 1000)]
    variant = Variant.build("segment-history", {"max_dwell": 80})
    ctx = Context(
        NOW, 1, "T", BASE, _stops(0), Fix(NOW, 45.05, -73.0), history=History(history)
    )
    first = variant.method.predict(ctx, variant.params).stop_time_updates[0]
    assert first["departure_time"] - first["arrival_time"] == 40


def test_last_vehicle_takes_the_latest_complete_run():
    recent = Recent()
    _drove(recent, 1, NOW - 3000, 700)
    _drove(recent, 2, NOW - 2000, 800)
    # The one in front is still on its way to S2.
    recent.add(StopEvent(3, 1, "S1", "departure", NOW - 100, NOW - 70, BASE, 0, False))
    assert _seconds("last-vehicle", recent=recent, max_age=3600) == (800, 600)
    assert _seconds("last-vehicle", recent=recent, max_age=1200) == (800, 600)
    assert _seconds("last-vehicle", recent=recent, max_age=1199) == (600, 600)


def test_gain_settles_and_survives_no_variance():
    error = 0
    gains = []
    for _ in range(8):
        gains.append(gain(error, 50))
        error = gains[-1] * 50
    assert gains[0] == 0.5
    assert gains[-1] == pytest.approx(0.618, abs=1e-3)
    assert gain(0, 0) == 0.5
    assert gain(9, 0) == 1


def test_blend_weighs_history_against_the_vehicle_in_front():
    history = _earlier(S1_S2, [380, 400, 420])
    recent = Recent()
    _drove(recent, 1, NOW - 1000, 600)
    assert _seconds("blend", history, recent) == (500, 600)
    assert _seconds("blend", history, recent, history_weight=0.6) == (480, 600)
    _drove(recent, 2, NOW - 900, 600)
    # One vehicle earlier: e = 0.5 V, so g = 1.5 / 2.5.
    assert _seconds("blend", history, recent) == (480, 600)


def test_blend_uses_the_one_side_it_has():
    recent = Recent()
    _drove(recent, 1, NOW - 1000, 700)
    assert _seconds("blend", _earlier(S2_S3, [500]), recent) == (700, 500)
