from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams
from gtfs_zone_rt_delay_estimator.variants import (
    Variant,
    params_hash,
)


def test_ids():
    plain = Variant.build("gps")
    assert plain.id == "gps"
    assert Variant.build("gps", {"depart_dist": 200}).id == "gps"
    tuned = Variant.build("gps", {"depart_dist": 150})
    assert tuned.id == f"gps-{tuned.params_hash}"
    assert Variant.build("gps", {"depart_dist": 150}, "gps-near").id == "gps-near"


def test_params_hash_is_stable_and_sensitive():
    # Live records and published files already carry this one.
    assert params_hash(GpsParams()) == "3081d3a8"
    assert params_hash(GpsParams()) != params_hash(GpsParams(depart_dist=150))
