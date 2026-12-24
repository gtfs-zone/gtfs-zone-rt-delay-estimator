import json
from datetime import date

import pytest

from gtfs_zone_rt_delay_estimator import cli
from tests.test_replay import _package


@pytest.fixture
def out(tmp_path):
    """An --out that already holds one fetched day, so nothing is downloaded."""
    package = _package(tmp_path)
    out = tmp_path / "out"
    dest = out / "tides" / "f" / "2026-07-24"
    dest.parent.mkdir(parents=True)
    package.rename(dest)
    (out / "gtfs" / "f").mkdir(parents=True)
    (tmp_path / "gtfs.zip").rename(out / "gtfs" / "f" / "a.zip")
    (dest / "datapackage.json").write_text(
        json.dumps({"gtfs_zone": {"gtfs": f"{cli.ARCHIVE}/gtfs/f/a.zip"}})
    )
    return out


def test_feed_output_is_laid_out_like_the_archive(out, tmp_path):
    variants = tmp_path / "variants.yaml"
    variants.write_text(
        """
variants:
  - {id: near, method: gps, params: {depart_dist: 150}}
  - {id: plan, method: schedule, feeds: [f]}
  - {id: other, method: schedule, feeds: [elsewhere]}
"""
    )
    where = ["--feed", "f", "--date", "2026-07-24", "--out", str(out)]
    cli.main([*where, "--variants", str(variants)])
    predictions = out / "tides" / "f" / "2026-07-24" / "predictions"
    assert {p.name for p in predictions.iterdir()} == {"near.csv", "plan.csv"}
    assert "gtfs.zone/near" in (predictions / "near.csv").read_text()
    manifest = json.loads((out / "methods.json").read_text(encoding="utf-8"))
    assert [v["id"] for v in manifest["variants"]] == ["near", "plan"]


def test_one_method_on_a_local_package(out, tmp_path):
    dest = tmp_path / "mine"
    package, gtfs = out / "tides" / "f" / "2026-07-24", out / "gtfs" / "f" / "a.zip"
    where = ["--package", str(package), "--gtfs", str(gtfs), "--out", str(dest)]
    params = ["--params", '{"depart_dist": 150}', "--id", "gps-150"]
    cli.main([*where, "--method", "gps", *params])
    assert (dest / "predictions" / "gps-150.csv").exists()
    assert (dest / "methods.json").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--feed", "f"],
        ["--package", "p", "--method", "gps", "--params", '{"nope": 1}'],
        ["--package", "p", "--method", "gps", "--id", "a/b"],
        ["--package", "p", "--variants", "v.yaml", "--method", "gps"],
        ["--package", "p", "--variants", "absent.yaml"],
    ],
)
def test_bad_arguments_exit(args, tmp_path):
    with pytest.raises(SystemExit) as e:
        cli.main([*args, "--out", str(tmp_path)])
    assert e.value.code == 2


def test_gtfs_url_must_stay_inside_the_output(tmp_path):
    (tmp_path / "datapackage.json").write_text(
        json.dumps({"gtfs_zone": {"gtfs": f"{cli.ARCHIVE}/../../x.zip"}})
    )
    with pytest.raises(SystemExit, match="not an rt-archive GTFS"):
        cli.fetch_gtfs(tmp_path, tmp_path / "out")


def test_parse_dates():
    days = cli.parse_dates("2026-10-30..2026-11-02")
    assert [d.isoformat() for d in days] == [
        "2026-10-30",
        "2026-10-31",
        "2026-11-01",
        "2026-11-02",
    ]
    assert cli.parse_dates("2026-10-30") == [date(2026, 10, 30)]


def test_parse_params(tmp_path):
    assert cli.parse_params('{"depart_dist": 1}') == {"depart_dist": 1}
    path = tmp_path / "p.json"
    path.write_text('{"floor_early": false}')
    assert cli.parse_params(str(path)) == {"floor_early": False}
