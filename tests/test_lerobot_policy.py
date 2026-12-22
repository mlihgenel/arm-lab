"""A trained ACT model, loaded and asked by the process that runs it on the arm.

Needs LeRobot. Runs on both supported lines (.github/workflows/lerobot.yml)."""

import json

import numpy as np
import pytest

from armlab.hw.base import JOINTS

pytest.importorskip("lerobot")
torch = pytest.importorskip("torch")


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    """A small random model, saved the way a training on Hugging Face leaves it."""
    from lerobot.configs.types import FeatureType, PolicyFeature
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors

    torch.manual_seed(1)
    config = ACTConfig(
        device="cpu",
        pretrained_backbone_weights=None,
        chunk_size=20,
        n_action_steps=20,
        dim_model=32,
        n_heads=2,
        dim_feedforward=32,
        latent_dim=8,
        n_encoder_layers=1,
        n_vae_encoder_layers=1,
        input_features={
            "observation.state": PolicyFeature(FeatureType.STATE, (6,)),
            "observation.images.front": PolicyFeature(FeatureType.VISUAL, (3, 48, 64)),
        },
        output_features={"action": PolicyFeature(FeatureType.ACTION, (6,))},
    )
    six = {"mean": torch.arange(6.0), "std": torch.full((6,), 3.0)}
    image = {"mean": torch.full((3, 1, 1), 0.4), "std": torch.full((3, 1, 1), 0.2)}
    stats = {"observation.state": six, "action": six, "observation.images.front": image}
    folder = tmp_path_factory.mktemp("model")
    policy = ACTPolicy(config)
    policy.save_pretrained(folder)
    for processor in make_pre_post_processors(config, dataset_stats=stats):
        processor.save_pretrained(folder)
    # It was trained on another machine, by another version, from the weights of ImageNet.
    path = folder / "config.json"
    written = json.loads(path.read_text())
    written |= {
        "device": "cuda",
        "pretrained_backbone_weights": "ResNet18_Weights.IMAGENET1K_V1",
        "a_field_of_a_newer_version": None,
    }
    path.write_text(json.dumps(written))
    path = folder / "policy_preprocessor.json"
    path.write_text(path.read_text().replace('"device": "cpu"', '"device": "cuda"'))
    return folder, policy, stats


def frame():
    rng = np.random.default_rng(3)
    state = np.linspace(-5, 5, 6, dtype=np.float32)
    return state, rng.integers(0, 255, (48, 64, 3), dtype=np.uint8)


def test_the_plan_is_what_lerobot_itself_would_do(saved, monkeypatch):
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.policies.utils import prepare_observation_for_inference

    from armlab.hw import lerobot_policy

    monkeypatch.setattr(torch.hub, "load_state_dict_from_url", lambda *a, **k: pytest.fail("net"))
    folder, policy, stats = saved
    model = lerobot_policy.load(folder, device="cpu")
    state, image = frame()
    plan = model.plan(state, {"front": image})
    assert plan.shape == (20, len(JOINTS)) and plan.dtype == np.float32

    before, after = make_pre_post_processors(policy.config, dataset_stats=stats)
    policy.eval()
    policy.reset()
    for row in plan:
        obs = {"observation.state": state.copy(), "observation.images.front": image.copy()}
        batch = before(prepare_observation_for_inference(obs, torch.device("cpu")))
        expected = after(policy.select_action(batch)).numpy()[0]
        np.testing.assert_allclose(row, expected, rtol=1e-4, atol=1e-4)


def test_another_kind_of_model_is_refused(saved, tmp_path):
    from armlab.hw import lerobot_policy

    (tmp_path / "config.json").write_text('{"type": "smolvla"}')
    with pytest.raises(ValueError, match="smolvla"):
        lerobot_policy.load(tmp_path, device="cpu")


def test_the_process_answers_with_the_model(saved):
    import time

    from armlab.policy import PolicyClient, model_command

    folder, _, _ = saved
    state, image = frame()
    client = PolicyClient(model_command(folder))
    try:
        end = time.monotonic() + 60
        while (s := client.status(time.perf_counter())).state == "loading":
            assert time.monotonic() < end
            time.sleep(0.05)
        assert s.state == "ready", s.message
        obs = {f"{j}.pos": float(v) for j, v in zip(JOINTS, state, strict=True)}
        assert client.ask({**obs, "front": image}, 1.0)
        while (plan := client.take()) is None:
            assert time.monotonic() < end
            time.sleep(0.01)
        assert plan.actions.shape == (20, 6) and np.isfinite(plan.actions).all()
    finally:
        client.close()
