import json

import pytest

from gtfs_zone_rt_delay_estimator import config
from gtfs_zone_rt_delay_estimator.predictors.base import Need
from gtfs_zone_rt_delay_estimator.predictors.gps import GpsParams
from tests.feed_day import curve_document, curve_for


def _write(tmp_path, text):
    path = tmp_path / "predictors.yaml"
    path.write_text(text)
    return str(path)


def test_no_path_is_gps_at_defaults():
    predictors = config.load(None)
    assert predictors.default.meta.id == "gps"
    assert predictors.default.params == GpsParams()
    assert predictors.feeds == {} and predictors.trackers == {}


def test_missing_file_is_gps_at_defaults(tmp_path):
    predictors = config.load(str(tmp_path / "absent.yaml"))
    assert predictors.default.params == GpsParams()


def test_default_only(tmp_path):
    path = _write(tmp_path, "default:\n  method: gps\n  params: {depart_dist: 150}\n")
    predictors = config.load(path)
    assert predictors.default.params.depart_dist == 150
    assert predictors.for_tracker("any", "one").params.depart_dist == 150


def test_per_feed_and_per_tracker(tmp_path):
    path = _write(
        tmp_path,
        """
default:
  method: gps
feeds:
  columbia-county:
    method: gps
    params: {depart_dist: 100}
trackers:
  columbia-county/bus-1:
    method: gps
    params: {floor_early: false}
""",
    )
    predictors = config.load(path)
    assert predictors.for_tracker("columbia-county", "bus-1").params == GpsParams(
        floor_early=False
    )
    assert predictors.for_tracker("columbia-county", "bus-2").params == GpsParams(
        depart_dist=100
    )
    assert predictors.for_tracker("hudsonlink", "bus-1").params == GpsParams()
    assert predictors.for_tracker(None, None).params == GpsParams()


def test_params_hash_follows_params(tmp_path):
    path = _write(
        tmp_path,
        "feeds:\n  a: {method: gps, params: {depart_dist: 100}}\n  b: {method: gps}\n",
    )
    predictors = config.load(path)
    assert predictors.feeds["a"].params_hash != predictors.feeds["b"].params_hash
    assert predictors.feeds["b"].params_hash == predictors.default.params_hash


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("default: {method: nope}\n", "unknown method 'nope'"),
        ("feeds:\n  x: {method: gps, params: {bogus: 1}}\n", "feeds.x"),
        ("default: {method: gps, params: {depart_dist: far}}\n", "depart_dist"),
        ("default: {method: schedule}\n", "does not use vehicle positions"),
        ("defualt: {method: gps}\n", "defualt"),
        ("default: [\n", "predictors.yaml"),
    ],
)
def test_bad_config_raises_with_the_path(tmp_path, text, needle):
    path = _write(tmp_path, text)
    with pytest.raises(config.ConfigError) as e:
        config.load(path)
    assert path in str(e.value)
    assert needle in str(e.value)


def test_feed_needs_covers_the_feed_and_its_trackers(tmp_path):
    path = _write(tmp_path, "trackers:\n  a/b: {method: last-stop}\n")
    predictors = config.load(path)
    assert predictors.feed_needs("a") == {Need.FIXES, Need.RECENT}
    assert predictors.feed_needs("other") == {Need.FIXES}


def test_a_method_with_history_needs_a_source(tmp_path):
    feeds = "feeds:\n  a: {method: segment-history}\n"
    with pytest.raises(config.ConfigError, match=r"feeds\.a: .* history\.a"):
        config.load(_write(tmp_path, feeds))
    source = "history:\n  a: {archive_feed: a-archive}\n"
    predictors = config.load(_write(tmp_path, feeds + source))
    assert predictors.history["a"].archive_feed == "a-archive"
    assert (predictors.history["a"].days, predictors.history["a"].build_lag_days) == (
        14,
        1,
    )
    trackers = "trackers:\n  a/b: {method: segment-history}\n"
    with pytest.raises(config.ConfigError, match=r"trackers\.a/b"):
        config.load(_write(tmp_path, trackers))


def test_a_history_source_is_a_feed_name(tmp_path):
    path = _write(tmp_path, "history:\n  a: {archive_feed: ../other}\n")
    with pytest.raises(config.ConfigError, match="archive_feed"):
        config.load(path)


def _with_curve(tmp_path, where, more="", **over):
    entry = {"method": "gps", "curve": curve_document() | over}
    return _write(tmp_path, f"{where.format(json.dumps(entry))}\n{more}")


@pytest.mark.parametrize("where", ["feeds: {{f: {}}}", "trackers: {{f/bus: {}}}"])
def test_a_curve_is_for_its_feed(tmp_path, where):
    predictors = config.load(_with_curve(tmp_path, where))
    assert predictors.for_tracker("f", "bus").curve == curve_for("gps")
    assert predictors.default.curve is None
    with pytest.raises(config.ConfigError, match="is for feed 'g', not 'f'"):
        config.load(_with_curve(tmp_path, where, feed="g"))
    history = "history: {f: {archive_feed: g}}\n"
    for name in ("f", "g"):
        config.load(_with_curve(tmp_path, where, history, feed=name))
    with pytest.raises(config.ConfigError, match="not 'f' or 'g'"):
        config.load(_with_curve(tmp_path, where, history, feed="h"))


@pytest.mark.parametrize(
    ("where", "over", "needle"),
    [
        ("default: {}", {}, "default: a curve is for one feed"),
        ("feeds: {{f: {}}}", {"method": "last-stop"}, "feeds.f: .*'last-stop'"),
        ("feeds: {{f: {}}}", {"method_version": 99}, "feeds.f: .*version 99"),
        ("feeds: {{f: {}}}", {"params_hash": "00000000"}, "feeds.f: .*'00000000'"),
        ("feeds: {{f: {}}}", {"points": [[5, -9]]}, "into the past"),
    ],
)
def test_a_curve_that_cannot_be_used(tmp_path, where, over, needle):
    with pytest.raises(config.ConfigError, match=needle):
        config.load(_with_curve(tmp_path, where, **over))
