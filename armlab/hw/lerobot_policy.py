"""Load a trained ACT model with LeRobot and ask it for its plan (both supported lines)."""

from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import fields
from pathlib import Path

import numpy as np

from armlab import policykinds

log = logging.getLogger("armlab.policy")

POLICY_TYPE = policykinds.kind("act").name  # the only one that arm-lab trains


def best_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


class LoadedPolicy:
    def __init__(self, policy, before, after, device: str) -> None:
        self.policy, self.before, self.after, self.device = policy, before, after, device

    @property
    def cameras(self) -> dict[str, tuple[int, int]]:
        """Name of each camera of the model -> (height, width)."""
        return {
            name.removeprefix("observation.images."): (feature.shape[1], feature.shape[2])
            for name, feature in self.policy.config.image_features.items()
        }

    def plan(self, state: np.ndarray, images: dict[str, np.ndarray]) -> np.ndarray:
        """All actions of one answer, as (frames, joints) in the units of the recordings."""
        import torch
        from lerobot.policies.utils import prepare_observation_for_inference

        obs = {"observation.state": np.array(state, dtype=np.float32)}
        obs.update({f"observation.images.{k}": np.array(v) for k, v in images.items()})
        with torch.inference_mode():
            batch = self.before(prepare_observation_for_inference(obs, torch.device(self.device)))
            actions = self.after(self.policy.predict_action_chunk(batch))
        return actions[0, : self.policy.config.n_action_steps].float().cpu().numpy()


def _config(folder: Path, device: str):
    """The model's settings, without those that only a newer LeRobot knows. The weights of the
    camera network are in the model itself: LeRobot would first download the ones it started from.
    """
    from lerobot.configs.policies import PreTrainedConfig
    from lerobot.policies.act.configuration_act import ACTConfig

    act = policykinds.kind(POLICY_TYPE)
    written = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    if written.get("type") != act.name:
        raise ValueError(
            f"arm-lab runs {act.title} models, and this one is {written.get('type')!r}"
        )
    known = {f.name for f in fields(ACTConfig)} | {"type"}
    if unknown := sorted(written.keys() - known):
        log.info("settings of another LeRobot version left out: %s", ", ".join(unknown))
    kept = {k: v for k, v in written.items() if k in known}
    kept |= {"device": device, "pretrained_backbone_weights": None}
    with tempfile.TemporaryDirectory() as temporary:
        (Path(temporary) / "config.json").write_text(json.dumps(kept), encoding="utf-8")
        return PreTrainedConfig.from_pretrained(temporary)


def _load_act(folder: Path, device: str | None = None) -> LoadedPolicy:
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors

    config = _config(folder, device or best_device())
    policy = ACTPolicy.from_pretrained(folder, config=config)
    policy.eval()
    before, after = make_pre_post_processors(
        config,
        pretrained_path=str(folder),
        preprocessor_overrides={"device_processor": {"device": config.device}},
    )
    return LoadedPolicy(policy, before, after, config.device)


def load(folder: str | Path, device: str | None = None) -> LoadedPolicy:
    folder = Path(folder)
    written = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    policy_type = written.get("type")
    if not isinstance(policy_type, str) or policy_type not in policykinds.KINDS:
        act = policykinds.kind(POLICY_TYPE)
        raise ValueError(f"arm-lab runs {act.title} models, and this one is {policy_type!r}")
    return policykinds.kind(policy_type).load(folder, device)
