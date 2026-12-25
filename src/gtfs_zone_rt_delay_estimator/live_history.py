"""Keeps the history of the live feeds up to date from rt-archive.

It reads the same `stop_visits` as a replay and picks the same days, so a live
prediction sees the history a replay of that service day would. All loading
happens in a worker thread. Until it is done, or when the archive cannot be
reached, predictions go on with whatever days there are.
"""

import asyncio
import csv
import io
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

from gtfs_zone_rt_delay_estimator.archive import ARCHIVE, get
from gtfs_zone_rt_delay_estimator.config import HistorySource
from gtfs_zone_rt_delay_estimator.history import (
    history_dates,
    load_day,
    service_day_of,
)
from gtfs_zone_rt_delay_estimator.segments import History

log = logging.getLogger(__name__)

# Seconds between looks for days that are missing, and after a failed download.
CHECK_INTERVAL = 3600
RETRY_INTERVAL = 300
VIEWS_KEPT = 6


class FeedHistory:
    """The days one feed learns from.

    `refresh` runs in one thread at a time while `for_base` is called from another:
    `_days` is only ever replaced as a whole.
    """

    def __init__(
        self,
        source: HistorySource,
        tz: tzinfo,
        archive: str = ARCHIVE,
        fetch: Callable[[str], bytes | None] = get,
    ) -> None:
        self.source = source
        self.tz = tz
        self._archive = archive
        self._fetch = fetch
        # Each published day by itself. An empty one was a day without visits.
        self._days: dict[date, History] = {}
        # Histories by the days they are made of, last used last.
        self._views: dict[tuple[date, ...], History] = {}

    def dates_for(self, day: date) -> tuple[date, ...]:
        """The loaded days a method may learn from on service day `day`."""
        return self._dates_for(day, self._days)

    def _dates_for(self, day: date, held: dict[date, History]) -> tuple[date, ...]:
        """Those a replay would use, of the ones there are. If the archive has been
        away for so long that none is left, the newest older ones.
        """
        window = history_dates(day, self.source.days, self.source.build_lag_days)
        found = tuple(d for d in window if d in held)
        if found:
            return found
        return tuple(sorted(d for d in held if d < window[-1])[-self.source.days :])

    def for_base(self, base_epoch: int) -> History:
        """What is known on the service day that starts at `base_epoch`."""
        held = self._days
        dates = self._dates_for(service_day_of(base_epoch, self.tz), held)
        view = self._views.pop(dates, None)
        if view is None:
            view = History.joined(held[d] for d in dates)
            # Trips of several service days run at once: past midnight, and for days
            # on long-distance trains.
            while len(self._views) >= VIEWS_KEPT:
                del self._views[next(iter(self._views))]
        self._views[dates] = view
        return view

    def refresh(self, today: date) -> bool:
        """Load the missing days. False if some could not be read."""
        nearby = [today + timedelta(days=i) for i in (-1, 0, 1)]
        days, lag = self.source.days, self.source.build_lag_days
        wanted = {d for near in nearby for d in history_dates(near, days, lag)}
        loaded: dict[date, History] = {}
        ok = True
        for d in sorted(wanted - self._days.keys(), reverse=True):
            url = f"{self._archive}/tides/{self.source.archive_feed}/{d}"
            try:
                data = self._fetch(f"{url}/stop_visits.csv")
            except Exception as e:
                # The rest would most likely fail too, each after a timeout.
                log.warning("History of %s: %s", self.source.archive_feed, e)
                ok = False
                break
            if data is None:
                continue
            try:
                rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
                loaded[d] = load_day(rows, d, self.tz)
            except Exception as e:
                log.warning("History of %s: %s: %r", self.source.archive_feed, d, e)
                ok = False
        if loaded:
            held = self._days | loaded
            # Two more than one day uses, for yesterday's and tomorrow's trips.
            self._days = {d: held[d] for d in sorted(held)[-days - 2 :]}
        return ok


class LiveHistory:
    """The history of every feed whose method learns from earlier days."""

    def __init__(
        self,
        sources: Mapping[str, HistorySource],
        archive: str = ARCHIVE,
        check_interval: float = CHECK_INTERVAL,
        fetch: Callable[[str], bytes | None] = get,
    ) -> None:
        self._sources = sources
        self._archive = archive
        self._check_interval = check_interval
        self._fetch = fetch
        self._feeds: dict[tuple[str, str], FeedHistory] = {}
        self._added = asyncio.Event()
        self._logged: dict[tuple[str, str], tuple[date, ...]] = {}

    def feed(self, name: str, timezone: str) -> Callable[[int], History]:
        """Start loading for a feed, and what its engine asks for each fix."""
        key = (name, timezone)
        if key not in self._feeds:
            source = self._sources.get(name)
            if source is None:
                log.warning("Feed %s has no history source; predicting without", name)
                empty = History()
                return lambda _: empty
            self._feeds[key] = FeedHistory(
                source, ZoneInfo(timezone), self._archive, self._fetch
            )
            self._added.set()
        return self._feeds[key].for_base

    async def refresh(self, now: datetime, on_change: Callable[[], None]) -> bool:
        """Load what is missing. False if some could not be read."""
        all_ok = True
        for key, feed in list(self._feeds.items()):
            today = now.astimezone(feed.tz).date()
            running = (today - timedelta(days=1), today)
            before = [feed.dates_for(d) for d in running]
            all_ok &= await asyncio.to_thread(feed.refresh, today)
            after = [feed.dates_for(d) for d in running]
            if after != before:
                on_change()
            self._log_days(key, today, after[-1])
        return all_ok

    def _log_days(
        self, key: tuple[str, str], today: date, dates: tuple[date, ...]
    ) -> None:
        if self._logged.get(key) == dates:
            return
        self._logged[key] = dates
        if dates:
            span = f"{len(dates)} days, {dates[0]} to {dates[-1]}"
            log.info("Feed %s on %s learns from %s", key[0], today, span)
        else:
            log.warning("Feed %s on %s has no history yet", key[0], today)

    async def run(self, on_change: Callable[[], None]) -> None:
        """Refresh for ever. on_change: running trips should be predicted again."""
        while True:
            self._added.clear()
            ok = False
            try:
                ok = await self.refresh(datetime.now(UTC), on_change)
            except Exception:
                log.exception("Failed to refresh the history")
            wait = self._check_interval
            if not ok:
                wait = min(wait, RETRY_INTERVAL)
            try:
                await asyncio.wait_for(self._added.wait(), wait)
            except TimeoutError:
                continue
