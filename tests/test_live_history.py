import asyncio
import csv
import io
import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from gtfs_zone_rt_delay_estimator.config import HistorySource
from gtfs_zone_rt_delay_estimator.history import load_history
from gtfs_zone_rt_delay_estimator.live_history import FeedHistory, LiveHistory
from gtfs_zone_rt_delay_estimator.trip_math import service_day_start
from tests.feed_day import tables

TZ = ZoneInfo("America/New_York")
DAY = date(2026, 7, 24)
SEGMENT = ("S1", "S2")


def _csv(shift=0):
    """A day's stop_visits; `shift` s are added to the second stop's times."""
    _, visits, _ = tables()
    for v in visits:
        if v["trip_stop_sequence"] == "3":
            for column in ("actual_arrival_time", "actual_departure_time"):
                at = datetime.fromisoformat(v[column]) + timedelta(seconds=shift)
                v[column] = at.isoformat()
    out = io.StringIO()
    w = csv.DictWriter(out, list(visits[0]))
    w.writeheader()
    w.writerows(visits)
    return out.getvalue().encode()


class Archive:
    """Serves the days it holds, and fails for as long as it is `down`."""

    def __init__(self, *days_ago):
        self.days = {}
        self.asked = []
        self.down = False
        for n in days_ago:
            self.publish(n)

    def publish(self, days_ago, data=None):
        d = DAY - timedelta(days=days_ago)
        self.days[f"http://a/tides/f/{d}/stop_visits.csv"] = data or _csv(days_ago)

    def __call__(self, url):
        self.asked.append(url)
        if self.down:
            raise TimeoutError("archive is down")
        return self.days.get(url)


def _feed(archive, days=5):
    return FeedHistory(
        HistorySource(archive_feed="f", days=days), TZ, "http://a", archive
    )


def _days_ago(feed, day=DAY):
    return [(day - d).days for d in feed.dates_for(day)]


def test_uses_the_days_and_values_of_a_replay():
    archive = Archive(1, 2, 3, 4, 5, 6, 7, 8)
    feed = _feed(archive)
    assert feed.refresh(DAY)
    assert _days_ago(feed) == [6, 5, 4, 3, 2]

    def visits():
        for n in (6, 5, 4, 3, 2):
            yield DAY - timedelta(days=n), csv.DictReader(io.StringIO(_csv(n).decode()))

    replayed = load_history(visits(), DAY, TZ)
    live = feed.for_base(service_day_start(DAY, TZ))
    assert live.runs(SEGMENT) == replayed.runs(SEGMENT) != []
    assert live.dwells("S2") == replayed.dwells("S2") != []
    assert live.latest_base == replayed.latest_base


def test_a_trip_past_midnight_keeps_its_own_days():
    feed = _feed(Archive(1, 2, 3, 4, 5, 6, 7, 8))
    feed.refresh(DAY)
    before = DAY - timedelta(days=1)
    today = feed.for_base(service_day_start(DAY, TZ))
    yesterday = feed.for_base(service_day_start(before, TZ))
    assert _days_ago(feed, before) == [6, 5, 4, 3, 2]
    assert yesterday.latest_base < today.latest_base
    # Kept, so what methods worked out from them is too.
    assert feed.for_base(service_day_start(DAY, TZ)) is today
    assert feed.for_base(service_day_start(before, TZ)) is yesterday


def test_the_next_day_picks_up_the_new_build():
    archive = Archive(2, 3, 4, 5, 6)
    feed = _feed(archive)
    feed.refresh(DAY)
    tomorrow = DAY + timedelta(days=1)
    assert _days_ago(feed, tomorrow) == [6, 5, 4, 3]
    archive.publish(1)
    archive.asked.clear()
    feed.refresh(DAY)
    assert _days_ago(feed, tomorrow) == [6, 5, 4, 3, 2]
    assert _days_ago(feed) == [6, 5, 4, 3, 2]
    # Only what was missing is asked for again.
    assert all("07-23" in url or "07-17" in url for url in archive.asked)


def test_keeps_what_it_has_when_the_archive_is_down():
    archive = Archive(2, 3, 4, 5, 6, 7)
    feed = _feed(archive)
    assert feed.refresh(DAY)
    archive.down = True
    for later in (1, 3, 30):
        day = DAY + timedelta(days=later)
        archive.asked.clear()
        assert not feed.refresh(day)
        assert len(archive.asked) == 1
        assert feed.for_base(service_day_start(day, TZ)).runs(SEGMENT)
    assert len(feed.dates_for(DAY + timedelta(days=30))) == 5


def test_an_unreadable_day_does_not_hold_up_the_others():
    archive = Archive(2, 4)
    archive.publish(3, b"trip_id_performed,actual_arrival_time\nT,soon\n")
    feed = _feed(archive)
    assert not feed.refresh(DAY)
    assert _days_ago(feed) == [4, 2]


def test_no_history_is_an_empty_one():
    archive = Archive()
    archive.down = True
    feed = _feed(archive)
    assert not feed.refresh(DAY)
    assert feed.for_base(service_day_start(DAY, TZ)).runs(SEGMENT) == []


def _live(archive, **over):
    sources = {"live-name": HistorySource(archive_feed="f", days=5)}
    return LiveHistory(sources, "http://a", fetch=archive, **over)


def test_only_feeds_that_ask_are_loaded(caplog):
    caplog.set_level(logging.INFO)
    archive = Archive(2, 3, 4, 5, 6)
    live = _live(archive)
    now = datetime(2026, 7, 24, 12, tzinfo=UTC)
    changes = []

    def refresh():
        return asyncio.run(live.refresh(now, lambda: changes.append(1)))

    assert refresh() and archive.asked == [] and changes == []
    for_base = live.feed("live-name", "America/New_York")
    assert for_base(service_day_start(DAY, TZ)).runs(SEGMENT) == []
    assert refresh() and changes == [1]
    assert for_base(service_day_start(DAY, TZ)).runs(SEGMENT)
    assert "live-name on 2026-07-24 learns from 5 days, 2026-07-18 to" in caplog.text
    # Yesterday's build only matters tomorrow.
    archive.publish(1)
    assert refresh() and changes == [1]


def test_a_feed_without_a_source_gets_an_empty_history(caplog):
    archive = Archive(2)
    live = _live(archive)
    for_base = live.feed("elsewhere", "UTC")
    assert for_base(0).runs(SEGMENT) == []
    assert "elsewhere has no history source" in caplog.text


def test_run_loads_a_feed_once_it_is_added_and_goes_on_after_a_failure():
    archive = Archive()
    archive.down = True
    live = _live(archive, check_interval=0.02)

    async def scenario():
        task = asyncio.create_task(live.run(lambda: None))
        await asyncio.sleep(0.01)
        assert archive.asked == []
        live.feed("live-name", "UTC")
        async with asyncio.timeout(5):
            while len(archive.asked) < 3:
                await asyncio.sleep(0.01)
        assert not task.done()
        task.cancel()

    asyncio.run(scenario())
