# methods.json

What the prediction methods and their variants say about themselves, so that a
reader can list, explain, credit and score them without knowing any by name.
`manifest.py` writes it, from the methods' own `MethodMeta` and params.

- `gtfs-zone-rt-replay` writes one at the top of its `--out` directory, next to
  the `tides/<feed>/<date>/predictions/<variant>.csv` files it describes.
- `python -m gtfs_zone_rt_delay_estimator.manifest` prints one with every method
  at its default params.

[methods.schema.json](methods.schema.json) is the JSON Schema. It is generated
from the code, and a test checks both it and the example below.

## Terms

- A **method** is code. It has an id, a version and params.
- A **variant** is a method at given params, under an id of its own. Variants are
  what runs. One method can have several.
- A **producer** is the name on a prediction row. A variant's is
  `gtfs.zone/<variant id>`, so it never collides with a recorded producer.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | `1` | Raised when a reader of the old version would misread the file. Do not read a version you do not know |
| `generator` | object | `name` and `version` of the package that wrote the file |
| `methods` | object | Methods by id, sorted. Only those that `variants` uses |
| `variants` | array | Variants, sorted by id. Ids are unique |

An id is lower-case letters and digits in groups joined by single hyphens
(`^[a-z0-9]+(-[a-z0-9]+)*$`), so it is safe in a file name or a URL.

A **text** is an object with exactly the keys `en`, `fr` and `de`, all non-empty.

### A method

| Field | Type | Meaning |
|---|---|---|
| `version` | integer, from 1 | Raised when the method's output changes for the same input. Days replayed with different versions are not comparable |
| `name` | text | Short, for a list or a legend |
| `summary` | text | One or two sentences on how it predicts |
| `needs` | array | What it is given besides the timetable, see below |
| `params` | array | Its params in display order, empty if it has none |
| `credits` | array | Where the idea comes from, never empty. Show all of them |

`needs` holds any of these, in this order:

| Value | Meaning |
|---|---|
| `schedule` | The timetable is enough. Without `fixes`, the method runs once per trip, 3 h before it starts, and also covers trips no vehicle reported on |
| `fixes` | The vehicle's positions. The method runs on each one |
| `recent` | What other vehicles did earlier the same service day |
| `history` | Earlier service days. Without any, it still runs but has less to go on |

A **param** has `name`, `type` (`boolean`, `integer`, `number` or `string`),
`default`, `unit` (such as `m`, `m/s`, `s` or `deg`, or null) and `description`
(text). A `default` of null means the param is off unless a variant sets it.

A **credit** has `project`, `authors`, `license`, `url` (https) and `idea`: what
was taken from it, in English. `license` is an SPDX id where there is one.

### A variant

| Field | Type | Meaning |
|---|---|---|
| `id` | id | Also the name of its CSV files |
| `producer` | string | `producer` column of its predictions, `gtfs.zone/<id>` |
| `method` | id | A key of `methods` |
| `params` | object | Value of every param by name, defaults included |
| `params_hash` | string | First 8 hex digits of the SHA-256 of `params` as JSON with sorted keys, leaving out nulls. With a `curve`, that of `{"curve": {"points", "routes"}, "params"}`, where `routes` holds each route's points. Live records carry the same hash |
| `curve` | object | Only on a variant with one: the [prediction curve](curve.md) that moves what the method predicts, as it was configured |

## Example

```json
{
 "schema_version": 1,
 "generator": {"name": "gtfs-zone-rt-delay-estimator", "version": "0.5.0"},
 "methods": {
  "example": {
   "version": 2,
   "name": {"en": "Example", "fr": "Exemple", "de": "Beispiel"},
   "summary": {
    "en": "Lets the current delay fade over time.",
    "fr": "Laisse le retard actuel s'estomper avec le temps.",
    "de": "Lässt die aktuelle Verspätung mit der Zeit abklingen."
   },
   "needs": ["fixes"],
   "params": [
    {
     "name": "half_life",
     "type": "number",
     "default": 1800.0,
     "unit": "s",
     "description": {
      "en": "Time after which half of the delay is left.",
      "fr": "Temps au bout duquel il reste la moitié du retard.",
      "de": "Zeit, nach der die halbe Verspätung übrig ist."
     }
    }
   ],
   "credits": [
    {
     "project": "gtfs.zone",
     "authors": "Max Katz-Christy and gtfs.zone contributors",
     "license": "AGPL-3.0-or-later",
     "url": "https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator",
     "idea": "Delay relaxing toward 0."
    }
   ]
  }
 },
 "variants": [
  {
   "id": "example",
   "producer": "gtfs.zone/example",
   "method": "example",
   "params": {"half_life": 1800.0},
   "params_hash": "f0bebb11"
  },
  {
   "id": "example-fast",
   "producer": "gtfs.zone/example-fast",
   "method": "example",
   "params": {"half_life": 600.0},
   "params_hash": "b7a70972"
  }
 ]
}
```
