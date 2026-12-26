"""Replays a recorded feed-day through prediction methods.

Every fix of the feed goes through the live worker's engine in time order, and
what comes out is what the method would have predicted live. The result is
integer columns; `write_csv` turns them into a TIDES `stop_time_predictions.csv`.
"""

import csv
import io
import zipfile
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import IO
from zoneinfo import ZoneInfo

from gtfs_zone_rt_delay_estimator.engine import (
    TRIP_UPDATE_TTL,
    Fleet,
    runs_on_fixes,
)
from gtfs_zone_rt_delay_estimator.predictors.base import Fix, Need, Prediction
from gtfs_zone_rt_delay_estimator.segments import History
from gtfs_zone_rt_delay_estimator.timestamps import epoch, iso
from gtfs_zone_rt_delay_estimator.trip_math import (
    scheduled_arrival,
    scheduled_departure,
    service_day_start,
)
from gtfs_zone_rt_delay_estimator.variants import Variant

PREDICTION_COLUMNS = (
    "service_date",
    "trip_id_performed",
    "trip_stop_sequence",
    "producer",
    "prediction_timestamp",
    "trip_id_scheduled",
    "scheduled_stop_sequence",
    "vehicle_id",
    "stop_id",
    "predicted_arrival_time",
    "predicted_departure_time",
    "arrival_uncertainty",
    "departure_uncertainty",
    "schedule_relationship",
)

Row = Mapping[str, str]


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PerformedTrip:
    """A trip that ran.

    all_stops: every scheduled stop, including any without coordinates, so
    trip_stop_sequence matches the archive's (index + 1).
    stops: those the live worker would load, which have coordinates.
    Both have the GTFS times, or the archive's if it corrected any on this trip.
    actuals: when each stop, by index, was served. Only used to leave out the
    withdrawal of a stop that was, never shown to a method.
    route_id: None if the archive does not say.
    """

    service_date: str
    trip_id_performed: str
    trip_id: str
    all_stops: list[dict]
    stops: list[dict]
    actuals: dict[int, int]
    route_id: str | None = None


@dataclass(frozen=True, slots=True)
class RecordedFix:
    """trip and vehicle: indexes into `FeedDay.trips` and `FeedDay.vehicles`."""

    trip: int
    vehicle: int
    fix: Fix


@dataclass(frozen=True)
class FeedDay:
    """One feed's recorded service day, parsed once for any number of variants.

    trips: sorted by trip_id_performed. fixes: in time order. vehicles: the ids,
    "" first.
    """

    tz: ZoneInfo
    trips: list[PerformedTrip]
    fixes: list[RecordedFix]
    vehicles: list[str]

    @classmethod
    def load(cls, package: Path, gtfs: Path) -> "FeedDay":
        """From a TIDES package directory and the GTFS zip it was built with."""
        with (
            _open(package / "trips_performed.csv") as performed,
            _open(package / "stop_visits.csv") as visits,
            _open(package / "vehicle_locations.csv") as locations,
        ):
            return cls.from_rows(
                csv.DictReader(performed),
                csv.DictReader(visits),
                csv.DictReader(locations),
                gtfs,
            )

    @classmethod
    def from_rows(
        cls,
        trips_performed: Iterable[Row],
        stop_visits: Iterable[Row],
        vehicle_locations: Iterable[Row],
        gtfs: Path | IO[bytes],
    ) -> "FeedDay":
        """From the package's tables, as rows of strings keyed by column.

        The archive corrects the schedule of trips whose stops have a wrong timezone.
        On a trip where the scheduled times of `stop_visits` differ from the GTFS,
        they replace it for the whole trip, and a stop without one is untimed.
        """
        # trip_id_performed to (service_date, trip_id_scheduled)
        named: dict[str, tuple[str, str]] = {}
        routes: dict[str, str | None] = {}
        for r in trips_performed:
            key = r["trip_id_performed"]
            named[key] = (r.get("service_date") or "", r.get("trip_id_scheduled") or "")
            routes[key] = r.get("route_id") or None
        vehicles = {"": 0}
        pings: list[tuple[int, str, int, Fix]] = []
        seen: set[str] = set()
        for r in vehicle_locations:
            key = r.get("trip_id_performed")
            ts = epoch(r.get("event_timestamp"))
            if not key or not r.get("latitude") or not r.get("longitude") or ts is None:
                continue
            if key not in seen:
                seen.add(key)
                day, trip_id = named.get(key, ("", ""))
                named[key] = (
                    r.get("service_date") or day,
                    trip_id or r.get("trip_id_scheduled") or key,
                )
            fix = Fix(
                ts,
                float(r["latitude"]),
                float(r["longitude"]),
                float(r["heading"]) if r.get("heading") else None,
                float(r["speed"]) if r.get("speed") else None,
            )
            vehicle = vehicles.setdefault(r.get("vehicle_id") or "", len(vehicles))
            pings.append((ts, key, vehicle, fix))
        actuals: defaultdict[str, dict[int, int]] = defaultdict(dict)
        planned: defaultdict[str, _Planned] = defaultdict(dict)
        for r in stop_visits:
            times = (
                epoch(r.get("schedule_arrival_time")),
                epoch(r.get("schedule_departure_time")),
            )
            if r.get("scheduled_stop_sequence") and times != (None, None):
                sequence = int(r["scheduled_stop_sequence"])
                planned[r["trip_id_performed"]][sequence] = times
            at = epoch(r.get("actual_arrival_time")) or epoch(
                r.get("actual_departure_time")
            )
            if at is not None:
                actuals[r["trip_id_performed"]][int(r["trip_stop_sequence"]) - 1] = at

        tz, schedule = load_gtfs(gtfs, {trip_id for _, trip_id in named.values()})
        starts = _package_day_starts(named, planned, schedule, tz)
        trips = []
        for key, (service_date, trip_id) in sorted(named.items()):
            if trip_id not in schedule:
                continue
            stops = schedule[trip_id]
            if service_date in starts:
                stops = _with_planned(stops, planned[key], starts[service_date])
            trips.append(
                PerformedTrip(
                    service_date=service_date,
                    trip_id_performed=key,
                    trip_id=trip_id,
                    all_stops=stops,
                    stops=[s for s in stops if s["stop_lat"] is not None],
                    actuals=actuals.get(key, {}),
                    route_id=routes.get(key),
                )
            )
        index = {t.trip_id_performed: i for i, t in enumerate(trips)}
        # Fixes with the same timestamp go by trip, so the order never depends
        # on how the package happens to be sorted.
        pings.sort(key=lambda p: p[:2])
        fixes = [
            RecordedFix(index[key], vehicle, fix)
            for _, key, vehicle, fix in pings
            if key in index
        ]
        return cls(tz, trips, fixes, list(vehicles))


