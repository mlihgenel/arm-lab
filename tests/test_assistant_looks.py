import asyncio
import json

from armlab import episodes
from armlab.assistant.keys import Key
from armlab.assistant.registry import Registry
from tests.episode_fixture import make_dataset
from tests.test_assistant_data import lab  # noqa: F401, F811


def test_episode_pictures_are_blind_and_labelled(lab):  # noqa: F811
    from armlab.assistant import looks
    from armlab.stills import Stills

    root = make_dataset(lab.sets / "pens", lengths=(3, 3))
    note = root / "meta/armlab.json"
    note.write_text(
        json.dumps(
            {
                "source": "sim",
                "episodes": [
                    {"index": 0, "sim": {"success": True}},
                    {"index": 1, "sim": {"success": False}},
                ],
            }
        )
    )
    assert [row["success"] for row in episodes.list_episodes(root)["episodes"]] == [True, False]
    stills = Stills(lambda: lab.runtime.recording_dataset() is not None)
    registry = Registry(looks.tools(lab.runtime, stills))

    def call(**args):
        return asyncio.run(
            registry.call(
                "episode_look",
                {"dataset": "pens", "episode": 1} | args,
                Key("k", "app", "look", 1.0, True),
            )
        ).reply

    try:
        assert "front, wrist" in call()["error"]
        assert "front, wrist" in call(camera="other")["error"]
        assert "2 episodes" in call(episode=3, camera="front")["error"]
        for n in (1, 2):
            answer = call(episode=n, camera="front")
            assert answer["ok"], answer
            encoded = json.dumps(answer)
            # The JPEG bytes are opaque; inspect every field and all visible text.
            visible = json.dumps(
                {
                    **answer,
                    "images": [{**picture, "data": ""} for picture in answer["images"]],
                }
            )
            for hidden in ("success", "sim", "source"):
                assert json.dumps(hidden) not in encoded
                assert hidden not in visible
            assert set(answer["result"]) == {
                "dataset",
                "episode",
                "task",
                "camera",
                "cameras",
                "seconds",
                "frames",
            }
            assert [p["label"] for p in answer["images"]] == ["0.0 s", "0.0 s", "0.1 s"]
            assert answer["result"]["episode"] == n
            assert answer["link"].endswith(f"/episodes/{n}")
        info = root / "meta/info.json"
        values = json.loads(info.read_text())
        del values["features"]["observation.images.wrist"]
        info.write_text(json.dumps(values))
        assert call()["result"]["camera"] == "front"
        del values["features"]["observation.images.front"]
        info.write_text(json.dumps(values))
        assert "no video" in call()["error"]
    finally:
        stills.close()


def test_picture_guidance_belongs_with_data_and_describes_arguments():
    from armlab.assistant import instructions, looks

    wanted = (
        "- How did an episode go? episode_look shows pictures of it when the key may see them. "
        "Say completed, failed, cut_short or unsure, and what in the pictures tells you. "
        "When the end cannot be seen, it is unsure. A person decides."
    )
    for access in ("look", "act"):
        text = instructions.text(access)
        assert wanted in instructions.DATA
        assert text.index(wanted) < text.index("Simulated scenes")
        assert len(text) < 4096
    fields = looks.Look.model_json_schema()["properties"]
    assert (
        fields["frames"]["description"]
        == "How many, spread evenly from the first to the last picture."
    )
    camera = fields["camera"]["description"]
    assert "Required" in camera and "cameras" in camera and "another" in camera
