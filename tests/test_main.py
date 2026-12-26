import asyncio
import json

import pytest

from gtfs_zone_rt_delay_estimator import config
from gtfs_zone_rt_delay_estimator.engine import FIX_WINDOW, RUN_IDLE
from gtfs_zone_rt_delay_estimator.main import (
    SOURCE,
    Estimator,
    TrackerInfo,
    sweep,
)
from gtfs_zone_rt_delay_estimator.predictors.gps import Gps, GpsParams
from gtfs_zone_rt_delay_estimator.replay import replay
from gtfs_zone_rt_delay_estimator.variants import Variant, params_hash
from tests.feed_day import ROUTE_CURVES, curve_for, feed_day
from tests.test_trip_math import THREE_STOPS, _epoch

TRACKER = TrackerInfo(
    feed_name="columbia-county",
    nickname="bus-1",
    gtfs_static_feed_id=7,
    timezone="America/New_York",
)
STOPS = [
    {**s, "trip_id": "T1", "stop_lat": 45.0 + 0.1 * i, "stop_lon": -73.0}
    for i, s in enumerate(THREE_STOPS)
]


class FakeRedis:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def setex(self, key, _ttl, value):
        self.data[key] = value


def _record(**over):
    return {
        "tracker_id": "abc123",
        "trip_id": "T1",
        "lat": 45.15,
        "lon": -73.0,
        "timestamp": _epoch(2026, 7, 24, 8, 17),
        "start_date": "20260724",
        **over,
    }


def _estimator(predictors=None, tracker=TRACKER):
    calls = {"tracker": [], "stops": [], "route": []}

    def load_tracker(tracker_id):
        calls["tracker"].append(tracker_id)
        return tracker

    def load_stops(sfid, trip_id):
        calls["stops"].append((sfid, trip_id))
        return STOPS

    def load_route(sfid, trip_id):
        calls["route"].append((sfid, trip_id))
        return "R1"

    est = Estimator(
        predictors or config.load(None), load_tracker, load_stops, load_route
    )
    return est, calls


def _run(est, redis, record):
    asyncio.run(est.process_position(redis, record))


def test_writes_a_trip_update_with_method_and_hash():
    est, calls = _estimator()
    redis = FakeRedis()
    _run(est, redis, _record())
    ((key, raw),) = redis.data.items()
    assert key == "trip_update:abc123:T1:20260724"
    record = json.loads(raw)
    assert record["source"] == SOURCE
    assert record["method"] == "gps"
    assert record["params_hash"] == params_hash(GpsParams())
    assert record["stop_sequence"] == 3
    assert record["delay"] == 90
    assert [u["stop_sequence"] for u in record["stop_time_updates"]] == [3]
    assert calls["stops"] == [(7, "T1")]