# A trip's scheduled (arrival, departure) epochs in the package, by stop_sequence.
_Planned = dict[int, tuple[int | None, int | None]]


def _package_day_starts(
    named: Mapping[str, tuple[str, str]],
    planned: Mapping[str, _Planned],
    schedule: Mapping[str, list[dict]],
    tz: ZoneInfo,
) -> dict[str, int]:
    """The epoch each service date's scheduled times count from in the package.

    Archive packages may count from local midnight instead of `service_day_start`,
    an hour apart on a day the clocks change. Whichever makes more stops agree with
    the GTFS is the one the package used.
    """
    agree: defaultdict[str, Counter[int]] = defaultdict(Counter)
    for key, times in planned.items():
        service_date, trip_id = named.get(key, ("", ""))
        if not service_date:
            continue
        day = date.fromisoformat(service_date)
        midnight = int(datetime.combine(day, time.min, tz).timestamp())
        # Listed first, so it wins a tie.
        starts = dict.fromkeys((service_day_start(day, tz), midnight))
        for start in starts:
            agree[service_date][start] += sum(
                _since(times[s["stop_sequence"]], start) == _gtfs_times(s)
                for s in schedule.get(trip_id, ())
                if s["stop_sequence"] in times
            )
    return {d: counts.most_common(1)[0][0] for d, counts in agree.items()}


def _gtfs_times(stop: dict) -> tuple[int | None, int | None]:
    return scheduled_arrival(stop), scheduled_departure(stop)


def _since(
    times: tuple[int | None, int | None], start: int
) -> tuple[int | None, int | None]:
    """Seconds after `start`, each filled from the other as for a GTFS stop."""
    arrival, departure = times
    arrival = departure if arrival is None else arrival
    departure = arrival if departure is None else departure
    if arrival is None or departure is None:
        return None, None
    return arrival - start, departure - start


def _with_planned(stops: list[dict], planned: _Planned, start: int) -> list[dict]:
    """`stops` with the package's scheduled times if any of them differs.

    The same list otherwise: a stop the archive only interpolated stays untimed, as
    it is for the live worker.
    """
    times = [
        _since(planned.get(s["stop_sequence"], (None, None)), start) for s in stops
    ]
    if all(
        t == _gtfs_times(s) or None in t or None in _gtfs_times(s)
        for t, s in zip(times, stops, strict=True)
    ):
        return stops
    return [
        {**s, "arrival_time": _gtfs_text(a), "departure_time": _gtfs_text(d)}
        for s, (a, d) in zip(stops, times, strict=True)
    ]


