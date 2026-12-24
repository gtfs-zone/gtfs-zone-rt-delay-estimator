from gtfs_zone_rt_delay_estimator.segments import (
    Dwell,
    History,
    Recent,
    SegmentRun,
    StopEvent,
)
from tests.feed_day import MIDNIGHT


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
