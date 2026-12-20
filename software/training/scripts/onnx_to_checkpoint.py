"""Turn a deployed policy into an rsl_rl checkpoint that training can resume from.

Two inputs are supported:

* ``policy.onnx`` exported by scripts/export.py (graph: Sub(mean) -> Div(std+eps)
  -> 4x Gemm with ELU). Only the ACTOR is recoverable: the checkpoint is marked
  ``microduck_actor_only`` so MicroduckOnPolicyRunner.load() loads the actor
  (+ its obs normalizer) and leaves the critic/optimizer freshly initialized.
  Pair it with MICRODUCK_ACTOR_FREEZE_ITERS so the fresh critic can learn the
  value function before PPO starts moving the actor.
* a full rsl_rl ``checkpoint.pt`` (e.g. from a downloaded export-data.zip). It
  is loaded with ``weights_only=True`` (no pickled code runs) and re-saved, so
  the file the trainer later unpickles is one we wrote.

The output is written as ``<out_dir>/model_<iter>.pt``; resume it with
``--agent.resume True --agent.load-run <run dir name> --agent.load-checkpoint model_<iter>.pt``.

Usage:
  uv run scripts/onnx_to_checkpoint.py walk.onnx logs/rsl_rl/velstand/kissqy_init --iteration 9599
  uv run scripts/onnx_to_checkpoint.py checkpoint.pt logs/rsl_rl/ball_kick_right/kissqy_init
"""

import argparse
from pathlib import Path

import numpy as np
import onnx
import torch
from onnx import numpy_helper

NUM_STEPS_PER_ENV = 24
NORMALIZER_EPS = 1e-2  # rsl_rl EmpiricalNormalization default; ONNX Div = std + eps
# Uniform action std for the recovered actor. The ONNX holds only the mean
# action; kissqy's kick_right checkpoint (the one full checkpoint) ended at
# std 0.22-0.35 after 10k iterations.
DEFAULT_INIT_STD = 0.25
# Normalizer sample count to pretend: keeps the recovered mean/std from being
# washed out by the first fine-tuning batches (a 10k-iter run reaches ~1e9).
NORMALIZER_COUNT = 983_040_000


def actor_from_onnx(path: Path, init_std: float) -> dict[str, torch.Tensor]:
    model = onnx.load(str(path))
    ops = [n.op_type for n in model.graph.node]
    expected = ["Sub", "Div", "Gemm", "Elu", "Gemm", "Elu", "Gemm", "Elu", "Gemm"]
    if ops != expected:
        raise ValueError(f"{path}: unexpected graph {ops}, expected {expected}")
    init = {t.name: numpy_helper.to_array(t) for t in model.graph.initializer}
    div_names = [k for k in init if k not in ("obs_normalizer._mean",) and not k.startswith("mlp.")]
    if len(div_names) != 1:
        raise ValueError(f"{path}: cannot identify the normalizer divisor among {div_names}")

    mean = init["obs_normalizer._mean"].astype(np.float32)
    std = (init[div_names[0]] - NORMALIZER_EPS).astype(np.float32)
    if (std < 0).any():
        raise ValueError(f"{path}: divisor smaller than eps; not an rsl_rl EmpiricalNormalization export")

    sd = {
        "obs_normalizer._mean": torch.from_numpy(mean),
        "obs_normalizer._var": torch.from_numpy(std**2),
        "obs_normalizer._std": torch.from_numpy(std),
        "obs_normalizer.count": torch.tensor(NORMALIZER_COUNT, dtype=torch.long),
    }
    for i in (0, 2, 4, 6):
        sd[f"mlp.{i}.weight"] = torch.from_numpy(init[f"mlp.{i}.weight"].copy())
        sd[f"mlp.{i}.bias"] = torch.from_numpy(init[f"mlp.{i}.bias"].copy())
    num_actions = sd["mlp.6.bias"].shape[0]
    sd["distribution.std_param"] = torch.full((num_actions,), init_std)
    return sd


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", type=Path, help="policy.onnx or a full rsl_rl checkpoint .pt")
    p.add_argument("out_dir", type=Path, help="run directory to create, e.g. logs/rsl_rl/<experiment>/kissqy_init")
    p.add_argument("--iteration", type=int, help="iteration the source policy was trained to (ONNX only)")
    p.add_argument("--init-std", type=float, default=DEFAULT_INIT_STD)
    args = p.parse_args()

    if args.source.suffix == ".onnx":
        if args.iteration is None:
            p.error("--iteration is required for ONNX sources (sets the curriculum step counter)")
        it = args.iteration
        ckpt = {
            "actor_state_dict": actor_from_onnx(args.source, args.init_std),
            "critic_state_dict": {},
            "optimizer_state_dict": {},
            "iter": it,
            "infos": {"env_state": {"common_step_counter": (it + 1) * NUM_STEPS_PER_ENV}},
            "microduck_actor_only": True,
        }
    else:
        src = torch.load(args.source, map_location="cpu", weights_only=True)
        it = int(src["iter"])
        infos = src.get("infos") or {}
        infos.setdefault("env_state", {"common_step_counter": (it + 1) * NUM_STEPS_PER_ENV})
        ckpt = {
            "actor_state_dict": src["actor_state_dict"],
            "critic_state_dict": src["critic_state_dict"],
            "optimizer_state_dict": src["optimizer_state_dict"],
            "iter": it,
            "infos": infos,
        }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / f"model_{it}.pt"
    torch.save(ckpt, out)
    kind = "actor only" if ckpt.get("microduck_actor_only") else "full"
    print(f"wrote {out} ({kind}, iter {it}, curriculum step {ckpt['infos']['env_state']['common_step_counter']})")


if __name__ == "__main__":
    main()
