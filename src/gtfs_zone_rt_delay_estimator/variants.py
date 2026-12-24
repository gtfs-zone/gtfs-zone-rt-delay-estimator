"""Variants: a method at given params, under an id of its own.

A method is code, a variant is what runs.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from pydantic import ValidationError

from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import (
    Method,
    MethodMeta,
    PredictorParams,
)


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
