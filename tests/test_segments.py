from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from gtfs_zone_rt_delay_estimator.history import load_history, newest_history_date
from gtfs_zone_rt_delay_estimator.replay import replay
from gtfs_zone_rt_delay_estimator.segments import (
    Dwell,
    History,
    Recent,
    SegmentRun,
    StopEvent,
)
from gtfs_zone_rt_delay_estimator.variants import Variant
from tests.feed_day import MIDNIGHT, feed_day, tables

UTC = ZoneInfo("UTC")


def _event(run, index, kind, time, delay=0):
    return StopEvent(
        run, index, f"S{index}", kind, time, time + 30, MIDNIGHT, delay, False
    )


def test_recent_pairs_events_into_runs_and_dwells():
    recent = Recent()
    recent.add(_event(1, 0, "departure", 100, delay=10))
    recent.add(_event(2, 0, "departure", 150))
    recent.add(_event(1, 1, "arrival", 200, delay=30))
    recent.add(_event(1, 1, "departure", 220, delay=30))
    [run] = recent.runs(("S0", "S1"))
    assert run == SegmentRun(100, 200, 80, MIDNIGHT)
    assert run.seconds == 100
    assert recent.dwells("S1") == [Dwell(200, 220, MIDNIGHT)]
    assert [e.time for e in recent.events(1)] == [100, 200, 220]
    assert recent.events(9) == () and recent.runs(("S1", "S0")) == ()


def test_recent_has_no_run_across_an_unseen_stop():
    recent = Recent()
    recent.add(_event(1, 0, "departure", 100))
    recent.add(_event(1, 2, "arrival", 300))
    assert recent.runs(("S0", "S2")) == ()


def test_recent_memo_lasts_until_the_next_run():
    recent = Recent()
    segment = ("S0", "S1")
    calls = []

    def count(runs):
        calls.append(len(runs))
        return len(runs)

    for run in (1, 2):
        recent.add(_event(run, 0, "departure", 100 * run))
        recent.add(_event(run, 1, "arrival", 100 * run + 50))
        assert recent.memo(segment, "n", count) == run
        assert recent.memo(segment, "n", count) == run
    assert calls == [1, 2]


def test_history_gives_back_what_went_in():
    segment = ("A", "B")
    runs = [SegmentRun(10, 70, 55, 0), SegmentRun(100, 170, None, 86400)]
    history = History([*((segment, r) for r in runs), ("B", Dwell(70, 90, 0))])
    assert history.runs(segment) == runs
    assert history.dwells("B") == [Dwell(70, 90, 0)]
    assert history.runs(("B", "A")) == [] and history.dwells("A") == []
    assert history.latest_base == 86400
    assert history.memo(segment, "n", len) == 2
    assert history.memo(segment, "n", lambda _: "recomputed") == 2


def test_history_from_stop_visits():
    _, visits, _ = tables()
    day = date(2026, 7, 26)
    history = load_history([(date(2026, 7, 24), visits)], day, UTC)
    runs = history.runs(("S1", "S2"))
    assert [r.seconds for r in runs] == [180, 234, 144, 198]
    assert {r.scheduled for r in runs} == {180}
    assert {r.base_epoch for r in runs} == {MIDNIGHT}
    assert len(history.dwells("S1")) == 4 and history.dwells("S0") == []


def test_history_skips_unseen_stops():
    _, visits, _ = tables()
    visits[2].update(actual_arrival_time="", actual_departure_time="")
    history = load_history([(date(2026, 7, 24), visits)], date(2026, 7, 26), UTC)
    assert len(history.runs(("S1", "S2"))) == 3
    assert history.runs(("S1", "S3")) == []


def test_history_ends_before_the_build_lag():
    day = date(2026, 7, 26)
    assert newest_history_date(day) == date(2026, 7, 24)
    assert newest_history_date(day, build_lag_days=3) == date(2026, 7, 22)
    with pytest.raises(ValueError, match="2026-07-25"):
        load_history([(date(2026, 7, 25), [])], day, UTC)


def test_replay_refuses_history_of_its_own_day(monkeypatch):
    variant = Variant.build("schedule")
    needs = frozenset({"schedule", "history"})
    monkeypatch.setattr(type(variant.method), "meta", _with(variant.meta, needs))
    today = History([("S1", Dwell(MIDNIGHT, MIDNIGHT + 5, MIDNIGHT))])
    with pytest.raises(ValueError, match="history"):
        replay(feed_day(), [variant], today)


def _with(meta, needs):
    return type(meta)(
        meta.id, meta.version, meta.name, meta.summary, needs, meta.credits
    )


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
def test_history_counts_from_noon_on_a_day_the_clocks_change(day):
    tz = ZoneInfo("America/New_York")
    eight = datetime(day.year, day.month, day.day, 8, tzinfo=tz)
    row = {
        "trip_id_performed": "T",
        "trip_stop_sequence": "1",
        "stop_id": "S1",
        "actual_arrival_time": eight.isoformat(),
        "actual_departure_time": eight.isoformat(),
    }
    history = load_history([(day, [row])], day + timedelta(days=2), tz)
    [dwell] = history.dwells("S1")
    assert dwell.arrived - dwell.base_epoch == 8 * 3600
