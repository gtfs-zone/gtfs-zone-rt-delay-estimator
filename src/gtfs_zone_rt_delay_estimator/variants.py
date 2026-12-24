"""Variants: a method at given params, under an id of its own.

A method is code, a variant is what runs, and a producer is the name on a
prediction row. A file lists variants like this (YAML or JSON):

    variants:
      - id: example-slow
        method: example
        params: {half_life: 1800}
        feeds: [suntran]
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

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


def params_hash(params: PredictorParams) -> str:
    """First 8 hex chars of the sha256 of the params' canonical JSON.

    Params that are None are left out, so a method can gain an optional param
    without changing the hash of every variant that does not use it.
    """
    canonical = json.dumps(
        params.model_dump(mode="json", exclude_none=True), sort_keys=True
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Variant:
    """A method instance with validated params, ready to call."""

    id: str
    method: Method
    params: PredictorParams

    @property
    def meta(self) -> MethodMeta:
        return self.method.meta

    @property
    def producer(self) -> str:
        """The `producer` value of this variant's published predictions."""
        return PRODUCER_PREFIX + self.id

    @cached_property
    def params_hash(self) -> str:
        return params_hash(self.params)

    @classmethod
    def build(
        cls,
        method: str,
        params: dict[str, Any] | None = None,
        id: str | None = None,
    ) -> "Variant":
        """A fresh instance of `method`, or `VariantError`.

        id: the method's own id by default, plus the params hash when the params
        are not the defaults.
        """
        method_cls = METHODS.get(method)
        if method_cls is None:
            known = ", ".join(sorted(METHODS))
            raise VariantError(f"unknown method {method!r} (known: {known})")
        try:
            checked = method_cls.Params(**(params or {}))
        except ValidationError as e:
            raise VariantError(f"bad params for {method!r}: {e}") from e
        if id is None:
            default = checked == method_cls.Params()
            id = method if default else f"{method}-{params_hash(checked)}"
        return cls(id, method_cls(), checked)


class VariantSpec(BaseModel):
    """One entry of a variants file. No `feeds` means every feed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=ID_PATTERN)
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
    feeds: tuple[str, ...] | None = None

    def build(self) -> Variant:
        return Variant.build(self.method, self.params, self.id)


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
