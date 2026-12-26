# Prediction curve

A correction to a method's predictions that depends on how far ahead they are.
[rt-accuracy](https://accuracy.rt.gtfs.zone) fits it on past errors and exports
it as JSON. It goes under `curve` in `predictors.yaml` (live) or in a variants
file (replay), pasted as it is right after `curve:`, and [methods.json](methods-json.md) publishes it with its variant.
`curve.py` checks and applies it.

```json
{
 "schema_version": 1,
 "feed": "columbia-county",
 "method": "segment-history",
 "method_version": 1,
 "params_hash": "a2780bd9",
 "params": {"floor_early": false, "max_early": 600, "max_late": 3600},
 "fitted": {
  "from": "2026-10-13",
  "to": "2026-12-09",
  "days": 44,
  "samples": 123456,
  "near_quantile": 0.15,
  "far_quantile": 0.5
 },
 "points": [[0, 0], [300, -83], [900, -137], [1800, 117]],
 "routes": {
  "Shopping": {
   "points": [[0, 0], [600, -137]],
   "days": 44,
   "samples": 1234,
   "near_quantile": 0.2
  }
 }
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | `1` | Any other version is refused |
| `feed` | string | The feed it was fitted on, by its rt-archive name |
| `method`, `method_version`, `params_hash` | | What it was fitted on. The hash is that of the params **without** a curve |
| `params`, `fitted` | object | Optional, information only |
| `points` | array | `[seconds ahead, seconds to add]`, whole numbers |
| `routes` | object | Optional. By `route_id`, a curve that replaces the feed's on that route. All but its `points` is optional information |

Unknown fields are refused. So is a curve for another feed, method, method version
or params: its errors would not be the ones being corrected. As a curve changes the
`params_hash` of its variant, this also refuses one fitted on predictions that
already had a curve.

## Points

Each list has 1 to 64 points. Seconds ahead start at 0 or later and increase from
point to point. Seconds ahead plus seconds to add is never negative and never
decreases, which keeps stops in order.

## Applying

For a time `t` predicted at `now`, with `ahead = t - now`:

- If `ahead <= 0`, `t` stays.
- Otherwise `shift` is linear between points, and constant before the first and
  after the last. The new time is `now + floor(max(0, ahead + shift) + 0.5)`.

Arrivals and departures both move, and their delays with them. A stop without times
stays as it is. A trip whose route is unknown or not in `routes` uses the feed's
points.

With the points `[[60, -10], [300, -80], [900, -140], [1800, 120]]` and `now` 1000:

| `t` | 990 | 1000 | 1005 | 1030 | 1060 | 1180 | 1300 | 1600 | 1900 | 2350 | 2800 | 4600 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| new | 990 | 1000 | 1000 | 1020 | 1050 | 1135 | 1220 | 1490 | 1760 | 2340 | 2920 | 4720 |

`now` is when the prediction is made: the time of the fix, or 3 h before the trip
for a method that needs none. Between two fixes the published time does not move. At
the next fix it is worked out again, so it can change even if the method predicts
the same time as before. A replay therefore has more rows with a curve than without,
since it writes one for every change.
