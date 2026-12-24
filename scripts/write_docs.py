"""Writes the files that are generated from the code: CREDITS.md and
docs/methods.schema.json. A test fails when they are out of date.

    uv run scripts/write_docs.py
"""

import json
from pathlib import Path

from gtfs_zone_rt_delay_estimator.manifest import Manifest
from gtfs_zone_rt_delay_estimator.predictors import METHODS

ROOT = Path(__file__).parent.parent


def credits_text() -> str:
    lines = [
        "# Credits",
        "",
        "Where the idea behind each prediction method comes from. All of them are",
        "written for this project from a description, not from the original source.",
        "Generated from the methods by `scripts/write_docs.py`.",
    ]
    for method_id, method in METHODS.items():
        lines += ["", f"## {method.meta.name['en']} (`{method_id}`)", ""]
        lines += [
            f"- [{c.project}]({c.url}), {c.authors}, {c.license}: {c.idea}"
            for c in method.meta.credits
        ]
    return "\n".join(lines) + "\n"


def schema_text() -> str:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **Manifest.model_json_schema(),
    }
    return json.dumps(schema, indent=2) + "\n"


GENERATED = {"CREDITS.md": credits_text, "docs/methods.schema.json": schema_text}


if __name__ == "__main__":
    for name, text in GENERATED.items():
        (ROOT / name).write_text(text(), encoding="utf-8")
