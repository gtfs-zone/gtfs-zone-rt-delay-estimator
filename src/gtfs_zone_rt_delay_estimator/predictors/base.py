"""The interface every prediction method implements.

A method sees only a `Context`, never the database or Redis, so the live worker
and the offline replay run the same code on the same inputs. It lives in one
module of this package, which the registry finds by itself:

    @method
    class Example:
        '''One module, `example.py`, holds one method, id `example`.'''

        meta = MethodMeta(id="example", version=1, name=..., ...)
        Params = ExampleParams

        def predict(self, ctx: Context, params: ExampleParams) -> Prediction | None:
            ...
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Protocol

from pydantic import BaseModel, ConfigDict, Field

from gtfs_zone_rt_delay_estimator.segments import History, Recent

LANGUAGES = ("en", "fr", "de")
ID_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"

# One string per language in LANGUAGES.
Text = dict[str, str]


def _check_text(what: str, text: Text) -> None:
    if set(text) != set(LANGUAGES) or not all(v.strip() for v in text.values()):
        raise ValueError(f"{what} needs text in {', '.join(LANGUAGES)}")


class Need(StrEnum):
    """What a method is given beyond its trip's schedule, which all methods get.

    A method that needs FIXES runs on every fix. One that does not runs once per
    trip, before the trip starts (`engine.SCHEDULE_LEAD`).
    """

    SCHEDULE = "schedule"
    FIXES = "fixes"
    RECENT = "recent"
    HISTORY = "history"


@dataclass(frozen=True)
class Credit:
    """Where a method's idea comes from."""

    project: str
    authors: str
    license: str
    url: str
    idea: str


def own_credit(idea: str) -> Credit:
    """The credit of a method that originates in this project."""
    return Credit(
        project="gtfs.zone",
        authors="Max Katz-Christy and gtfs.zone contributors",
        license="AGPL-3.0-or-later",
        url="https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator",
        idea=idea,
    )


@dataclass(frozen=True)
class MethodMeta:
    """How a method describes itself. Published in `methods.json`.

    version: raised whenever the method's output changes for the same input.
    """

    id: str
    version: int
    name: Text
    summary: Text
    needs: frozenset[Need]
    credits: tuple[Credit, ...]

    def __post_init__(self) -> None:
        if not re.match(ID_PATTERN, self.id):
            raise ValueError(f"method id {self.id!r} does not match {ID_PATTERN}")
        _check_text(f"{self.id}: name", self.name)
        _check_text(f"{self.id}: summary", self.summary)
        if not self.credits:
            raise ValueError(f"{self.id}: credits are missing")
        if not self.needs & {Need.SCHEDULE, Need.FIXES}:
            raise ValueError(f"{self.id}: needs must include schedule or fixes")
        if Need.RECENT in self.needs and Need.FIXES not in self.needs:
            raise ValueError(f"{self.id}: recent is only known while a trip has fixes")


class PredictorParams(BaseModel):
    """Base for a method's params: unknown keys are rejected, instances are frozen.

    Declare each field with `param`, so it can explain itself.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


def param(
    default: Any,  # noqa: ANN401
    unit: str | None = None,
    *,
    ge: float | None = None,
    gt: float | None = None,
    le: float | None = None,
    lt: float | None = None,
    **text: str,
) -> Any:  # noqa: ANN401
    """A params field with its description in every language, unit and bounds."""
    _check_text("param", text)
    return Field(
        default,
        ge=ge,
        gt=gt,
        le=le,
        lt=lt,
        json_schema_extra={"text": dict(text), "unit": unit},
    )


@dataclass(frozen=True, slots=True)
class Fix:
    """One vehicle position. bearing is in degrees, speed in metres/second."""

    timestamp: int
    lat: float
    lon: float
    bearing: float | None = None
    speed: float | None = None


@dataclass(frozen=True, slots=True)
class Context:
    """Everything a method may use for one prediction. All of it is known at `now`.

    now: epoch of the prediction. The fix's own time, when there is one.
    run: identifies this trip run in `recent`; it means nothing elsewhere.
    base_epoch: the service day's start, which schedule times count from.
    stops: the trip's stop_times dicts with stop_lat/stop_lon, sorted by
    stop_sequence. Shared between calls, never to be modified.

    The rest is None unless the method declares the need:

    fix, earlier: the latest fix, and those before it, oldest first (FIXES).
    recent: what the fleet did earlier on this service day (RECENT).
    history: earlier service days (HISTORY). Empty when none was supplied.
    """

    now: int
    run: int
    trip_id: str
    base_epoch: int
    stops: list[dict]
    fix: Fix | None = None
    earlier: tuple[Fix, ...] = ()
    recent: Recent | None = None
    history: History | None = None


@dataclass(frozen=True, slots=True)
class Prediction:
    """Per-stop predictions in rt-api's ingest field names.

    delay and stop_sequence are advisory copies of the head of the list.
    """

    stop_time_updates: list[dict]
    delay: int
    stop_sequence: int


class Method(Protocol):
    """A prediction method.

    One instance serves one variant and may be called for any trip in any order.
    Its output must depend only on the arguments: to avoid repeating work, keep
    results with the data they come from (`Recent.memo`, `History.memo`).
    """

    meta: ClassVar[MethodMeta]
    Params: ClassVar[type[PredictorParams]]

    def predict(self, ctx: Context, params: Any) -> Prediction | None: ...  # noqa: ANN401


REGISTERED: list[type[Method]] = []


def method[C: type](cls: C) -> C:
    """Registers a method class. The registry imports every module here to run it."""
    if not isinstance(getattr(cls, "meta", None), MethodMeta):
        raise TypeError(f"{cls.__name__}: meta is missing")
    for name, field in cls.Params.model_fields.items():
        extra = field.json_schema_extra
        if not isinstance(extra, dict) or "text" not in extra:
            raise TypeError(f"{cls.__name__}: declare {name!r} with param()")
    REGISTERED.append(cls)
    return cls
