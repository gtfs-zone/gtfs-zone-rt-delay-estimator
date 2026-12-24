import math
from datetime import date, datetime, time, timedelta, tzinfo
from functools import lru_cache
from operator import itemgetter
from typing import NamedTuple

# How far outside a trip's scheduled span a fix may fall and still be counted as
# belonging to that service day. Generous enough for a badly delayed vehicle,
# tight enough that a 23:00-25:30 trip and the *next* day's run of the same trip
# never both match.
SERVICE_DAY_SLACK = 3 * 3600

# A vehicle counts as departed from its origin once it is this far (metres) from
# the origin and this much closer to the next stop. Until then it is held at the
# origin, so a layover in a terminal lot never reads as an early departure.
DEPART_DIST = 200
# The shorter distance used when speed and bearing say it is driving off toward
# the next stop.
DEPART_DIST_MOVING = 75
MOVING_SPEED = 2.0  # metres/second
HEADING_TOLERANCE = 45  # degrees either side of the origin -> next stop bearing

EARTH_RADIUS = 6_371_000  # metres

# Square degrees, about 1 mm: passes this close to each other tie. Out-and-back
# trips retrace their line, and rounding must not pick the pass.
SAME_PLACE = 1e-16

_SEQUENCE = itemgetter("stop_sequence")


@lru_cache(maxsize=100_000)
def parse_gtfs_time(time_str: str) -> int:
    """Parse GTFS time string (HH:MM:SS, may be >24:00) to seconds since midnight."""
    h, m, s = time_str.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def scheduled_arrival(stop: dict) -> int | None:
    """Seconds after the service day's start, from the departure if need be."""
    t = stop.get("arrival_time") or stop.get("departure_time")
    return parse_gtfs_time(t) if t else None


def scheduled_departure(stop: dict) -> int | None:
    """Seconds after the service day's start, from the arrival if need be."""
    t = stop.get("departure_time") or stop.get("arrival_time")
    return parse_gtfs_time(t) if t else None


@lru_cache(maxsize=1000)
def service_day_start(day: date, tz: tzinfo) -> int:
    """Epoch that GTFS times of this service day count from: noon minus 12 h.

    That is local midnight, except on a day the clocks change, when counting from
    midnight would put every time after the change an hour off.
    """
    return int(datetime.combine(day, time(12), tz).timestamp()) - 12 * 3600


def scheduled_span(trip_stops: list[dict]) -> tuple[int, int] | None:
    """First and last scheduled time of the trip, or None if it is untimed."""
    times = [t for t in map(scheduled_arrival, trip_stops) if t is not None]
    return (min(times), max(times)) if times else None


