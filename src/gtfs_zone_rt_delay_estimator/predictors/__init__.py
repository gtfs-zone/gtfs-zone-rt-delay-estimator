"""Registry of prediction methods, by id.

Every module here except `base` holds one method, and is found by listing the
package: adding a method is adding a file.
"""

import importlib
import pkgutil

from gtfs_zone_rt_delay_estimator.predictors.base import REGISTERED, Method


def _discover() -> dict[str, type[Method]]:
    found: dict[str, type[Method]] = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name == "base":
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        methods = [m for m in REGISTERED if m.__module__ == module.__name__]
        if len(methods) != 1:
            raise TypeError(f"{module.__name__} must define exactly one method")
        method_id = methods[0].meta.id
        if method_id.replace("-", "_") != info.name:
            raise TypeError(f"method {method_id!r} cannot live in {module.__name__}")
        found[method_id] = methods[0]
    return found


METHODS: dict[str, type[Method]] = _discover()
