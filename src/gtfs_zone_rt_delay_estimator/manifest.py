"""`methods.json`: what the methods and variants say about themselves.

`docs/methods-json.md` describes the file for its readers. Print the manifest of
every method at its default params with

    python -m gtfs_zone_rt_delay_estimator.manifest
"""

import json
from collections.abc import Iterable
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from gtfs_zone_rt_delay_estimator.curve import Curve, optional
from gtfs_zone_rt_delay_estimator.predictors import METHODS
from gtfs_zone_rt_delay_estimator.predictors.base import (
    ID_PATTERN,
    Method,
    Need,
)
from gtfs_zone_rt_delay_estimator.variants import PRODUCER_PREFIX, Variant

PACKAGE = "gtfs-zone-rt-delay-estimator"
SCHEMA_VERSION = 1

Id = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
ParamValue = bool | int | float | str | None


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Text(_Model):
    """The same text in each language of the app."""

    en: str
    fr: str
    de: str


class Generator(_Model):
    name: str
    version: str


class CreditEntry(_Model):
    """Where a method's idea comes from."""

    project: str
    authors: str
    license: str
    url: str
    idea: str = Field(description="What was taken from it, in English.")


class ParamEntry(_Model):
    name: str
    type: Literal["boolean", "integer", "number", "string"]
    default: ParamValue = Field(description="null for a param that is off.")
    unit: str | None = Field(description="Such as m, m/s, s or deg.")
    description: Text


class MethodEntry(_Model):
    version: int = Field(
        ge=1, description="Raised when the output changes for the same input."
    )
    name: Text
    summary: Text
    needs: list[Need]
    params: list[ParamEntry]
    credits: list[CreditEntry] = Field(min_length=1)


class VariantEntry(_Model):
    id: Id
    producer: str = Field(
        pattern=f"^{PRODUCER_PREFIX}",
        description="The producer column of its predictions.",
    )
    method: Id = Field(description="A key of `methods`.")
    params: dict[str, ParamValue] = Field(
        description="Every param of the method, defaults included."
    )
    params_hash: str = Field(pattern="^[0-9a-f]{8}$")
    curve: Curve | None = optional(
        "Moves what the method predicts. Left out without one."
    )


class Manifest(_Model):
    """The document. Readers ignore a `schema_version` they do not know."""

    schema_version: Literal[1]
    generator: Generator
    methods: dict[Id, MethodEntry]
    variants: list[VariantEntry]


def _json_type(param: dict) -> str:
    """The JSON type of a param, looking past an optional one's null."""
    types = [p["type"] for p in param.get("anyOf", [param])]
    [found] = [t for t in types if t != "null"]
    return found


def _method_entry(method: type[Method]) -> MethodEntry:
    meta = method.meta
    schema = method.Params.model_json_schema()
    defaults = method.Params().model_dump(mode="json")
    return MethodEntry(
        version=meta.version,
        name=Text(**meta.name),
        summary=Text(**meta.summary),
        needs=[n for n in Need if n in meta.needs],
        params=[
            ParamEntry(
                name=name,
                type=_json_type(p),
                default=defaults[name],
                unit=p["unit"],
                description=Text(**p["text"]),
            )
            for name, p in schema.get("properties", {}).items()
        ],
        credits=[CreditEntry(**asdict(c)) for c in meta.credits],
    )


def build_manifest(variants: Iterable[Variant]) -> Manifest:
    """The manifest of `variants` and the methods they use, sorted by id."""
    variants = sorted(variants, key=lambda v: v.id)
    if len({v.id for v in variants}) != len(variants):
        raise ValueError("two variants share an id")
    used = sorted({v.meta.id for v in variants})
    return Manifest(
        schema_version=SCHEMA_VERSION,
        generator=Generator(name=PACKAGE, version=version(PACKAGE)),
        methods={m: _method_entry(METHODS[m]) for m in used},
        variants=[
            VariantEntry(
                id=v.id,
                producer=v.producer,
                method=v.meta.id,
                params=v.params.model_dump(mode="json"),
                params_hash=v.params_hash,
                curve=v.curve,
            )
            for v in variants
        ],
    )


def dump_manifest(manifest: Manifest) -> str:
    """The exact text of `methods.json`."""
    data = manifest.model_dump(mode="json")
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def write_manifest(path: Path, variants: Iterable[Variant]) -> None:
    path.write_text(dump_manifest(build_manifest(variants)), encoding="utf-8")


if __name__ == "__main__":
    print(dump_manifest(build_manifest(Variant.build(m) for m in METHODS)), end="")