def _gtfs_text(seconds: int | None) -> str | None:
    """HH:MM:SS as `parse_gtfs_time` reads it. The hour of -600 s is -1."""
    if seconds is None:
        return None
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _open(path: Path) -> IO[str]:
    return path.open(newline="", encoding="utf-8")


def load_gtfs(
    source: Path | IO[bytes], trip_ids: set[str]
) -> tuple[ZoneInfo, dict[str, list[dict]]]:
    """The agency's zone, and the stop_times of `trip_ids` by stop_sequence.

    A stop_time has the stop's coordinates, or None for both without them.
    """
    with zipfile.ZipFile(source) as zf:

        def rows(name: str) -> csv.DictReader:
            return csv.DictReader(io.TextIOWrapper(zf.open(name), "utf-8-sig"))

        agency = next(iter(rows("agency.txt")))
        stops = {
            r["stop_id"]: (float(r["stop_lat"]), float(r["stop_lon"]))
            for r in rows("stops.txt")
            if r.get("stop_lat") and r.get("stop_lon")
        }
        trips: defaultdict[str, list[dict]] = defaultdict(list)
        for r in rows("stop_times.txt"):
            if r["trip_id"] not in trip_ids:
                continue
            lat, lon = stops.get(r["stop_id"], (None, None))
            trips[r["trip_id"]].append(
                {
                    "trip_id": r["trip_id"],
                    "stop_id": r["stop_id"],
                    "arrival_time": r.get("arrival_time") or None,
                    "departure_time": r.get("departure_time") or None,
                    "stop_sequence": int(r["stop_sequence"]),
                    "stop_lat": lat,
                    "stop_lon": lon,
                }
            )
    for stop_times in trips.values():
        stop_times.sort(key=lambda s: s["stop_sequence"])
    return ZoneInfo(agency["agency_timezone"]), dict(trips)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _column() -> array[int]:
    return array("I")


@dataclass(frozen=True)
class Predictions:
    """One variant's predictions for a feed-day, a row per change.

    Unsigned 32-bit columns, sorted by trip, stop and timestamp. A stop keeps
    its last prediction until the next row for it.

    trip: index into `day.trips`. stop: index into that trip's `all_stops`.
    timestamp, arrival, departure: epoch seconds. 0 is none, and a row without
    either time withdraws the prediction.
    vehicle: index into `day.vehicles`.
    """

    variant: Variant
    day: FeedDay
    trip: array[int] = field(default_factory=_column)
    stop: array[int] = field(default_factory=_column)
    timestamp: array[int] = field(default_factory=_column)
    arrival: array[int] = field(default_factory=_column)
    departure: array[int] = field(default_factory=_column)
    vehicle: array[int] = field(default_factory=_column)

    def __len__(self) -> int:
        return len(self.timestamp)


# (predicted arrival, predicted departure), 0 for none.
_State = tuple[int, int]
_WITHDRAWN: _State = (0, 0)


class _TripOutput:
    """Turns one trip's successive predictions into rows, only where they change."""

    def __init__(self, trip: PerformedTrip) -> None:
        self._actuals = trip.actuals
        self._index = {s["stop_sequence"]: i for i, s in enumerate(trip.all_stops)}
        self._current: dict[int, _State] = {}
        self._written: int | None = None
        # By stop index: timestamp, arrival, departure, vehicle, repeated.
        self.rows: dict[int, array[int]] = {}

    def write(self, prediction: Prediction, ts: int, vehicle: int) -> None:
        states = {}
        for u in prediction.stop_time_updates:
            state = (u.get("arrival_time") or 0, u.get("departure_time") or 0)
            if state != _WITHDRAWN:
                states[self._index[u["stop_sequence"]]] = state
        for idx in [i for i in self._current if i not in states]:
            self._withdraw(idx, ts, vehicle)
        for idx, state in states.items():
            if self._current.get(idx) != state:
                self._current[idx] = state
                self._row(idx, ts, state, vehicle)
        self._written = ts

    def expire(self, now: int | None) -> None:
        """Withdraw everything if the live record would have expired by `now`."""
        if self._written is None:
            return
        expires = self._written + TRIP_UPDATE_TTL
        if now is None or now > expires:
            for idx in list(self._current):
                self._withdraw(idx, expires, 0)
            self._written = None

    def _withdraw(self, idx: int, ts: int, vehicle: int) -> None:
        del self._current[idx]
        actual = self._actuals.get(idx)
        # A stop that left the prediction because it was served needs no row.
        if actual is None or ts < actual:
            self._row(idx, ts, _WITHDRAWN, vehicle)

    def _row(self, idx: int, ts: int, state: _State, vehicle: int) -> None:
        rows = self.rows.get(idx)
        if rows is None:
            rows = self.rows[idx] = _column()
        rows.extend((ts, *state, vehicle))


