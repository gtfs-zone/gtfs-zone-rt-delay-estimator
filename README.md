# gtfs-zone-rt-delay-estimator

[![CI](https://img.shields.io/github/actions/workflow/status/gtfs-zone/gtfs-zone-rt-delay-estimator/check.yml?branch=main&label=CI)](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator/actions/workflows/check.yml?query=branch%3Amain) [![License: AGPL-3.0-or-later](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](LICENSE.txt) [![Container image](https://img.shields.io/badge/image-ghcr.io-blue?logo=docker&logoColor=white)](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator/pkgs/container/gtfs-zone-rt-delay-estimator)

Tiny async Python worker that turns live vehicle positions into GTFS-RT Trip Updates in Redis.

Part of a larger stack; see [dev-stack](https://github.com/gtfs-zone/gtfs-zone-dev-stack) for the full deployment.

### How it fits together

```
Traccar Client app (phone) ─┐
                            ├─> vehicle:{tracker_id}:* (Redis, DB 1)
rt-pollers ───────────┘        │
   (via rt-api /ingest)            │ watch (poll every POLL_INTERVAL)
                                rt-delay-estimator (this worker)
                                     │ project onto the schedule, predict every stop ahead
                                     └─> trip_update:{trip_id} (300s TTL)
                                              └─> rt-api (serves GTFS-RT)
```

Positions are already in Redis: rt-traccar-receiver writes them for the Traccar path, and rt-api's
`/ingest/position` writes them for rt-pollers. This worker sweeps those `vehicle:*` keys, and for
each new fix it looks up the tracker's feed, loads the trip's scheduled stop times from that feed's
current schedule in PostgreSQL, runs the prediction method configured for the tracker, and writes a
Trip Update to Redis with a 300-second TTL. The default method, `gps`, is described below.

The prediction covers **every stop from the one ahead to the end of the trip**, each with an absolute
epoch arrival/departure time as well as a delay. The vehicle is assumed to hold its current lateness for
the rest of the trip; without dwell or running-time estimates that constant-delay model is the only
honest one available. Lateness carries forward, earliness does not: an early vehicle keeps it only
for its arrival at the next stop and is assumed to hold there, so everything after uses a delay of 0.
A vehicle on the first segment is held at the origin (delay 0 before its scheduled departure, its
lateness after) until it is `DEPART_DIST` (200 m) from the origin and that much closer to the next
stop, so a layover in a terminal lot never reads as an early departure. A position's `speed` and
`bearing`, when present and pointing at the next stop, shorten that distance to `DEPART_DIST_MOVING`
(75 m). The absolute times are the point: a consumer cannot order a trip's stops from
delays alone, so an untimed update says nothing about where the vehicle is, and vehicles from the
Traccar path carry no `current_stop_sequence` or `stop_id` for it to fall back on.

Schedule times are resolved against the **service day**, not the fix's calendar date. GTFS times run
past `24:00:00`, so a 01:00 fix on a trip scheduled 23:00–25:30 belongs to the previous day's run.

The `trip_id` is taken straight from the position record. rt-traccar-receiver resolves it from the schedule
rules and rt-pollers supplies it directly, so this worker never re-resolves it.

**Collision guard:** the worker writes only when the `trip_update:*` slot is empty or already carries
its own `source` stamp. A record from any other producer (rt-pollers's richer per-stop prediction,
built from real observed ETAs rather than propagated schedule delay) is left untouched. Keying off the
`source` stamp rather than the shape of the record means that once a richer producer owns a key, this
worker defers for the record's lifetime instead of flip-flopping with it every poll.

---

## Redis contract

**Reads** `vehicle:{tracker_id}:{trip_slug}` records (written by rt-traccar-receiver / rt-api `/ingest`):

```json
{"tracker_id": "...", "trip_id": "...", "lat": 51.5, "lon": -0.1, "timestamp": 1234567890, "start_date": "20260724"}
```

`tracker_id` is the device's **secret** id; it is never exposed in a feed. rt-api labels vehicles by
the tracker's `nickname`.

**Writes** `trip_update:{trip_id}` (or `trip_update:{trip_id}:{start_date}` when the position carries a
`start_date`, matching rt-api's ingest key scheme):

```json
{
  "trip_id": "...",
  "tracker_id": "...",
  "timestamp": 1234567890,
  "stop_time_updates": [
    {"stop_sequence": 5, "stop_id": "...", "arrival_time": 1234568000, "arrival_delay": 42,
     "departure_time": 1234568060, "departure_delay": 42}
  ],
  "delay": 42,
  "stop_sequence": 5,
  "source": "rt-delay-estimator",
  "method": "gps",
  "params_hash": "1a2b3c4d"
}
```

`stop_time_updates` is the payload, one entry per stop from the one ahead to the end of the trip, with
absolute epoch times. Its field names match rt-api's ingest contract, the same one rt-pollers
writes. Top-level `delay` and `stop_sequence` duplicate the head of that list; they are advisory, kept
so a `redis-cli GET` stays readable, and rt-api reads the list whenever it is non-empty. `method` and
`params_hash` (the first 8 hex chars of the sha256 of the params' canonical JSON, nulls left out) say which
prediction method produced the record and with which params. A [curve](docs/curve.md) changes the hash too.

`delay` is in seconds (positive = late, negative = early). `tracker_id` is the device's **secret**
credential, held for internal reference only. It is never published. rt-api labels the vehicle in the
public feed by the producer's `vehicle_id` if the position record carried one, else the tracker's
`nickname`.

---

## Environment variables

| Variable | Example | Description |
|---|---|---|
| `REDIS_URL` | `redis://redis:6379/1` | Redis connection URL including DB number |
| `DATABASE_URL` | `postgresql+psycopg2://.../postgres` | PostgreSQL connection URL |
| `POLL_INTERVAL` | `5` | Seconds between sweeps of the `vehicle:*` keyspace (default `5`) |
| `PREDICTORS_CONFIG` | `/config/predictors.yaml` | YAML file choosing the prediction method per feed or tracker (optional) |
| `ARCHIVE_URL` | `https://rt-archive.gtfs.zone` | Where earlier days are read from (this is the default) |
| `HISTORY_CHECK_INTERVAL` | `3600` | Seconds between looks for earlier days that are missing (default `3600`) |

`REDIS_URL` and `DATABASE_URL` are required. The worker exits with `KeyError` if either is missing.

---

## Prediction methods

`PREDICTORS_CONFIG` names a YAML file. Without it, or if the file does not exist, every tracker uses
`gps` at its default params, which is the behavior described above.

```yaml
# Used by every tracker not matched below.
default:
  method: gps
# Keyed by feed name.
feeds:
  columbia-county:
    method: gps
    params: {depart_dist: 200}
# Keyed by "<feed name>/<tracker nickname>". Wins over the feed's entry.
trackers:
  columbia-county/bus-1:
    method: gps
    params: {floor_early: false}
```

Every entry is validated at startup: an unknown method, an unknown param or a bad value logs the
file path and exits non-zero.

A method that does not use vehicle positions is refused here: a trip update is stored under the tracker
that sent the position, so there is nowhere to put one for a trip without a vehicle.

The methods describe themselves. To list them with their params, needs and credits:

```sh
uv run python -m gtfs_zone_rt_delay_estimator.manifest
```

[docs/methods-json.md](docs/methods-json.md) explains that format, and [CREDITS.md](CREDITS.md) lists
where each idea comes from.

### Prediction curves

A curve moves a method's predictions by an amount that depends on how far ahead they are. It is fitted on past
errors in [rt-accuracy](https://accuracy.rt.gtfs.zone) and exported as JSON, which goes under `curve` in an
entry of `feeds` or `trackers`. JSON is valid YAML, so the file can be pasted as it is, starting on the same line
as `curve:`.

```yaml
feeds:
  columbia-county:
    method: segment-history
    params: {floor_early: false, max_early: 600, max_late: 3600}
    curve: {
      "schema_version": 1,
      "feed": "columbia-county",
      "method": "segment-history",
      "method_version": 1,
      "params_hash": "a2780bd9",
      "points": [[0, 0], [300, -83], [900, -137], [1800, 117]]
    }
history:
  columbia-county: {archive_feed: columbia-county}
```

A curve for another feed, method, method version or params is refused. `default` cannot have one, since a curve
is for one feed. The feed may go by its live name or by its `history` entry's `archive_feed`.
[docs/curve.md](docs/curve.md) describes the format.

### Learning from earlier days

A method whose `needs` include `history` learns from the `stop_visits` that
[rt-archive](https://rt-archive.gtfs.zone) publishes. Say which archive feed holds them, by the live feed's
name:

```yaml
feeds:
  columbia-county:
    method: segment-history
history:
  columbia-county:
    archive_feed: columbia-county
    days: 14  # default
    build_lag_days: 1  # default; as in the archive's config for that feed
```

The worker loads those days in the background once the feed sends a position, and looks for new ones every
hour. On service day D it uses the days a replay of D would: `days` of them, up to D - `build_lag_days` - 1.
It logs the days in use. While they load, or if the archive cannot be reached, it goes on with the days it
has, and without any it falls back to the timetable's travel times. When today's days change, all current
positions are predicted again.

`segment-history` remembers nothing between fixes, so a restart costs it only that loading. Methods that need
`recent` start over, and predict from what they see after the restart.

### Adding a method

Add one file to `src/gtfs_zone_rt_delay_estimator/predictors/`, named after the method's id. Nothing else
refers to a method by name, apart from `DEFAULT_METHOD` in `config.py`.

```python
"""What it does, in a line.

Credit: <the project of each entry in credits>.
"""

class ExampleParams(PredictorParams):
    half_life: float = param(1800, unit="s", en="...", fr="...", de="...")


@method
class Example:
    meta: ClassVar[MethodMeta] = MethodMeta(
        id="example",  # so the file is example.py
        version=1,  # raise it when the output changes
        name={"en": "...", "fr": "...", "de": "..."},
        summary={"en": "...", "fr": "...", "de": "..."},
        needs=frozenset({Need.FIXES, Need.RECENT}),
        credits=(Credit(project=..., authors=..., license=..., url=..., idea=...),),
    )
    Params: ClassVar[type[ExampleParams]] = ExampleParams

    def predict(self, ctx: Context, params: ExampleParams) -> Prediction | None: ...
```

- `Context` (`predictors/base.py`) is all a method gets. Every method has the trip's stops; the fix and
  the ones before it, `recent` and `history` are there only if `needs` asks for them.
- `ctx.recent` is what the feed's vehicles did so far on this service day and `ctx.history` is earlier
  days. Both give the runs of a segment (two consecutive stops) with `runs((a, b))` and stays at a stop
  with `dwells(stop_id)`. Use their `memo` for anything worked out from a segment's runs: `predict` is
  called for every fix.
- `locate()` (`predictors/gps.py`) places the fix on the trip, for methods whose params extend `GpsParams`.
- `rollout_from()` (`rollout.py`) then turns seconds per remaining segment into a `Prediction`, and
  `planned_seconds()` is the timetable's answer for a segment nothing else is known about. `trip_math.py`
  has the parts they are made of.
- Return whole seconds, as absolute epochs, for the stops still ahead.

Then run `uv run scripts/write_docs.py`, which updates `CREDITS.md`. The tests in
`tests/test_methods.py` cover the new method by themselves. One of them cuts the input at several times
and checks that no earlier prediction changes, so a method cannot look ahead.

### Checking accuracy offline

`gtfs-zone-rt-replay` runs methods over archived TIDES packages from
[rt-archive](https://rt-archive.gtfs.zone), through the same engine as the live worker, and writes what
they would have predicted live:

```sh
uv run gtfs-zone-rt-replay --feed columbia-county --date 2026-10-12..2026-11-20 \
  --method gps --params '{"depart_dist": 150}' --id gps-150 --out out/
```

`--variants` takes a YAML file with several, and replays them in one pass:

```yaml
variants:
  - id: gps
    method: gps
  - id: gps-150
    method: gps
    params: {depart_dist: 150}
    feeds: [columbia-county]  # every feed if left out
```

An entry can have a [`curve`](docs/curve.md) as well. Its `feeds` must then name the curve's feed alone.

The output is laid out like rt-archive: `tides/<feed>/<date>/predictions/<variant>.csv`, with the
producer `gtfs.zone/<variant>`, and `methods.json` at the top. A method that needs history gets the
`--history-days` service days that were already published when the replayed day began.

To score variants with rt-accuracy's scorer, from a gtfs-zone-rt-accuracy checkout:

```sh
SCORE_OUT=../gtfs-zone-rt-delay-estimator/out SCORE_FEED=columbia-county SCORE_VARIANTS=gps,gps-150 \
  node_modules/.bin/vitest run --globals --silent=false \
  --root ../gtfs-zone-rt-delay-estimator/scripts score_replay
```

It prints MAE, p90 and bias in minutes by horizon and route, head to head with the recorded
producer and rt-accuracy's baselines.

### Using it as a library

The base install has the methods, the engine and the replay, and needs neither Redis nor PostgreSQL. The
live worker needs the `live` extra.

```python
day = FeedDay.load(package_dir, gtfs_zip)
history = load_history(stop_visits_by_date, service_date, day.tz, build_lag_days)
for predictions in replay(day, [Variant.build("gps")], history):
    with path.open("w", newline="") as f:
        write_csv(predictions, f)
write_manifest(manifest_path, variants)
```

`Predictions` holds integer columns; the CSV is one way to write them.

---

## Running

```sh
# Install dependencies (Python 3.13, uv)
uv sync --extra live

# Run locally (requires Redis with vehicle:* keys and PostgreSQL with GTFS data)
REDIS_URL=redis://localhost:6379/1 \
  DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5432/postgres \
  uv run python -m gtfs_zone_rt_delay_estimator.main

# Build and push are CI's job: a v* tag publishes :vX.Y.Z and :latest.
```

---

## Testing

```sh
# Seed a position the worker will pick up (trip_id must have scheduled stop_times)
redis-cli -n 1 SET vehicle:gently-tender-oyster:TRIP1 \
  '{"tracker_id":"gently-tender-oyster","trip_id":"TRIP1","lat":51.5,"lon":-0.1,"timestamp":1784808000}'

# After one poll interval, verify the computed Trip Update
redis-cli -n 1 GET trip_update:TRIP1
```

The schedule math (projection, service-day resolution, prediction building) is pure and unit-tested:

```sh
uv run pytest
```
