import json

import pytest

from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams
from gtfs_zone_rt_delay_estimator.variants import (
    Variant,
    VariantError,
    load_variants,
    params_hash,
)
from tests.feed_day import ROUTE_CURVES, curve_document, curve_for


def test_ids_and_producers():
    plain = Variant.build("gps")
    assert (plain.id, plain.producer) == ("gps", "gtfs.zone/gps")
    assert Variant.build("gps", {"depart_dist": 200}).id == "gps"
    tuned = Variant.build("gps", {"depart_dist": 150})
    assert tuned.id == f"gps-{tuned.params_hash}"
    assert Variant.build("gps", {"depart_dist": 150}, "gps-near").id == "gps-near"


def test_params_hash_is_stable_and_sensitive():
    # Live records and published files already carry this one.
    assert params_hash(GpsParams()) == "3081d3a8"
    assert params_hash(GpsParams()) != params_hash(GpsParams(depart_dist=150))


def test_load_variants(tmp_path):
    path = tmp_path / "variants.yaml"
    path.write_text(
        """
variants:
  - {id: gps, method: gps}
  - id: gps-early
    method: gps
    params: {floor_early: false}
    feeds: [suntran]
"""
    )
    plain, early = load_variants(path)
    assert plain.feeds is None and early.feeds == ("suntran",)
    assert early.build().params == GpsParams(floor_early=False)


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("variants:\n  - {id: a, method: nope}\n", "unknown method 'nope'"),
        ("variants:\n  - {id: a, method: gps, params: {b: 1}}\n", "bad params"),
        ("variants:\n  - {id: a/b, method: gps}\n", "pattern"),
        ("variants:\n  - {id: a, method: gps}\n  - {id: a, method: gps}\n", "twice"),
        ("variant: []\n", "variants"),
        ("", "variants.yaml"),
    ],
)
def test_bad_variants_file_raises_with_the_path(tmp_path, text, needle):
    path = tmp_path / "variants.yaml"
    path.write_text(text)
    with pytest.raises(VariantError) as e:
        load_variants(path)
    assert str(path) in str(e.value) and needle in str(e.value)


LIMITS = (("max_early", 600), ("max_late", 3600))
EARLY = (*LIMITS, ("floor_early", False))
# As published by rt-archive before variants could have a curve.
PUBLISHED = {
    ("last-stop", ()): "44136fa3",
    ("last-vehicle", LIMITS): "119fc612",
    ("schedule", ()): "44136fa3",
    ("segment-history", LIMITS): "fc086c61",
    ("segment-history", EARLY): "a2780bd9",
    ("segment-history", (*EARLY, ("early_share", 0.15))): "b9f2211d",
    ("segment-kalman", LIMITS): "b4dcb412",
}


@pytest.mark.parametrize(("method", "params"), PUBLISHED)
def test_published_hashes_do_not_change(method, params):
    assert Variant.build(method, dict(params)).params_hash == PUBLISHED[method, params]


def test_a_curves_hash_covers_what_it_does():
    def hash_of(**over):
        return Variant.build("gps", curve=curve_for("gps", **over)).params_hash

    plain = hash_of()
    assert plain == "9e763ab8"
    assert plain == hash_of(fitted={"days": 3}, params={"a": 1}, routes={})
    by_route = hash_of(routes=ROUTE_CURVES)
    assert by_route == hash_of(routes={"R1": {**ROUTE_CURVES["R1"], "days": 1}})
    points = ROUTE_CURVES["R1"]["points"]
    hashes = {
        params_hash(GpsParams()),
        plain,
        by_route,
        hash_of(points=points),
        hash_of(routes={"R2": {"points": points}}),
        hash_of(routes={"R1": {"points": [[0, 0]]}}),
    }
    assert len(hashes) == 6


def test_a_curve_changes_the_default_id():
    variant = Variant.build("gps", curve=curve_for("gps"))
    assert variant.id == f"gps-{variant.params_hash}"


def test_a_curve_only_fits_what_it_was_fitted_on():
    curve = curve_for("gps")
    refit = curve_for("gps", params_hash=Variant.build("gps", curve=curve).params_hash)
    for params, wrong, needle in (
        ({}, curve_for("last-stop"), "method 'last-stop'"),
        ({}, curve_for("gps", method_version=METHODS["gps"].meta.version + 1), "ver"),
        ({"depart_dist": 150}, curve, "params_hash '3081d3a8'"),
        ({}, refit, "params_hash"),
    ):
        with pytest.raises(VariantError, match=needle):
            Variant.build("gps", params, curve=wrong)


def _variants_file(tmp_path, feeds):
    path = tmp_path / "variants.yaml"
    path.write_text(
        f"""
variants:
  - id: gps-curve
    method: gps
{feeds}
    curve: {json.dumps(curve_document(fitted={"from": "2026-10-13"}), indent=2)}
"""
    )
    return path


def test_a_variants_file_takes_the_exported_json(tmp_path):
    [spec] = load_variants(_variants_file(tmp_path, "    feeds: [f]"))
    assert spec.build().curve == curve_for("gps", fitted={"from": "2026-10-13"})


@pytest.mark.parametrize("feeds", ["", "    feeds: [g]", "    feeds: [f, g]"])
def test_a_variant_with_a_curve_is_for_its_feed_alone(tmp_path, feeds):
    with pytest.raises(VariantError, match=r"gps-curve: .* feeds must be \[f\]"):
        load_variants(_variants_file(tmp_path, feeds))
