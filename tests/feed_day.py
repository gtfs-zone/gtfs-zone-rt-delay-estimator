"""A small recorded feed-day: buses follow each other over shared stops."""

import csv
import io
import zipfile
from datetime import UTC, datetime

from gtfs_zone_rt_delay_estimator.curve import Curve
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.replay import FeedDay
from gtfs_zone_rt_delay_estimator.segments import Dwell, History, SegmentRun
from gtfs_zone_rt_delay_estimator.timestamps import iso
from gtfs_zone_rt_delay_estimator.variants import params_hash

D = "2026-07-24"
MIDNIGHT = int(datetime(2026, 7, 24, tzinfo=UTC).timestamp())
DAY = 86400
# Stops 0.01 degrees of latitude (1.1 km) apart, scheduled 3 min apart.
STOPS = 8
STEP = 0.01
HEADWAY = 180


def lat(position):
    """The latitude of a position counted in stops."""
    return 45.0 + STEP * position


def hms(seconds):
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def gtfs_zip(trips, stops=STOPS):
    """trips: trip_id to its start, in seconds after midnight."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("agency.txt", "agency_id,agency_timezone\nA,UTC\n")
        zf.writestr(
            "stops.txt",
            "stop_id,stop_lat,stop_lon\n"
            + "".join(f"S{i},{lat(i)},-73.0\n" for i in range(stops)),
        )
        lines = ["trip_id,arrival_time,departure_time,stop_id,stop_sequence"]
        for trip, start in trips.items():
            for i in range(stops):
                t = hms(start + HEADWAY * i)
                lines.append(f"{trip},{t},{t},S{i},{i + 1}")
        zf.writestr("stop_times.txt", "\n".join(lines) + "\n")
    out.seek(0)
    return out


# trip_id: start, seconds late at the start, running time relative to the plan
TRIPS = {
    "T1": (8 * 3600, 0, 1.0),
    "T2": (8 * 3600 + 420, 60, 1.3),
    "T3": (8 * 3600 + 900, 0, 0.8),
    "T4": (8 * 3600 + 1200, 240, 1.1),
}


def tables():
    """trips_performed, stop_visits and vehicle_locations rows."""
    performed, visits, locations = [], [], []
    for n, (trip, (start, late, pace)) in enumerate(TRIPS.items()):
        performed.append(
            {
                "service_date": D,
                "trip_id_performed": trip,
                "trip_id_scheduled": trip,
                # T1 and T3, T2, and one the archive says nothing about.
                "route_id": ("R1", "R2", "R1", "")[n],
            }
        )
        left = MIDNIGHT + start + late
        leg = HEADWAY * pace
        for i in range(STOPS):
            at = iso(round(left + leg * i))
            due = iso(MIDNIGHT + start + HEADWAY * i)
            visits.append(
                {
                    "service_date": D,
                    "trip_id_performed": trip,
                    "trip_stop_sequence": str(i + 1),
                    "scheduled_stop_sequence": str(i + 1),
                    "stop_id": f"S{i}",
                    "schedule_arrival_time": due,
                    "schedule_departure_time": due,
                    "actual_arrival_time": "" if i == 0 else at,
                    "actual_departure_time": at,
                }
            )
        # From 5 min before the start, every 40 s, not in step between trips.
        ts = MIDNIGHT + start - 300 + 7 * n
        while ts < left + leg * (STOPS - 1) + 120:
            where = min(STOPS - 1, max(0.0, (ts - left) / leg))
            locations.append(
                {
                    "service_date": D,
                    "event_timestamp": iso(ts),
                    "trip_id_performed": trip,
                    "trip_id_scheduled": trip,
                    "vehicle_id": f"bus-{n}",
                    "latitude": f"{lat(where):.6f}",
                    "longitude": "-73.0",
                    "heading": "0",
                    "speed": "6",
                }
            )
            ts += 40
    return performed, visits, locations


def gtfs():
    """The GTFS has T4 an hour late, which its stop_visits correct."""
    starts = {trip: start for trip, (start, _, _) in TRIPS.items()}
    return gtfs_zip({**starts, "T4": starts["T4"] + 3600})


def feed_day(until=None):
    """The day as known at `until`, with nothing worked out afterwards."""
    performed, visits, locations = tables()
    if until is not None:
        locations = [r for r in locations if r["event_timestamp"] < iso(until)]
        # The schedule is known in advance, what happened is not.
        unseen = {"actual_arrival_time": "", "actual_departure_time": ""}
        visits = [{**r, **unseen} for r in visits]
    return FeedDay.from_rows(performed, visits, locations, gtfs())


def history():
    """Two earlier days, three runs of every segment on each."""

    def observed():
        for days_ago in (3, 2):
            base = MIDNIGHT - days_ago * DAY
            for hour in (7, 8, 9):
                for i in range(STOPS - 1):
                    left = base + hour * 3600 + HEADWAY * i
                    arrived = left + 150 + 20 * days_ago
                    yield (
                        (f"S{i}", f"S{i + 1}"),
                        SegmentRun(left, arrived, HEADWAY, base),
                    )
                    yield f"S{i + 1}", Dwell(arrived, arrived + 15, base)

    return History(observed())


POINTS = [[60, -10], [300, -80], [900, -140], [1800, 120]]
ROUTE_CURVES = {"R1": {"points": [[0, 0], [600, -200]], "days": 9}}


def curve_document(method="gps", **over):
    """A curve as rt-accuracy exports it, for a method at its default params."""
    cls = METHODS[method]
    return {
        "schema_version": 1,
        "feed": "f",
        "method": method,
        "method_version": cls.meta.version,
        "params_hash": params_hash(cls.Params()),
        "points": POINTS,
        **over,
    }


def curve_for(method, **over):
    return Curve.model_validate(curve_document(method, **over))


def csv_rows(text):
    return list(csv.DictReader(io.StringIO(text)))
