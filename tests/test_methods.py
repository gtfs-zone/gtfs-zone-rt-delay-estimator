"""What every registered method must do. A new method is covered by existing."""

import importlib
from pathlib import Path

import pytest

from gtfs_zone_rt_delay_estimator import predictors
from gtfs_zone_rt_delay_estimator.engine import SCHEDULE_LEAD
from gtfs_zone_rt_delay_estimator.manifest import build_manifest, dump_manifest
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import (
    LANGUAGES,
    Context,
    MethodMeta,
    Need,
    Prediction,
    PredictorParams,
    own_credit,
)
from gtfs_zone_rt_delay_estimator.replay import replay
from gtfs_zone_rt_delay_estimator.variants import Variant
from tests.feed_day import MIDNIGHT, TRIPS, feed_day, history

ROOT = Path(__file__).parent.parent
START = MIDNIGHT + 8 * 3600
CUTS = [START - 100, START + 333, START + 1000, START + 1800, START + 2400]

every_method = pytest.mark.parametrize("method_id", sorted(METHODS))


def _module(method_id):
    name = method_id.replace("-", "_")
    return importlib.import_module(f"{predictors.__name__}.{name}")


def _rows(day, variant, withdrawals=False):
    """(trip, stop, timestamp, arrival, departure) of a replay with history."""
    variant.method.day = day  # Only the clairvoyant below looks at it.
    [p] = replay(day, [variant], history())
    rows = zip(p.trip, p.stop, p.timestamp, p.arrival, p.departure, strict=True)
    names = [t.trip_id_performed for t in day.trips]
    return [(names[t], *rest) for t, *rest in rows if withdrawals or any(rest[2:])]


def _changed_by_the_future(variant):
    """Predictions made before a cut that differ once later input is gone."""
    full = _rows(feed_day(), variant)
    changed = []
    for cut in CUTS:
        before = {r for r in full if r[2] < cut}
        # Without the actual times either: they are worked out after the day.
        known = {r for r in _rows(feed_day(until=cut), variant) if r[2] < cut}
        changed += before ^ known
    return changed


def test_every_module_is_a_registered_method():
    files = {p.stem for p in Path(predictors.__file__).parent.glob("*.py")}
    modules = files - {"__init__", "base"}
    assert {m.replace("-", "_") for m in METHODS} == modules


@every_method
def test_no_look_ahead(method_id):
    assert _changed_by_the_future(Variant.build(method_id)) == []


def test_the_look_ahead_test_catches_a_method_that_looks_ahead():
    class Clairvoyant:
        meta = MethodMeta(
            id="clairvoyant",
            version=1,
            name=dict.fromkeys(LANGUAGES, "x"),
            summary=dict.fromkeys(LANGUAGES, "x"),
            needs=frozenset({Need.FIXES}),
            credits=(own_credit("x"),),
        )
        Params = PredictorParams

        def predict(self, ctx, params):
            stop = ctx.stops[-1]["stop_sequence"]
            newest = max(r.fix.timestamp for r in self.day.fixes)
            return Prediction(
                [{"stop_sequence": stop, "arrival_time": newest}], 0, stop
            )

    variant = Variant("clairvoyant", Clairvoyant(), PredictorParams())
    assert _changed_by_the_future(variant)


@every_method
def test_predicts_something(method_id):
    assert _rows(feed_day(), Variant.build(method_id))


@every_method
def test_output_does_not_depend_on_what_else_runs(method_id):
    day = feed_day()
    variants = [Variant.build(m) for m in sorted(METHODS)]
    together = replay(day, variants, history())
    [alone] = replay(day, [Variant.build(method_id)], history())
    [same] = [p for p in together if p.variant.id == method_id]
    for column in ("trip", "stop", "timestamp", "arrival", "departure", "vehicle"):
        assert getattr(alone, column) == getattr(same, column)


@every_method
def test_a_method_without_fixes_runs_once_before_each_trip(method_id):
    variant = Variant.build(method_id)
    if Need.FIXES in variant.meta.needs:
        pytest.skip("runs on fixes")
    at = {(r[0], r[2]) for r in _rows(feed_day(), variant, withdrawals=True)}
    expected = {(t, MIDNIGHT + v[0] - SCHEDULE_LEAD) for t, v in TRIPS.items()}
    assert at == expected


@every_method
def test_survives_a_trip_without_times_or_stops(method_id):
    variant = Variant.build(method_id)
    untimed = [
        {
            "trip_id": "T",
            "stop_id": f"S{i}",
            "stop_sequence": i,
            "arrival_time": None,
            "departure_time": None,
            "stop_lat": 45.0 + i,
            "stop_lon": -73.0,
        }
        for i in range(3)
    ]
    for stops in ([], untimed[:1], untimed):
        [day_trip, *_] = feed_day().fixes
        ctx = Context(START, 1, "T", MIDNIGHT, stops, fix=day_trip.fix)
        variant.method.predict(ctx, variant.params)


@every_method
def test_credits(method_id):
    doc = _module(method_id).__doc__
    credits_md = (ROOT / "CREDITS.md").read_text(encoding="utf-8")
    assert METHODS[method_id].meta.credits
    for credit in METHODS[method_id].meta.credits:
        assert credit.project in doc
        for text in (credit.project, credit.authors, credit.license, credit.url):
            assert text.strip()
            assert text in credits_md
        assert credit.url.startswith("https://")
        assert credit.idea in credits_md


@every_method
def test_manifest_entry(method_id):
    variant = Variant.build(method_id)
    manifest = build_manifest([variant])
    assert dump_manifest(manifest)
    entry = manifest.methods[method_id]
    params = METHODS[method_id].Params
    assert [p.name for p in entry.params] == list(params.model_fields)
    assert {p.name: p.default for p in entry.params} == manifest.variants[0].params
    assert set(entry.needs) == METHODS[method_id].meta.needs
