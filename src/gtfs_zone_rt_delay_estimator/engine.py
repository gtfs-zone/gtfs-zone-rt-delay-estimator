"""Turns fixes into method inputs. The live worker and the replay both run on it.

Nothing here touches the database, Redis or a file, and time only moves with the
fixes, so the same fixes give the same predictions in both.
"""

from collections import deque
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, field
from datetime import date, tzinfo

from gtfs_zone_rt_delay_estimator.curve import apply_curve
from gtfs_zone_rt_delay_estimator.predictors.base import (
    Context,
    Fix,
    Need,
    Prediction,
)
from gtfs_zone_rt_delay_estimator.segments import History, Recent
from gtfs_zone_rt_delay_estimator.stop_events import StopEventDetector
from gtfs_zone_rt_delay_estimator.trip_math import (
    scheduled_span,
    service_day_base,
    service_day_start,
)
from gtfs_zone_rt_delay_estimator.variants import Variant

# Seconds a trip update stays valid without a new one. Matches rt-api's ingest
# TRIP_UPDATE_TTL so stale predictions expire together.
TRIP_UPDATE_TTL = 300
# Seconds of a trip's own fixes that a method sees.
FIX_WINDOW = 600
# Seconds before its first scheduled time that a trip gets the predictions of
# methods that need no fix. The longest horizon rt-accuracy scores.
SCHEDULE_LEAD = 3 * 3600
# Seconds without a fix after which a live trip run is forgotten.
RUN_IDLE = 6 * 3600
# Seconds after its start that a service day's events are kept.
DAY_KEPT = 48 * 3600


@dataclass
class _Run:
    id: int
    stops: list[dict]
    span: tuple[int, int] | None
    detector: StopEventDetector | None
    fixes: deque[Fix] = field(default_factory=deque)
    latest: int = 0
    base: int = 0


@dataclass(frozen=True, slots=True)
class Observation:
    """One fix in place, ready for any number of variants to predict from."""

    _context: Context
    _route_id: str | None = None

    def predict(self, variant: Variant) -> Prediction | None:
        return _predict(variant, self._context, self._route_id)


def _predict(
    variant: Variant, full: Context, route_id: str | None
) -> Prediction | None:
    """Call the method with only what it declares, then apply the variant's curve."""
    needs = variant.meta.needs
    fixes = Need.FIXES in needs
    ctx = Context(
        now=full.now,
        run=full.run,
        trip_id=full.trip_id,
        base_epoch=full.base_epoch,
        stops=full.stops,
        fix=full.fix if fixes else None,
        earlier=full.earlier if fixes else (),
        recent=full.recent if Need.RECENT in needs else None,
        history=full.history if Need.HISTORY in needs else None,
    )
    prediction = variant.method.predict(ctx, variant.params)
    if prediction is None or variant.curve is None:
        return prediction
    return apply_curve(variant.curve, prediction, full.now, route_id)


def runs_on_fixes(variant: Variant) -> bool:
    """Whether a variant runs on every fix, or once before each trip."""
    return Need.FIXES in variant.meta.needs


class Fleet:
    """The vehicles of one feed, on one version of its schedule."""

    def __init__(
        self,
        tz: tzinfo,
        needs: Iterable[Need],
        history: History | Callable[[int], History] | None = None,
    ) -> None:
        """needs: the union over the variants that will run.

        history: earlier service days only, which the caller answers for. For a
        fleet that runs for days, a function from a service day's start to what
        was known on that day.
        """
        self._tz = tz
        self._detect = Need.RECENT in set(needs)
        fixed = History() if history is None else history
        self._history = fixed if callable(fixed) else lambda _: fixed
        self._runs: dict[Hashable, _Run] = {}
        self._recent: dict[int, Recent] = {}
        self._run_ids = 0
        self._newest = 0

    def _new_run(self, stops: list[dict]) -> _Run:
        self._run_ids += 1
        detector = None
        located = all(
            s["stop_lat"] is not None and s["stop_lon"] is not None for s in stops
        )
        if self._detect and len(stops) > 1 and located:
            detector = StopEventDetector(self._run_ids, stops)
        return _Run(self._run_ids, stops, scheduled_span(stops), detector)

    def observe(
        self,
        key: Hashable,
        trip_id: str,
        stops: list[dict],
        fix: Fix,
        service_date: date | None = None,
        route_id: str | None = None,
    ) -> Observation:
        """Take in a fix. Feed it the whole feed's fixes in time order.

        key: tells trip runs apart. It is never shown to a method, so it may
        hold a secret.
        stops: as in `Context.stops`. A changed list starts the run over.
        service_date: the trip's own, when known. Worked out from the fix if not.
        route_id: the trip's, which only a curve looks at.
        """
        run = self._runs.get(key)
        if run is None or (run.stops is not stops and run.stops != stops):
            run = self._runs[key] = self._new_run(stops)
        self._newest = max(self._newest, fix.timestamp)
        while run.fixes and run.fixes[0].timestamp < fix.timestamp - FIX_WINDOW:
            run.fixes.popleft()
        earlier = tuple(f for f in run.fixes if f.timestamp < fix.timestamp)
        if fix.timestamp > run.latest:
            run.fixes.append(fix)
            run.latest = fix.timestamp

        if service_date is None:
            base = service_day_base(fix.timestamp, self._tz, run.span)
        else:
            base = service_day_start(service_date, self._tz)
        run.base = base
        recent = None
        if self._detect:
            recent = self._recent.get(base)
            if recent is None:
                recent = self._recent[base] = Recent()
            if run.detector is not None:
                for event in run.detector.observe(
                    fix.timestamp, fix.lat, fix.lon, base
                ):
                    recent.add(event)
        return Observation(
            Context(
                now=fix.timestamp,
                run=run.id,
                trip_id=trip_id,
                base_epoch=base,
                stops=run.stops,
                fix=fix,
                earlier=earlier,
                recent=recent,
                history=self._history(base),
            ),
            route_id,
        )

    def before_start(
        self,
        variant: Variant,
        trip_id: str,
        stops: list[dict],
        base_epoch: int,
        route_id: str | None = None,
    ) -> tuple[int, Prediction | None] | None:
        """Run a variant that needs no fix, for a trip that has not started.

        Returns when that is and what it predicts, or None for an untimed trip.
        """
        span = scheduled_span(stops)
        if span is None:
            return None
        self._run_ids += 1
        now = base_epoch + span[0] - SCHEDULE_LEAD
        ctx = Context(
            now=now,
            run=self._run_ids,
            trip_id=trip_id,
            base_epoch=base_epoch,
            stops=stops,
            history=self._history(base_epoch),
        )
        return now, _predict(variant, ctx, route_id)

    def prune(self, now: int) -> None:
        """Forget trip runs and service days that are over.

        now: the wall clock. Age is measured from this fleet's newest fix, or from
        `now` if a tracker with a wrong clock is ahead of it.
        """
        now = min(now, self._newest)
        self._runs = {k: r for k, r in self._runs.items() if r.latest >= now - RUN_IDLE}
        # A trip can take longer than a day's events are kept.
        running = {r.base for r in self._runs.values()}
        self._recent = {
            b: r for b, r in self._recent.items() if b >= now - DAY_KEPT or b in running
        }
