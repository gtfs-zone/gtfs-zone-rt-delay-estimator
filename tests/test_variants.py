import pytest

from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams
from gtfs_zone_rt_delay_estimator.variants import (
    Variant,
    VariantError,
    load_variants,
    params_hash,
)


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
