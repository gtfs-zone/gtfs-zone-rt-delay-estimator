"""Replay archived feed-days through prediction methods.

    gtfs-zone-rt-replay --feed columbia-county \\
        --date 2026-10-12..2026-11-20 --method gps --out out/

    gtfs-zone-rt-replay --package path/to/pkg --gtfs gtfs.zip \\
        --method gps --params '{"depart_dist": 150}' --id gps-150 --out out/

    gtfs-zone-rt-replay --feed suntran --date 2026-11-25 \\
        --variants variants.yaml --out out/

`--out` is laid out like rt-archive: packages are fetched into
`tides/<feed>/<date>/` and kept, each variant's predictions go to
`predictions/<variant>.csv` in there, and `methods.json` at the top describes
the variants. With `--package`, `predictions/` is directly under `--out`.
"""

import argparse
import csv
import json
import sys
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from pathlib import Path

from gtfs_zone_rt_delay_estimator.archive import ARCHIVE, get
from gtfs_zone_rt_delay_estimator.config import DEFAULT_HISTORY_DAYS, DEFAULT_METHOD
from gtfs_zone_rt_delay_estimator.history import Row, history_dates, load_history
from gtfs_zone_rt_delay_estimator.manifest import write_manifest
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import Need
from gtfs_zone_rt_delay_estimator.replay import FeedDay, replay, write_csv
from gtfs_zone_rt_delay_estimator.variants import (
    Variant,
    VariantError,
    VariantSpec,
    load_variants,
)


def fetch_package(feed: str, d: date, out: Path) -> Path | None:
    """Download one archived package under `out`, reusing a complete copy."""
    prefix = f"tides/{feed}/{d.isoformat()}"
    dest = out / prefix
    if (dest / "datapackage.json").exists():
        return dest
    dp = get(f"{ARCHIVE}/{prefix}/datapackage.json")
    if dp is None:
        return None
    dest.mkdir(parents=True, exist_ok=True)
    for res in json.loads(dp)["resources"]:
        name = Path(res["path"]).name
        data = get(f"{ARCHIVE}/{prefix}/{name}")
        if data is not None:
            (dest / name).write_bytes(data)
    (dest / "datapackage.json").write_bytes(dp)
    return dest


def fetch_gtfs(package: Path, out: Path) -> Path:
    url = json.loads((package / "datapackage.json").read_text())["gtfs_zone"]["gtfs"]
    name = url.removeprefix(f"{ARCHIVE}/")
    path = out / name
    if name == url or not path.resolve().is_relative_to(out.resolve()):
        raise SystemExit(f"{url}: not an rt-archive GTFS")
    if not path.exists():
        data = get(url)
        if data is None:
            raise SystemExit(f"{url}: not found")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def parse_dates(spec: str) -> list[date]:
    """`YYYY-MM-DD` or an inclusive `YYYY-MM-DD..YYYY-MM-DD` range."""
    first, _, last = spec.partition("..")
    start = date.fromisoformat(first)
    end = date.fromisoformat(last) if last else start
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def parse_params(spec: str | None) -> dict:
    if not spec:
        return {}
    path = Path(spec)
    return json.loads(path.read_text() if path.exists() else spec)


def _visits(feed: str, days: list[date], out: Path) -> Iterator[tuple[date, list[Row]]]:
    for d in days:
        package = fetch_package(feed, d, out)
        if package is None:
            print(f"{feed} {d}: no package for history", file=sys.stderr)
            continue
        with (package / "stop_visits.csv").open(newline="", encoding="utf-8") as f:
            yield d, list(csv.DictReader(f))


def _replay(
    package: Path,
    gtfs: Path,
    specs: Sequence[VariantSpec],
    dest: Path,
    history_source: tuple[str, date, int, Path] | None,
) -> None:
    variants = [s.build() for s in specs]
    if not variants:
        return
    day = FeedDay.load(package, gtfs)
    history = None
    if any(Need.HISTORY in v.meta.needs for v in variants):
        if history_source is None:
            print(f"{package}: replayed without history", file=sys.stderr)
        else:
            feed, d, count, out = history_source
            history = load_history(
                _visits(feed, history_dates(d, count), out), d, day.tz
            )
    dest.mkdir(parents=True, exist_ok=True)
    for predictions in replay(day, variants, history):
        path = dest / f"{predictions.variant.id}.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            write_csv(predictions, f)
        print(f"{path}: {len(predictions)} predictions", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    assert __doc__ is not None
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--package", type=Path, help="a TIDES package directory")
    src.add_argument("--feed", help="an rt-archive feed name, with --date")
    ap.add_argument("--date", help="YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD")
    ap.add_argument("--gtfs", type=Path, help="GTFS zip (default: the package's)")
    ap.add_argument("--variants", type=Path, help="a YAML or JSON variants file")
    ap.add_argument("--method", choices=sorted(METHODS), help="one method")
    ap.add_argument("--params", help="its params: JSON, or a path to a JSON file")
    ap.add_argument("--id", help="its variant id (default: from method and params)")
    ap.add_argument(
        "--history-days",
        type=int,
        default=DEFAULT_HISTORY_DAYS,
        help="earlier days fetched for methods that learn from them (default "
        "%(default)s)",
    )
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    if args.variants and (args.method or args.params or args.id):
        ap.error("--variants replaces --method, --params and --id")
    if args.feed and not args.date:
        ap.error("--feed needs --date")
    try:
        if args.variants:
            specs = load_variants(args.variants)
        else:
            method, params = args.method or DEFAULT_METHOD, parse_params(args.params)
            variant = Variant.build(method, params, args.id)
            specs = [VariantSpec(id=variant.id, method=method, params=params)]
    except (VariantError, ValueError) as e:
        ap.error(str(e))

    args.out.mkdir(parents=True, exist_ok=True)
    if args.package:
        gtfs = args.gtfs or fetch_gtfs(args.package, args.out)
        _replay(args.package, gtfs, specs, args.out / "predictions", None)
    else:
        specs = [s for s in specs if s.feeds is None or args.feed in s.feeds]
        for d in parse_dates(args.date):
            package = fetch_package(args.feed, d, args.out)
            if package is None:
                print(f"{args.feed} {d}: no package", file=sys.stderr)
                continue
            _replay(
                package,
                args.gtfs or fetch_gtfs(package, args.out),
                specs,
                package / "predictions",
                (args.feed, d, args.history_days, args.out),
            )
    write_manifest(args.out / "methods.json", [s.build() for s in specs])


if __name__ == "__main__":
    main()
