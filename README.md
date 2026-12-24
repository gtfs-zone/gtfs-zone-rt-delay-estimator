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
`params_hash` (the first 8 hex chars of the sha256 of the params' canonical JSON) say which
prediction method produced the record and with which params.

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

| Method | Params (default) |
|---|---|
| `gps` | `depart_dist` (200), `depart_dist_moving` (75), `moving_speed` (2.0 m/s), `heading_tolerance` (45 degrees), `floor_early` (true) |

### Adding a method

1. Add a module under `src/gtfs_zone_rt_delay_estimator/predictors/` with a `PredictorParams`
   subclass and a class with `name`, `Params` and `predict(inp, params)`. A method gets everything
   through `PredictorInput` (the fix, the trip's stops, the service day base, recent fixes on the
   trip) and must not touch the database or Redis.
2. Register it in `PREDICTORS` in `predictors/__init__.py`.
3. Check its accuracy offline with `scripts/replay_tides.py` before selecting it in the config.

### Checking accuracy offline

`scripts/replay_tides.py` runs a method over archived TIDES packages from
[rt-archive](https://rt-archive.gtfs.zone) and writes packages whose `stop_time_predictions` are what
the method would have predicted live (producer `estimator-<method>`, params and `params_hash` in
`datapackage.json`):

```sh
uv run scripts/replay_tides.py --feed columbia-county --date 2026-10-12..2026-11-20 \
  --method gps --params '{"depart_dist": 150}' --out out/
```

Upload a replayed package with its GTFS zip at accuracy.rt.gtfs.zone, or score the recorded and
replayed packages together with rt-accuracy's scorer from a gtfs-zone-rt-accuracy checkout:

```sh
SCORE_OUT=../gtfs-zone-rt-delay-estimator/out SCORE_FEED=columbia-county SCORE_PRODUCER=estimator-gps \
  node_modules/.bin/vitest run --globals --silent=false \
  --root ../gtfs-zone-rt-delay-estimator/scripts score_replay
```

It prints MAE, p90 and bias in minutes by horizon and route, head to head with the recorded
producer and rt-accuracy's baselines.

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
