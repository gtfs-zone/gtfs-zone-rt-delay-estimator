# AGENTS.md

Async Python worker that turns the `vehicle:*` positions in Redis into GTFS-RT
Trip Updates (`trip_update:*`, also in Redis) for rt-api. A `v*` tag
publishes the image; gtfs-zone-infra pins that tag.

## Architecture

The loop is `run()` in `src/gtfs_zone_rt_delay_estimator/main.py`; the
projection and interpolation math is in `trip_math.py`. The flow, the Redis
contract and the env vars are in [README.md](README.md).

- `predictors/`: one file per method, found by the registry. No other code
  names a method, except `DEFAULT_METHOD` in `config.py`.
- `engine.py`: turns fixes into what a method sees. `main.py` (live) and
  `replay.py` (archived days) both go through its `Fleet`, so change it, not
  one of them.
- `curve.py`: a variant's optional correction by how far ahead a prediction is,
  documented in `docs/curve.md`. `engine._predict` applies it, so methods never
  see it.
- `stop_events.py`: finds stop arrivals and departures from the fixes alone.
  For the day being replayed, only the scheduled times of `stop_visits` reach a
  method, never the actual ones. They replace the GTFS times of trips the archive
  corrected; the live worker has no such correction.
- `history.py`, `segments.py`: travel times of earlier days and of today.
  `live_history.py` loads the earlier days for the live worker, which must pick
  the same days as a replay.
- `manifest.py`: `methods.json`, documented in `docs/methods-json.md`. After
  changing it or a method's credits, run `uv run scripts/write_docs.py`.
- Only `main.py` may import Redis, SQLAlchemy or the ORM models: they are in the
  `live` extra, and rt-archive installs without it.

Rules for the live worker:

- Position records already carry a resolved `trip_id`. Do not re-resolve it.
- A trip's service day is the record's `start_date`, or comes from
  `service_day_base()` without one, never the fix's own calendar date: GTFS times
  run past `24:00:00`.
- Every prediction carries an **absolute epoch** arrival/departure alongside the
  delay. Traccar vehicles have no `stop_id`, so consumers place them from the
  soonest future prediction time; a delay alone leaves them unplaceable.
- `gps` propagates the delay as a constant for the rest of the trip, floored at 0
  after the next arrival (vehicles hold rather than run early), and a vehicle
  is held at the origin until `has_departed()`.
- `_should_write` only overwrites an empty slot or one carrying our own
  `source` stamp, so a richer producer (rt-pollers) is never clobbered.
- `tracker_id` is the tracker's **secret** id; never write it into a feed.

## Conventions

- **Commits**: Conventional Commits, enforced by the `commit-msg` hook. Setup,
  release and `gtfs-zone-db-models` changes are in [CONTRIBUTING.md](CONTRIBUTING.md).
- **Logging**: module loggers are named `log`, never `logger`.
- **Plans**: write plans to `CURRENT_PLAN.md` at the repo root as a
  checklist (`- [ ]`), ticked off as work lands. It is neither tracked nor
  gitignored: never stage or commit it.