def test_uses_the_feeds_configured_params(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text(
        "feeds:\n  columbia-county: {method: gps, params: {floor_early: false}}\n"
    )
    est, _ = _estimator(config.load(str(path)))
    redis = FakeRedis()
    _run(est, redis, _record(lat=45.05, timestamp=_epoch(2026, 7, 24, 8, 3)))
    record = json.loads(next(iter(redis.data.values())))
    assert record["params_hash"] == params_hash(GpsParams(floor_early=False))
    assert record["delay"] < 0
    assert {u["arrival_delay"] for u in record["stop_time_updates"]} == {
        record["delay"]
    }


def test_leaves_another_producers_record_alone():
    est, calls = _estimator()
    redis = FakeRedis()
    theirs = json.dumps({"source": "rt-pollers"})
    redis.data["trip_update:abc123:T1:20260724"] = theirs
    _run(est, redis, _record())
    assert redis.data["trip_update:abc123:T1:20260724"] == theirs
    assert calls["tracker"] == []


def test_unknown_tracker_writes_nothing():
    est, calls = _estimator(tracker=None)
    redis = FakeRedis()
    _run(est, redis, _record())
    _run(est, redis, _record(timestamp=_epoch(2026, 7, 24, 8, 18)))
    assert redis.data == {}
    # The miss is cached.
    assert calls["tracker"] == ["abc123"]


def test_feed_without_a_schedule_writes_nothing():
    est, calls = _estimator(
        tracker=TrackerInfo("x", "y", gtfs_static_feed_id=None, timezone=None)
    )
    redis = FakeRedis()
    _run(est, redis, _record())
    assert redis.data == {}
    assert calls["stops"] == []


def test_lookups_are_cached():
    est, calls = _estimator()
    redis = FakeRedis()
    for minute in (15, 16, 17):
        _run(est, redis, _record(timestamp=_epoch(2026, 7, 24, 8, minute)))
    assert calls["tracker"] == ["abc123"]
    assert calls["stops"] == [(7, "T1")]


def test_the_route_is_loaded_once_and_only_for_route_curves():
    feed_wide = Variant.build("gps", curve=curve_for("gps"))
    by_route = Variant.build("gps", curve=curve_for("gps", routes=ROUTE_CURVES))
    arrivals = []
    for variant, lookups in ((feed_wide, []), (by_route, [(7, "T1")])):
        est, calls = _estimator(config.Predictors(variant, feeds={}, trackers={}))
        redis = FakeRedis()
        for minute in (16, 17):
            _run(est, redis, _record(timestamp=_epoch(2026, 7, 24, 8, minute)))
        assert calls["route"] == lookups
        [record] = [json.loads(v) for v in redis.data.values()]
        assert record["params_hash"] == variant.params_hash
        [update] = record["stop_time_updates"]
        assert record["delay"] == update["arrival_delay"]
        arrivals.append(update["arrival_time"])
    assert arrivals[0] != arrivals[1]


def test_a_method_sees_earlier_fixes_inside_the_window():
    seen = []

    class Spy(Gps):
        def predict(self, ctx, _params):
            seen.append(ctx)

    est, _ = _estimator(
        config.Predictors(Variant("spy", Spy(), GpsParams()), feeds={}, trackers={})
    )
    redis = FakeRedis()
    t0 = _epoch(2026, 7, 24, 8, 0)
    for dt in (0, 60, FIX_WINDOW + 30):
        _run(est, redis, _record(timestamp=t0 + dt))
    assert [len(c.earlier) for c in seen] == [0, 1, 1]
    assert seen[2].earlier[0].timestamp == t0 + 60
    # Undeclared needs stay out, and so does the secret.
    assert seen[0].recent is None and seen[0].history is None
    assert "abc123" not in repr(seen)

    # Later by the fleet's own fixes, another trip is all that is left.
    later = t0 + 3 * RUN_IDLE
    _run(est, redis, _record(trip_id="T2", timestamp=later))
    est.prune(later)
    [fleet] = est._fleets.values()
    assert len(fleet._runs) == 1


@pytest.mark.parametrize(
    ("start_date", "days_late"),
    [("20260724", 0), ("20260723", 1), (None, 0), ("soon", 0), (20260724, 0)],
)
def test_the_records_start_date_is_the_service_day(start_date, days_late):
    est, _ = _estimator()
    redis = FakeRedis()
    _run(est, redis, _record(start_date=start_date))
    [update] = [json.loads(v) for v in redis.data.values()]
    assert update["delay"] // 86400 == days_late


def test_a_tracker_with_a_fast_clock_does_not_erase_the_others():
    est, _ = _estimator()
    redis = FakeRedis()
    now = _epoch(2026, 7, 24, 8, 17)
    _run(est, redis, _record(timestamp=now))
    _run(est, redis, _record(tracker_id="fast", timestamp=now + 90 * 86400))
    est.prune(now)
    [fleet] = est._fleets.values()
    assert len(fleet._runs) == 2


class ScanRedis(FakeRedis):
    async def scan_iter(self, _pattern):
        for key in [k for k in self.data if k.startswith("vehicle:")]:
            yield key


@pytest.mark.parametrize(
    "raw",
    [
        "{oops",
        "[1, 2]",
        "7",
        "null",
        "{}",
        json.dumps(_record(timestamp="soon")),
        json.dumps(_record(timestamp=float("inf"))),
        json.dumps(_record(timestamp=None)),
        json.dumps(_record(lat="north")),
        json.dumps(_record(lat=None)),
    ],
)
def test_a_bad_position_does_not_stop_the_sweep(raw):
    est, _ = _estimator()
    redis = ScanRedis()
    redis.data["vehicle:bad"] = raw
    redis.data["vehicle:good"] = json.dumps(_record())
    asyncio.run(sweep(est, redis, {}))
    assert [k for k in redis.data if k.startswith("trip_update:")] == [
        "trip_update:abc123:T1:20260724"
    ]


def test_live_predictions_equal_the_replay():
    """The same fixes, through the worker one record at a time."""
    day = feed_day()
    curved = Variant.build("gps", curve=curve_for("gps", routes=ROUTE_CURVES))
    for variant in (Variant.build("gps"), Variant.build("last-stop"), curved):
        [replayed] = replay(day, [variant])
        latest = {}
        for i in range(len(replayed)):
            key = (replayed.trip[i], replayed.stop[i])
            latest.setdefault(key, []).append(
                (replayed.timestamp[i], replayed.arrival[i], replayed.departure[i])
            )

        stops = {t.trip_id: t.stops for t in day.trips}
        routes = {t.trip_id: t.route_id for t in day.trips}
        est = Estimator(
            config.Predictors(variant, feeds={}, trackers={}),
            lambda _: TrackerInfo("f", "n", 7, "UTC"),
            lambda _, trip_id, stops=stops: stops[trip_id],
            lambda _, trip_id, routes=routes: routes[trip_id],
        )
        compared = 0
        for r in day.fixes:
            redis = FakeRedis()
            trip = day.trips[r.trip]
            fix = r.fix
            _run(
                est,
                redis,
                {
                    "tracker_id": day.vehicles[r.vehicle],
                    "trip_id": trip.trip_id,
                    "lat": fix.lat,
                    "lon": fix.lon,
                    "timestamp": fix.timestamp,
                    "bearing": fix.bearing,
                    "speed": fix.speed,
                },
            )
            for raw in redis.data.values():
                for u in json.loads(raw)["stop_time_updates"]:
                    rows = latest[r.trip, u["stop_sequence"] - 1]
                    now = [row for row in rows if row[0] <= fix.timestamp][-1]
                    assert now[1:] == (u["arrival_time"], u["departure_time"])
                    compared += 1
        assert compared > 100