def replay(
    day: FeedDay, variants: Sequence[Variant], history: History | None = None
) -> list[Predictions]:
    """What each variant would have predicted live, in the order given.

    history: from `history.load_history` for this service day. Without it, a
    method that needs history sees an empty one.
    """
    needs = {need for v in variants for need in v.meta.needs}
    dates = {
        t.service_date: date.fromisoformat(t.service_date)
        for t in day.trips
        if t.service_date
    }
    bases = {name: service_day_start(d, day.tz) for name, d in dates.items()}
    if (
        Need.HISTORY in needs
        and history is not None
        and history.latest_base is not None
        and bases
        and history.latest_base >= min(bases.values())
    ):
        raise ValueError("history reaches into the day being replayed")

    fleet = Fleet(day.tz, needs, history)
    outputs = [[_TripOutput(t) for t in day.trips] for _ in variants]
    on_fixes = []
    for variant, output in zip(variants, outputs, strict=True):
        if runs_on_fixes(variant):
            on_fixes.append((variant, output))
        else:
            _replay_schedule(day, fleet, variant, output, bases)

    latest = [0] * len(day.trips)
    for r in day.fixes if on_fixes else ():
        ts = r.fix.timestamp
        trip = day.trips[r.trip]
        if ts <= latest[r.trip] or not trip.stops:
            continue
        latest[r.trip] = ts
        seen = fleet.observe(
            r.trip,
            trip.trip_id,
            trip.stops,
            r.fix,
            dates.get(trip.service_date),
            trip.route_id,
        )
        for variant, output in on_fixes:
            out = output[r.trip]
            out.expire(ts)
            prediction = seen.predict(variant)
            if prediction is not None:
                out.write(prediction, ts, r.vehicle)
    for _, output in on_fixes:
        for out in output:
            out.expire(None)
    return [
        _columns(variant, day, output)
        for variant, output in zip(variants, outputs, strict=True)
    ]


def _replay_schedule(
    day: FeedDay,
    fleet: Fleet,
    variant: Variant,
    output: list[_TripOutput],
    bases: dict[str, int],
) -> None:
    for trip, out in zip(day.trips, output, strict=True):
        base = bases.get(trip.service_date)
        if base is None:
            continue
        made = fleet.before_start(
            variant, trip.trip_id, trip.stops, base, trip.route_id
        )
        if made is not None and made[1] is not None:
            out.write(made[1], made[0], 0)


def _columns(variant: Variant, day: FeedDay, output: list[_TripOutput]) -> Predictions:
    out = Predictions(variant, day)
    for n, trip in enumerate(output):
        for idx in sorted(trip.rows):
            rows = trip.rows[idx]
            count = len(rows) // 4
            out.trip.extend(array("I", [n]) * count)
            out.stop.extend(array("I", [idx]) * count)
            out.timestamp.extend(rows[0::4])
            out.arrival.extend(rows[1::4])
            out.departure.extend(rows[2::4])
            out.vehicle.extend(rows[3::4])
        trip.rows.clear()
    return out


def write_csv(predictions: Predictions, f: IO[str]) -> None:
    """Write TIDES `stop_time_predictions`. Open `f` with newline=""."""
    p = predictions
    vehicles = [_cells(v) for v in p.day.vehicles]
    f.write(_cells(*PREDICTION_COLUMNS) + "\n")
    at = (-1, -1)
    head = middle = stop_id = ""
    lines: list[str] = []
    for trip_no, idx, ts, arrival, departure, vehicle in zip(
        p.trip, p.stop, p.timestamp, p.arrival, p.departure, p.vehicle, strict=True
    ):
        if (trip_no, idx) != at:
            f.writelines(lines)
            lines.clear()
            at = (trip_no, idx)
            trip = p.day.trips[trip_no]
            stop = trip.all_stops[idx]
            head = _cells(
                trip.service_date,
                trip.trip_id_performed,
                idx + 1,
                p.variant.producer,
            )
            middle = _cells(trip.trip_id, stop["stop_sequence"])
            stop_id = _cells(stop["stop_id"])
        lines.append(
            f"{head},{iso(ts)},{middle},{vehicles[vehicle]},{stop_id},"
            f"{iso(arrival) if arrival else ''},{iso(departure) if departure else ''},"
            f",,{'Scheduled' if arrival or departure else ''}\n"
        )
    f.writelines(lines)


def _cells(*values: object) -> str:
    # A lone empty cell would come out quoted, so end with one that is cut off.
    out = io.StringIO()
    csv.writer(out, lineterminator="").writerow([*values, "."])
    return out.getvalue()[:-2]
