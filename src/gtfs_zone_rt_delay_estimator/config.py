"""Which prediction method, at which params, each tracker uses.

Read from the YAML file named by `PREDICTORS_CONFIG`:

    default:
      method: gps
    feeds:
      columbia-county:
        method: gps
        params: {depart_dist: 200}
    trackers:
      columbia-county/buswhere:
        method: gps

    history:
      columbia-county:
        archive_feed: columbia-county

`feeds` is keyed by feed name and `trackers` by `<feed name>/<nickname>`,
neither of which is a secret. A tracker entry wins over its feed's, which wins
over `default`.

An entry under `feeds` or `trackers` can have a `curve`, as described in
`docs/curve.md`.

`history` is keyed by feed name too, and says which rt-archive feed holds the
earlier days of a feed whose method learns from them.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gtfs_zone_rt_delay_estimator.curve import Curve
from gtfs_zone_rt_delay_estimator.engine import runs_on_fixes
from gtfs_zone_rt_delay_estimator.history import MIN_BUILD_LAG_DAYS
from gtfs_zone_rt_delay_estimator.predictors.base import ID_PATTERN, Need
from gtfs_zone_rt_delay_estimator.variants import Variant, VariantError

log = logging.getLogger(__name__)

DEFAULT_METHOD = "gps"
DEFAULT_HISTORY_DAYS = 14


class ConfigError(Exception):
    """The predictors config cannot be used as written."""


class MethodChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    method: str
    params: dict[str, Any] = Field(default_factory=dict)
    curve: Curve | None = None


class HistorySource(BaseModel):
    """Where a feed's earlier days are, and how many of them to use.

    build_lag_days: as set for that feed in the archive.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    archive_feed: str = Field(pattern=ID_PATTERN)
    days: int = Field(default=DEFAULT_HISTORY_DAYS, ge=1)
    build_lag_days: int = Field(default=MIN_BUILD_LAG_DAYS, ge=MIN_BUILD_LAG_DAYS)


class PredictorsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    default: MethodChoice = MethodChoice(method=DEFAULT_METHOD)
    feeds: dict[str, MethodChoice] = Field(default_factory=dict)
    trackers: dict[str, MethodChoice] = Field(default_factory=dict)
    history: dict[str, HistorySource] = Field(default_factory=dict)


def _resolve(where: str, choice: MethodChoice) -> Variant:
    try:
        variant = Variant.build(choice.method, choice.params, curve=choice.curve)
    except VariantError as e:
        raise ConfigError(f"{where}: {e}") from e
    # A trip update is stored under the tracker that sent the fix, so there is
    # nowhere to put one for a trip without a vehicle.
    if not runs_on_fixes(variant):
        raise ConfigError(f"{where}: {choice.method!r} does not use vehicle positions")
    return variant


@dataclass(frozen=True)
class Predictors:
    """Every config entry, resolved and validated up front."""

    default: Variant
    feeds: dict[str, Variant]
    trackers: dict[str, Variant]
    history: dict[str, HistorySource] = field(default_factory=dict)

    def feed_needs(self, feed_name: str) -> frozenset[Need]:
        """Everything the method of any tracker of this feed needs."""
        own = [
            v for name, v in self.trackers.items() if name.startswith(f"{feed_name}/")
        ]
        every = (self.feeds.get(feed_name, self.default), *own)
        return frozenset[Need]().union(*(v.meta.needs for v in every))

    def for_tracker(self, feed_name: str | None, nickname: str | None) -> Variant:
        if feed_name is not None:
            tracker = self.trackers.get(f"{feed_name}/{nickname}")
            if tracker is not None:
                return tracker
            feed = self.feeds.get(feed_name)
            if feed is not None:
                return feed
        return self.default


def _check_curve_feeds(config: PredictorsConfig) -> None:
    """A curve is only right for the feed it was fitted on."""
    if config.default.curve is not None:
        raise ConfigError(
            "default: a curve is for one feed, so put it under feeds or trackers"
        )
    named = [(f"feeds.{k}", k, c) for k, c in config.feeds.items()]
    named += [(f"trackers.{k}", k.split("/")[0], c) for k, c in config.trackers.items()]
    for where, feed, choice in named:
        source = config.history.get(feed)
        names = {feed} if source is None else {feed, source.archive_feed}
        if choice.curve is not None and choice.curve.feed not in names:
            raise ConfigError(
                f"{where}: the curve is for feed {choice.curve.feed!r}, "
                f"not {' or '.join(repr(n) for n in sorted(names))}"
            )


def build(config: PredictorsConfig) -> Predictors:
    _check_curve_feeds(config)
    predictors = Predictors(
        default=_resolve("default", config.default),
        feeds={k: _resolve(f"feeds.{k}", v) for k, v in config.feeds.items()},
        trackers={k: _resolve(f"trackers.{k}", v) for k, v in config.trackers.items()},
        history=config.history,
    )
    # A feed on `default` is not known here; the worker warns about those.
    named = [(f"feeds.{k}", k, v) for k, v in predictors.feeds.items()]
    for k, v in predictors.trackers.items():
        named.append((f"trackers.{k}", k.split("/")[0], v))
    for where, feed, variant in named:
        if Need.HISTORY in variant.meta.needs and feed not in config.history:
            raise ConfigError(
                f"{where}: {variant.meta.id!r} learns from earlier days, "
                f"so history.{feed} must say where they are"
            )
    return predictors


def load(path: str | None) -> Predictors:
    """Load and validate the config at `path`.

    No path, or a path that does not exist, gives `DEFAULT_METHOD` at default
    params for every tracker. Anything else wrong raises `ConfigError` naming the file.
    """
    if not path or not Path(path).exists():
        if path:
            log.warning("%s does not exist; using the built-in default", path)
        return build(PredictorsConfig())
    try:
        raw = yaml.safe_load(Path(path).read_text()) or {}
        config = PredictorsConfig.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as e:
        raise ConfigError(f"{path}: {e}") from e
    try:
        return build(config)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from e
