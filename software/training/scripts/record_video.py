"""Record a close-up, headless MP4 of a trained checkpoint.

`uv run play --video` keeps mjlab's default camera (5 m away, 320x240), where the
duck is a few pixels tall. This script follows the trunk from close range and
writes a larger video without opening a viewer.

    uv run scripts/record_video.py Mjlab-VelStand-Rough-Backlash-MicroDuck \
        --checkpoint-file logs/rsl_rl/velstand/<run>/model_XXXX.pt
"""

from dataclasses import asdict, dataclass
from pathlib import Path

import torch
import tyro

import mjlab_microduck.tasks  # noqa: F401  (registers the Microduck tasks)
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
from mjlab.utils.wrappers import VideoRecorder
from mjlab.viewer.viewer_config import ViewerConfig


@dataclass(frozen=True)
class RecordConfig:
    checkpoint_file: str
    out_dir: str | None = None
    """Default: <checkpoint dir>/videos/closeup."""
    seconds: float = 20.0
    width: int = 960
    height: int = 720
    distance: float = 0.9
    elevation: float = -15.0
    azimuth: float = 135.0
    device: str = "cuda:0"
    prone_prob: float | None = None
    """VelStand only: chance each episode starts lying down (fall-recovery demo)."""
    face_down_prob: float = 0.5


def main(task_id: str, cfg: RecordConfig) -> None:
    ckpt = Path(cfg.checkpoint_file).resolve()
    out_dir = Path(cfg.out_dir) if cfg.out_dir else ckpt.parent / "videos" / "closeup"

    env_cfg = load_env_cfg(task_id, play=True)
    env_cfg.scene.num_envs = 1
    v = env_cfg.viewer
    v.origin_type = ViewerConfig.OriginType.ASSET_BODY
    v.entity_name = "robot"
    v.body_name = v.body_name or "trunk_base"
    v.distance, v.elevation, v.azimuth = cfg.distance, cfg.elevation, cfg.azimuth
    v.width, v.height = cfg.width, cfg.height
    v.max_extra_envs = 0

    if cfg.prone_prob is not None:
        params = env_cfg.events["random_prone_init"].params
        params["prone_prob"] = cfg.prone_prob
        params["face_down_prob"] = cfg.face_down_prob
        # The curriculum runs in play too and, at step 0, would reset these
        # params to its first stage (prone_prob=0).
        env_cfg.curriculum.pop("prone_init_prob", None)

    steps = int(round(cfg.seconds / env_cfg.decimation / env_cfg.sim.mujoco.timestep))
    env = ManagerBasedRlEnv(cfg=env_cfg, device=cfg.device, render_mode="rgb_array")
    env = VideoRecorder(
        env,
        video_folder=out_dir,
        step_trigger=lambda step: step == 0,
        video_length=steps,
        name_prefix=f"{task_id}-{ckpt.stem}",
        disable_logger=True,
    )
    env = RslRlVecEnvWrapper(env, clip_actions=load_rl_cfg(task_id).clip_actions)

    agent_cfg = load_rl_cfg(task_id)
    runner_cls = load_runner_cls(task_id) or MjlabOnPolicyRunner
    runner = runner_cls(env, asdict(agent_cfg), device=cfg.device)
    runner.load(str(ckpt), load_cfg={"actor": True}, strict=True, map_location=cfg.device)
    policy = runner.get_inference_policy(device=cfg.device)

    obs = env.get_observations()
    with torch.inference_mode():
        for _ in range(steps + 1):
            obs, *_ = env.step(policy(obs))
    env.close()
    print(f"[record] wrote {steps} steps to {out_dir}")


if __name__ == "__main__":
    tyro.cli(main)
