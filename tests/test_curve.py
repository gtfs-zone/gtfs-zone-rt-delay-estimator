import copy
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from gtfs_zone_rt_delay_estimator.curve import Curve, apply_curve, shift_time
from gtfs_zone_rt_delay_estimator.engine import Fleet
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import Need, Prediction
from gtfs_zone_rt_delay_estimator.replay import replay
from gtfs_zone_rt_delay_estimator.variants import Variant
from tests.feed_day import (
    POINTS,
    ROUTE_CURVES,
    curve_document,
    curve_for,
    feed_day,
    history,
)

NOW = 1000
VECTORS = {
    990: 990,
    1000: 1000,
    1005: 1000,
    1030: 1020,
    1060: 1050,
    1180: 1135,
    1300: 1220,
    1600: 1490,
    1900: 1760,
    2350: 2340,
    2800: 2920,
    4600: 4720,
}


@pytest.mark.parametrize(("t", "moved"), VECTORS.items())
def test_vectors(t, moved):
    assert shift_time(curve_for("gps").points, t, NOW) == moved


def test_halves_go_up():
    points = curve_for("gps", points=[[0, 0], [2, -1], [4, -2], [6, -1]]).points
    assert [shift_time(points, t, 0) for t in range(8)] == [0, 1, 1, 2, 2, 4, 5, 6]


@pytest.mark.parametrize("points", [POINTS, [[0, 60]], [[500, -500], [501, -501]]])
def test_stops_stay_in_order(points):
    checked = curve_for("gps", points=points).points
    moved = [shift_time(checked, t, NOW) for t in range(900, 4000)]
    assert moved == sorted(moved)
    assert all(m >= NOW for m in moved[100:])


@pytest.mark.parametrize(
    "points",
    [
        [],
        [[i, 0] for i in range(65)],
        [[-1, 5]],
        [[60, 0], [60, 0]],
        [[60, 0], [30, 0]],
        [[60, -61]],
        [[0, 0], [100, 50], [120, 20]],
        [[0.5, 0]],
        [[0, "1"]],
        [[0, True]],
        [[0]],
        [[0, 0, 0]],
        None,
    ],
)
def test_bad_points_are_refused(points):
    with pytest.raises(ValidationError, match="points"):
        curve_for("gps", points=points)
    with pytest.raises(ValidationError, match="routes"):
        curve_for("gps", routes={"R1": {"points": points}})


@pytest.mark.parametrize(
    "over",
    [
        {"schema_version": 2},
        {"feed": ""},
        {"method_version": 0},
        {"method_version": "1"},
        {"params_hash": "xyz"},
        {"params_hash": 12345678},
        {"point": []},
        {"fitted": {"until": "2026-10-13"}},
        {"routes": {"R1": {"points": POINTS, "shape": 1}}},
    ],
)
def test_bad_documents_are_refused(over):
    with pytest.raises(ValidationError):
        curve_for("gps", **over)


@pytest.mark.parametrize("field", curve_document())
def test_every_field_that_matters_is_required(field):
    document = curve_document()
    del document[field]
    with pytest.raises(ValidationError, match=field):
        Curve.model_validate(document)


def test_the_documented_example_survives_a_round_trip():
    text = (Path(__file__).parent.parent / "docs" / "curve.md").read_text("utf-8")
    [example] = re.findall(r"```json\n(.*?)```", text, re.S)
    curve = Curve.model_validate_json(example)
    assert curve.model_dump(mode="json") == json.loads(example)


def test_times_and_delays_move_together_on_a_copy():
    updates = [
        {
            "stop_sequence": 1,
            "arrival_time": 1300,
            "arrival_delay": 100,
            "departure_time": 1600,
            "departure_delay": 0,
        },
        {"stop_sequence": 2, "arrival_time": 1900, "departure_time": None},
        {"stop_sequence": 3, "stop_id": "S3"},
    ]
    before = copy.deepcopy(updates)
    made = Prediction(updates, 100, 1)
    moved = apply_curve(curve_for("gps"), made, NOW)
    assert moved == Prediction(
        [
            {
                "stop_sequence": 1,
                "arrival_time": 1220,
                "arrival_delay": 20,
                "departure_time": 1490,
                "departure_delay": -110,
            },
            {"stop_sequence": 2, "arrival_time": 1760, "departure_time": None},
            {"stop_sequence": 3, "stop_id": "S3"},
        ],
        20,
        1,
    )
    assert updates == before and made.delay == 100


def test_nothing_to_move():
    empty = Prediction([], 5, 1)
    assert apply_curve(curve_for("gps"), empty, NOW) == empty
    untimed = Prediction([{"stop_sequence": 1}], 0, 1)
    assert apply_curve(curve_for("gps"), untimed, NOW) == untimed


def test_a_route_replaces_the_feeds_curve():
    curve = curve_for("gps", routes=ROUTE_CURVES)
    made = Prediction([{"stop_sequence": 1, "arrival_time": 1600}], 0, 1)

    def arrival(route_id):
        [update] = apply_curve(curve, made, NOW, route_id).stop_time_updates
        return update["arrival_time"]

    assert arrival("R1") == 1400
    assert arrival("R2") == arrival(None) == arrival("") == 1490


@pytest.mark.parametrize("method", METHODS)
def test_the_engine_applies_it_to_every_method(method):
    """On every fix, or before the start, and by the trip's route."""
    day = feed_day()
    curve = curve_for(method, routes=ROUTE_CURVES)
    plain, curved = Variant.build(method), Variant.build(method, curve=curve)
    fleet = Fleet(day.tz, plain.meta.needs, history())
    made = []
    if Need.FIXES in plain.meta.needs:
        for r in day.fixes:
            t = day.trips[r.trip]
            seen = fleet.observe(r.trip, t.trip_id, t.stops, r.fix, route_id=t.route_id)
            args = r.fix.timestamp, t.route_id
            made.append((seen.predict(plain), seen.predict(curved), *args))
    else:
        for t in day.trips:
            args = t.trip_id, t.stops, 0, t.route_id
            now, without = fleet.before_start(plain, *args)
            made.append(
                (without, fleet.before_start(curved, *args)[1], now, t.route_id)
            )
    assert {m[3] for m in made} == {"R1", "R2", None}
    assert any(m[0] != m[1] for m in made)
    for without, with_curve, now, route_id in made:
        if without is None:
            assert with_curve is None
        else:
            assert with_curve == apply_curve(curve, without, now, route_id)


def test_a_replay_has_a_row_whenever_the_moved_time_changes():
    """A method repeating itself gives no row, but its curve moves on."""
    day = feed_day()
    curve = curve_for("gps", routes=ROUTE_CURVES)
    variants = [Variant.build("gps"), Variant.build("gps", curve=curve)]
    plain, curved = replay(day, variants)
    assert len(curved) > len(plain)

    def states(predictions):
        """Rows by trip and stop: timestamp to (arrival, departure)."""
        p, out = predictions, {}
        for trip, stop, ts, arrival, departure in zip(
            p.trip, p.stop, p.timestamp, p.arrival, p.departure, strict=True
        ):
            out.setdefault((trip, stop), {})[ts] = (arrival, departure)
        return out

    without, moved = states(plain), states(curved)
    assert without.keys() == moved.keys()
    for (trip, stop), rows in without.items():
        points = curve.points_for(day.trips[trip].route_id)
        theirs = moved[trip, stop]
        for ts in rows.keys() | theirs.keys():
            base = rows[max(t for t in rows if t <= ts)]
            got = theirs[max(t for t in theirs if t <= ts)]
            assert got == tuple(t and shift_time(points, t, ts) for t in base)
