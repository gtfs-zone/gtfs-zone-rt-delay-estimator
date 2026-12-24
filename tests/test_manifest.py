import hashlib
import json
import re
from pathlib import Path

import pytest

from gtfs_zone_rt_delay_estimator.manifest import (
    Manifest,
    build_manifest,
    write_manifest,
)
from gtfs_zone_rt_delay_estimator.variants import Variant
from scripts.write_docs import GENERATED

ROOT = Path(__file__).parent.parent


def test_write_manifest(tmp_path):
    path = tmp_path / "methods.json"
    near = Variant.build("gps", {"depart_dist": 150}, "gps-near")
    write_manifest(path, [near, Variant.build("gps")])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert Manifest.model_validate(data)
    assert list(data["methods"]) == ["gps"]
    assert [v["id"] for v in data["variants"]] == ["gps", "gps-near"]
    assert data["variants"][1]["producer"] == "gtfs.zone/gps-near"
    assert data["variants"][1]["params"]["depart_dist"] == 150
    assert data["variants"][1]["params_hash"] == near.params_hash


def test_two_variants_cannot_share_an_id():
    with pytest.raises(ValueError, match="share an id"):
        build_manifest([Variant.build("gps"), Variant.build("gps")])


@pytest.mark.parametrize("name", GENERATED)
def test_generated_files_are_up_to_date(name):
    """If this fails, run `uv run scripts/write_docs.py`."""
    assert (ROOT / name).read_text(encoding="utf-8") == GENERATED[name]()


def test_the_documented_example_is_valid():
    text = (ROOT / "docs" / "methods-json.md").read_text(encoding="utf-8")
    [example] = re.findall(r"```json\n(.*?)```", text, re.S)
    manifest = Manifest.model_validate_json(example)
    assert manifest.variants
    for v in manifest.variants:
        assert set(v.params) == {p.name for p in manifest.methods[v.method].params}
        assert v.producer == f"gtfs.zone/{v.id}"
        canonical = json.dumps(v.params, sort_keys=True).encode()
        assert v.params_hash == hashlib.sha256(canonical).hexdigest()[:8]
