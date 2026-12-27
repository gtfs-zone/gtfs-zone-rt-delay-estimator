"""Prediction curves: a correction that depends on how far ahead a prediction is.

A curve is fitted on a variant's past errors in rt-accuracy and exported from
there. `docs/curve.md` describes the document.
"""

from bisect import bisect_right
from dataclasses import replace
from datetime import date
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
)

from gtfs_zone_rt_delay_estimator.predictors.base import ID_PATTERN, Prediction


def _check_points(points: "Points") -> "Points":
    for ahead, shift in points:
        if ahead < 0:
            raise ValueError(f"[{ahead}, {shift}]: seconds ahead cannot be negative")
        if ahead + shift < 0:
            raise ValueError(f"[{ahead}, {shift}]: moves a prediction into the past")
    for (a, by_a), (b, by_b) in pairwise(points):
        if b <= a:
            raise ValueError(f"seconds ahead must increase, but {b} follows {a}")
        if b + by_b < a + by_a:
            raise ValueError(
                f"[{b}, {by_b}] would put a later stop before one at [{a}, {by_a}]"
            )
    return points


# (seconds ahead, seconds to add), in order.
Points = tuple[tuple[int, int], ...]
CheckedPoints = Annotated[
    tuple[tuple[StrictInt, StrictInt], ...],
    Field(
        min_length=1,
        max_length=64,
        description="[seconds ahead, seconds to add]. Seconds ahead increase, and "
        "their sum with the seconds to add is never negative and never decreases.",
    ),
    AfterValidator(_check_points),
]


def optional(description: str | None = None, alias: str | None = None) -> Any:  # noqa: ANN401
    """A field that is left out of the document when it is not set."""
    return Field(
        default=None,
        exclude_if=lambda v: v is None,
        description=description,
        alias=alias,
    )


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)


class Fitted(_Model):
    """What a curve was fitted on. Information only."""

    from_: date | None = optional(alias="from")
    to: date | None = optional()
    days: int | None = optional()
    samples: int | None = optional()
    near_quantile: float | None = optional()
    far_quantile: float | None = optional()


class RouteCurve(_Model):
    """A route's own curve. All but `points` is information only."""

    points: CheckedPoints
    days: int | None = optional()
    samples: int | None = optional()
    near_quantile: float | None = optional()
    far_quantile: float | None = optional()


class Curve(_Model):
    """A prediction curve, for one feed and one method at given params."""

    schema_version: Literal[1]
    feed: str = Field(min_length=1, description="The feed's name in rt-archive.")
    method: Annotated[str, StringConstraints(pattern=ID_PATTERN)]
    method_version: StrictInt = Field(ge=1)
    params_hash: str = Field(
        pattern="^[0-9a-f]{8}$",
        description="That of the method's params without a curve.",
    )
    params: dict[str, Any] | None = optional("Information only.")
    fitted: Fitted | None = optional()
    points: CheckedPoints
    routes: dict[str, RouteCurve] | None = optional(
        "Curves by route_id, which replace the feed's on their route."
    )

    def shifts(self) -> dict[str, Any]:
        """The part that changes predictions, for hashing."""
        routes = {r: c.points for r, c in (self.routes or {}).items()}
        return {"points": self.points, "routes": routes}

    def points_for(self, route_id: str | None) -> Points:
        if self.routes is None or route_id not in self.routes:
            return self.points
        return self.routes[route_id].points


def shift_time(points: Points, t: int, now: int) -> int:
    """Where a curve moves the time `t`, predicted at `now`."""
    ahead = t - now
    if ahead <= 0:
        return t
    i = bisect_right(points, ahead, key=lambda p: p[0])
    if i in (0, len(points)):
        moved = ahead + points[max(0, i - 1)][1]
    else:
        (a, by_a), (b, by_b) = points[i - 1 : i + 1]
        # floor(x + 0.5) in integers, so no half is lost to rounding errors.
        run = b - a
        moved = ahead + by_a + (2 * (by_b - by_a) * (ahead - a) + run) // (2 * run)
    return now + max(0, moved)


def apply_curve(
    curve: Curve, prediction: Prediction, now: int, route_id: str | None = None
) -> Prediction:
    """`prediction`, made at `now`, with every time in it moved by `curve`.

    Delays move along with their times. A stop without times stays as it is, and
    a route without its own curve uses the feed's.
    """
    points = curve.points_for(route_id)
    updates = []
    for update in prediction.stop_time_updates:
        moved = dict(update)
        for event in ("arrival", "departure"):
            t = update.get(f"{event}_time")
            if t is None:
                continue
            moved[f"{event}_time"] = shift_time(points, t, now)
            if update.get(f"{event}_delay") is not None:
                moved[f"{event}_delay"] += moved[f"{event}_time"] - t
        updates.append(moved)
    delay = prediction.delay
    if updates and updates[0].get("arrival_delay") is not None:
        head = prediction.stop_time_updates[0]
        delay += updates[0]["arrival_delay"] - head["arrival_delay"]
    return replace(prediction, stop_time_updates=updates, delay=delay)
