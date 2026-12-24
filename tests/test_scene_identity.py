"""The built-in scenes never change: datasets and trained models are tied to their ``scene_id``.

``fixtures/scene_ids.json`` was written before user-made scenes existed. If this test fails, the
change belongs into a new scene. Do not write the file again.
"""

import hashlib
import json
from pathlib import Path

import pytest

from armlab.sim import scene

KEPT = json.loads((Path(__file__).parent / "fixtures" / "scene_ids.json").read_text("utf-8"))


@pytest.mark.parametrize("name", ["cube", "pencil"])
def test_the_built_in_scenes_never_change(name):
    kept = KEPT[name]
    assert scene.compute_scene_id(scene=name) == kept["scene_id"]
    xml = scene.build_scene_xml(0, scene=name, meshdir="assets")
    assert hashlib.sha256(xml.encode()).hexdigest() == kept["xml_sha256"]
    for seed, place in enumerate(kept["places"]):
        assert scene.sample_pose(seed, scene=name) == pytest.approx(place, abs=1e-12)