def service_day_base(fix_epoch: int, tz: tzinfo, span: tuple[int, int] | None) -> int:
    """Start (`service_day_start`) of the service day this fix belongs to.

    GTFS times run past 24:00:00 for trips that cross midnight, so the fix's own
    calendar date is the wrong base in the small hours: a 01:00 fix on a trip
    scheduled 23:00-25:30 belongs to *yesterday's* service day, and measuring it
    against today's start puts the vehicle a full day early.

    Try today's start, then yesterday's and as many days before as the trip's last
    time runs past, and take the first whose offset lands inside the trip's
    scheduled span (plus slack). Falls back to today's start when none fits (better
    a base than no prediction at all).

    A trip that takes over 24 hours can fit several days, of which this picks the
    latest. Only knowing the service date settles that.

    span: the trip's `scheduled_span`.
    """
    today = datetime.fromtimestamp(fix_epoch, tz=tz).date()
    if span is not None:
        latest = span[1] + SERVICE_DAY_SLACK
        for back in range(max(1, latest // 86400) + 1):
            base = service_day_start(today - timedelta(days=back), tz)
            if span[0] - SERVICE_DAY_SLACK <= fix_epoch - base <= latest:
                return base
    return service_day_start(today, tz)


def find_segment_and_ratio(
    lat: float,
    lon: float,
    stop_lats: list[float],
    stop_lons: list[float],
    lo: float = 0.0,
    hi: float = math.inf,
) -> tuple[int, float]:
    """Find the nearest polyline segment to (lat, lon) and the fraction along it.

    Longitudes are scaled by cos(lat) for an approximate equal-area projection so
    that distances are comparable across both axes.

    Returns (segment_index, t) where segment_index is the index of the behind stop
    and t in [0, 1] is the ratio along that segment toward the ahead stop. Of equally
    near segments the first wins, so a fix nearest to a stop itself ends the segment
    before it.

    lo, hi: only look at this stretch of the line, as `scheduled_position` counts.
    """
    cos_lat = math.cos(math.radians(lat))
    px, py = lon * cos_lat, lat
    best = math.inf
    first = min(int(lo), len(stop_lats) - 2)
    last = min(int(min(hi, len(stop_lats))), len(stop_lats) - 2)
    segment, ratio = first, 0.0
    ax, ay = stop_lons[first] * cos_lat, stop_lats[first]
    for i in range(first + 1, last + 2):
        bx, by = stop_lons[i] * cos_lat, stop_lats[i]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = ((px - ax) * dx + (py - ay) * dy) / length2 if length2 > 0 else 0.0
        t = 0.0 if t < 0 else 1.0 if t > 1 else t
        if i <= lo + 1 or i > hi:
            t = max(lo - i + 1, min(hi - i + 1, t))
        ex, ey = px - ax - t * dx, py - ay - t * dy
        off2 = ex * ex + ey * ey
        if off2 < best - SAME_PLACE:
            best, segment, ratio = off2, i - 1, t
        ax, ay = bx, by
    return segment, ratio


def scheduled_position(stops: list[dict], offset: float) -> float:
    """Where the schedule has the vehicle `offset` s after the day's start.

    2.25 is a quarter of the way from the stop at index 2 to the next one.
    """
    position = 0.0
    left: tuple[int, int] | None = None
    for i, stop in enumerate(stops):
        arrival, departure = scheduled_arrival(stop), scheduled_departure(stop)
        if arrival is None or departure is None:
            continue
        if offset < arrival:
            if left is None:
                return 0.0
            behind, since = left
            if offset <= since:
                return float(behind)
            return behind + (offset - since) / (arrival - since) * (i - behind)
        position, left = float(i), (i, departure)
    return position


def metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular distance in metres, fine at stop-to-stop scale."""
    cos_lat = math.cos(math.radians((lat1 + lat2) / 2))
    dx = math.radians(lon2 - lon1) * cos_lat
    dy = math.radians(lat2 - lat1)
    return math.hypot(dx, dy) * EARTH_RADIUS


def _bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compass bearing in degrees from point 1 to point 2."""
    cos_lat = math.cos(math.radians((lat1 + lat2) / 2))
    dx = math.radians(lon2 - lon1) * cos_lat
    dy = math.radians(lat2 - lat1)
    return math.degrees(math.atan2(dx, dy)) % 360


def has_departed(
    lat: float,
    lon: float,
    origin: dict,
    next_stop: dict,
    bearing: float | None = None,
    speed: float | None = None,
    *,
    depart_dist: float = DEPART_DIST,
    depart_dist_moving: float = DEPART_DIST_MOVING,
    moving_speed: float = MOVING_SPEED,
    heading_tolerance: float = HEADING_TOLERANCE,
) -> bool:
    """Whether a fix on the first segment has really left the origin.

    The vehicle must be far enough from the origin and have closed that much of
    the straight-line distance to the next stop, so circling a lot or parking
    beside the stop does not count. A short first segment lowers the bar to half
    its length. A speed and bearing pointing at the next stop lower it further.
    """
    o_lat, o_lon = origin["stop_lat"], origin["stop_lon"]
    n_lat, n_lon = next_stop["stop_lat"], next_stop["stop_lon"]
    leg = metres(o_lat, o_lon, n_lat, n_lon)
    away = metres(lat, lon, o_lat, o_lon)
    progress = leg - metres(lat, lon, n_lat, n_lon)

    need = min(depart_dist, leg / 2)
    if bearing is not None and speed is not None and speed >= moving_speed:
        off = abs((bearing - _bearing(o_lat, o_lon, n_lat, n_lon) + 180) % 360 - 180)
        if off <= heading_tolerance:
            need = min(depart_dist_moving, need)
    return away >= need and progress >= need


def _finishing_loop(seconds_since_midnight: float, stops: list[dict]) -> bool:
    """Whether a trip that ends at its origin is past its scheduled midpoint.

    Near the origin such a vehicle is more likely arriving than waiting to leave.
    """
    first, last = stops[0], stops[-1]
    if (
        metres(first["stop_lat"], first["stop_lon"], last["stop_lat"], last["stop_lon"])
        > DEPART_DIST
    ):
        return False
    start = first.get("departure_time") or first.get("arrival_time")
    end = last.get("arrival_time") or last.get("departure_time")
    if start is None or end is None:
        return False
    midpoint = (parse_gtfs_time(start) + parse_gtfs_time(end)) / 2
    return seconds_since_midnight > midpoint


class TripProgress(NamedTuple):
    """Where a fix puts the vehicle on its trip.

    delay: seconds versus schedule (positive = late, negative = early).
    next_index: index into `stops` of the stop the vehicle is heading for.
    stops: the trip's stops, sorted by stop_sequence.
    """

    delay: int
    next_index: int
    stops: list[dict]


def compute_progress(
    lat: float,
    lon: float,
    seconds_since_midnight: float,
    trip_stops: list[dict],
    bearing: float | None = None,
    speed: float | None = None,
    *,
    depart_dist: float = DEPART_DIST,
    depart_dist_moving: float = DEPART_DIST_MOVING,
    moving_speed: float = MOVING_SPEED,
    heading_tolerance: float = HEADING_TOLERANCE,
    max_early: float | None = None,
    max_late: float | None = None,
) -> TripProgress | None:
    """Project a fix onto the trip's stop polyline and measure it against the schedule.

    A fix on the first segment that has not left the origin (`has_departed`) is
    held there: the next stop is the origin and the delay is how far past its
    scheduled departure the vehicle still sits, never negative.

    trip_stops: list of dicts with keys stop_sequence (int), stop_lat (float),
    stop_lon (float), arrival_time (str | None), departure_time (str | None).
    Does not need to be pre-sorted.

    seconds_since_midnight: the fix's offset from the service day's start
    (see `service_day_base`), so it may legitimately exceed 86400.

    bearing (degrees) and speed (metres/second) are optional and only shorten the
    distance needed to count as departed. The thresholds up to heading_tolerance
    are passed to `has_departed`.

    max_early, max_late: seconds off schedule the vehicle can be at most. The fix is
    then placed on the nearest point of that stretch only, which tells apart the
    passes of a loop or an out-and-back trip. None is no limit.

    Returns None if there is insufficient data to compute a result.
    """
    stops = sorted(trip_stops, key=_SEQUENCE)
    if len(stops) < 2:
        return None

    stop_lats = [s.get("stop_lat") for s in stops]
    stop_lons = [s.get("stop_lon") for s in stops]
    if None in stop_lats or None in stop_lons:
        return None

    lo, hi = 0.0, math.inf
    if max_late is not None:
        lo = scheduled_position(stops, seconds_since_midnight - max_late)
    if max_early is not None:
        hi = scheduled_position(stops, seconds_since_midnight + max_early)
    seg_idx, t = find_segment_and_ratio(lat, lon, stop_lats, stop_lons, lo, hi)

    stop_behind = stops[seg_idx]
    stop_ahead = stops[seg_idx + 1]

    time_behind_str = stop_behind.get("departure_time") or stop_behind.get(
        "arrival_time"
    )
    time_ahead_str = stop_ahead.get("arrival_time") or stop_ahead.get("departure_time")
    if time_behind_str is None or time_ahead_str is None:
        return None

    if (
        seg_idx == 0
        and not _finishing_loop(seconds_since_midnight, stops)
        and (
            hi == 0
            or not has_departed(
                lat,
                lon,
                stop_behind,
                stop_ahead,
                bearing,
                speed,
                depart_dist=depart_dist,
                depart_dist_moving=depart_dist_moving,
                moving_speed=moving_speed,
                heading_tolerance=heading_tolerance,
            )
        )
    ):
        late = seconds_since_midnight - parse_gtfs_time(time_behind_str)
        return TripProgress(delay=max(0, round(late)), next_index=0, stops=stops)

    scheduled = parse_gtfs_time(time_behind_str) + t * (
        parse_gtfs_time(time_ahead_str) - parse_gtfs_time(time_behind_str)
    )

    return TripProgress(
        delay=round(seconds_since_midnight - scheduled),
        next_index=seg_idx + 1,
        stops=stops,
    )


def build_stop_time_updates(
    stops: list[dict],
    next_index: int,
    base_epoch: int,
    delay: int,
    *,
    floor_early: bool = True,
    not_before: int | None = None,
) -> list[dict]:
    """Predictions for every stop from `next_index` onward.

    Stops already passed get no entry. GTFS-RT consumers read a StopTimeUpdate as
    a prediction, and there is nothing left to predict about a stop behind us.

    The vehicle is assumed to hold its current lateness for the rest of the trip:
    every downstream stop is scheduled-plus-`delay`. Without dwell or running-time
    estimates that constant-delay model is the only honest one available, and it
    is what makes the prediction *timed*. A delay alone gives a consumer no way
    to order the trip's stops, which is exactly why these updates were unusable
    before.

    An early vehicle keeps its earliness only for its arrival at the next stop.
    It is assumed to hold there, so that stop's departure and every later stop
    use the delay floored at 0. With `floor_early=False` the earliness carries
    through the whole trip like lateness does.

    not_before: epoch no prediction may precede, for a delay that was measured
    earlier than the vehicle's last known position.

    Field names match rt-api's ingest/serving contract (`_fill_stop_time_update`).
    """
    held = max(0, delay) if floor_early else delay
    updates: list[dict] = []
    for i, stop in enumerate(stops[next_index:]):
        arrival = scheduled_arrival(stop)
        departure = scheduled_departure(stop)
        if arrival is None or departure is None:
            continue
        arrival_delay = delay if i == 0 else held
        departure_delay = held
        if not_before is not None:
            earliest = not_before - base_epoch
            arrival_delay = max(arrival_delay, earliest - arrival)
            departure_delay = max(departure_delay, earliest - departure)

        update: dict = {"stop_sequence": stop["stop_sequence"]}
        if stop.get("stop_id") is not None:
            update["stop_id"] = stop["stop_id"]
        update["arrival_time"] = base_epoch + arrival + arrival_delay
        update["arrival_delay"] = arrival_delay
        update["departure_time"] = base_epoch + departure + departure_delay
        update["departure_delay"] = departure_delay
        updates.append(update)
    return updates
