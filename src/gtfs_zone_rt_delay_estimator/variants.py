"""Variants: a method at given params, under an id of its own.

A method is code, a variant is what runs, and a producer is the name on a
prediction row. A file lists variants like this (YAML or JSON):

    variants:
      - id: example-slow
        method: example
        params: {half_life: 1800}
        feeds: [suntran]

An entry can have a `curve` too, as described in `docs/curve.md`.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gtfs_zone_rt_delay_estimator.curve import Curve
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import (
    ID_PATTERN,
    Method,
    MethodMeta,
    PredictorParams,
)

PRODUCER_PREFIX = "gtfs.zone/"


class VariantError(Exception):
    """A variant cannot be used as written."""


def params_hash(params: PredictorParams, curve: Curve | None = None) -> str:
    """First 8 hex chars of the sha256 of the params' canonical JSON.

    With a curve, of an object with these `params` and the `points` and `routes`
    of the `curve`.

    Params that are None are left out, so a method can gain an optional param
    without changing the hash of every variant that does not use it.
    """
    hashed = params.model_dump(mode="json", exclude_none=True)
    if curve is not None:
        hashed = {"params": hashed, "curve": curve.shifts()}
    canonical = json.dumps(hashed, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Variant:
    """A method instance with validated params, ready to call.

    curve: moves what the method predicts. The engine applies it.
    """

    id: str
    method: Method
    params: PredictorParams
    curve: Curve | None = None

    @property
    def meta(self) -> MethodMeta:
        return self.method.meta

    @property
    def producer(self) -> str:
        """The `producer` value of this variant's published predictions."""
        return PRODUCER_PREFIX + self.id

    @cached_property
    def params_hash(self) -> str:
        return params_hash(self.params, self.curve)

    @property
    def uses_route(self) -> bool:
        """Whether its predictions depend on the trip's route."""
        return self.curve is not None and bool(self.curve.routes)

    @classmethod
    def build(
        cls,
        method: str,
        params: dict[str, Any] | None = None,
        id: str | None = None,
        curve: Curve | None = None,
    ) -> "Variant":
        """A fresh instance of `method`, or `VariantError`.

        id: the method's own id by default, plus the params hash when the params
        are not the defaults or there is a curve.
        curve: must be fitted on this method, version and params. Which feed it
        is for is up to the caller to check.
        """
        method_cls = METHODS.get(method)
        if method_cls is None:
            known = ", ".join(sorted(METHODS))
            raise VariantError(f"unknown method {method!r} (known: {known})")
        try:
            checked = method_cls.Params(**(params or {}))
        except ValidationError as e:
            raise VariantError(f"bad params for {method!r}: {e}") from e
        if curve is not None:
            _check_fits(curve, method_cls.meta, checked)
        if id is None:
            default = curve is None and checked == method_cls.Params()
            id = method if default else f"{method}-{params_hash(checked, curve)}"
        return cls(id, method_cls(), checked, curve)


def _check_fits(curve: Curve, meta: MethodMeta, params: PredictorParams) -> None:
    """`VariantError` unless `curve` was fitted on this method at these params."""
    for what, theirs, ours in (
        ("method", curve.method, meta.id),
        ("method_version", curve.method_version, meta.version),
        ("params_hash", curve.params_hash, params_hash(params)),
    ):
        if theirs != ours:
            raise VariantError(
                f"the curve was fitted on {what} {theirs!r}, but this is {ours!r}"
            )


class VariantSpec(BaseModel):
    """One entry of a variants file. No `feeds` means every feed.

    A curve is for one feed, so `feeds` must then name that feed alone.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=ID_PATTERN)
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
    feeds: tuple[str, ...] | None = None
    curve: Curve | None = None

    def build(self) -> Variant:
        if self.curve is not None and self.feeds != (self.curve.feed,):
            raise VariantError(
                f"the curve is for {self.curve.feed!r}, so feeds must be "
                f"[{self.curve.feed}]"
            )
        return Variant.build(self.method, self.params, self.id, self.curve)


class _VariantsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variants: list[VariantSpec]


def load_variants(path: Path) -> list[VariantSpec]:
    """The variants a file lists, all checked, or `VariantError` naming the file."""
    try:
        raw = yaml.safe_load(path.read_text())
        specs = _VariantsFile.model_validate(raw).variants
    except (OSError, yaml.YAMLError, ValidationError) as e:
        raise VariantError(f"{path}: {e}") from e
    ids = [s.id for s in specs]
    for spec in specs:
        if ids.count(spec.id) > 1:
            raise VariantError(f"{path}: {spec.id!r} is listed twice")
        try:
            spec.build()
        except VariantError as e:
            raise VariantError(f"{path}: {spec.id}: {e}") from e
    return specs
