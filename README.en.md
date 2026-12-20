# MicroDuck duck-1372: RL for a duck robot with a heavy head

[한국어](README.md) · **English**

I built **duck-1372**, a duck robot with a camera-loaded, heavy head. This repository records how I retrained it with reinforcement learning to stand, walk, and get back up on its own after a fall.
Policies are trained in simulation and deployed to the real robot. When something fails on the robot, I reproduce the failure in simulation, fix it, and retrain.

> The hardware design, base software and training environments are adapted from [fanhao375/microduck-replica](https://github.com/fanhao375/microduck-replica),
> a replica of [Pollen Robotics Microduck](https://pollen-robotics.com/microduck/). Everything below is the work added on top of it.

---

## The robot

| | |
|---|---|
| Name | duck-1372 |
| Servos | Feetech HD-1910 × 14 |
| Board | Radxa ZERO 3W |
| Mass | about 840 g (the original sim model is 737 g) |
| Key difference | about 65 g extra (camera etc.) at the front of the head, so the center of mass shifts forward |

Running the original policies on this build caused three problems:
- The head drooped.
- The body wobbled a lot.
- It could not get back up after a fall.

## What I did

### 1. Modeled the heavy head in simulation
- Added a 65 g mass to the head at its measured position.
- Randomized it during training: mass 50–80 g, center of mass ±1 cm.
- Set up retraining of every behavior on this model: stand/walk, sit/stand, pick up, forward roll, left and right kicks.
- Code: [`software/training/retrain/`](software/training/retrain/)

### 2. Tools to resume training from a deployed policy
- Wrote a converter that turns an ONNX policy back into a trainable checkpoint.
  - It restores the observation normalizer exactly (max error 2e-6).
- Training starts with the actor frozen so the critic learns first.
  - Found and fixed a blow-up at unfreeze caused by stale Adam state.
- Code: [`scripts/onnx_to_checkpoint.py`](software/training/scripts/onnx_to_checkpoint.py), [`finetune/`](software/training/finetune/), [`tests/test_actor_freeze.py`](software/training/tests/test_actor_freeze.py)

### 3. Fixes driven by the real robot (v6 → v11)

Each version starts from a problem seen in the real robot's logs.

| Version | Problem on the real robot | What I changed | Result (simulation) |
|---|---|---|---|
| v6 | Lying on its back, it only flailed its legs | Reproduced the real stuck pose (about 130°) in sim and trained from it | Get-up from that pose 34% → **91%** |
| v6 | Could not walk sideways or backward; heading drifted | Stricter velocity-tracking rewards | Walks forward, backward and to the left |
| v8 | Swayed backward after getting up | Slight head bow while standing; keep trying while lying down | Get-up **99–100%** |
| v10 | Standing on slopes | New tilted-ground terrain; slopes increased in two stages | Falls on an 8° slope 81% → **23%** |
| v11 | Falls sideways while walking | New test that pushes the robot sideways while it walks; checkpoints are selected with it | Training |

- **Slope training:** trunk height is now measured above the **ground under the robot** instead of the start point. Walking downhill is no longer wrongly penalized as "sinking".
- **Checkpoint selection:** every 500 iterations, the checkpoint is tested automatically. Only ones that pass walking, getting up and push recovery are kept.
- **Match the real robot:** the real robot clamps joint targets to a fixed range. Training clamps them the same way.

### 4. Evaluation tools
Simulation tests that turn what I saw on the real robot into numbers:
- Standing and walking on slopes
- Walking in each direction
- Push recovery (standing and while walking)
- Getting up from lying poses

Location: [`software/training/finetune/eval/`](software/training/finetune/eval/)

### 5. Duck Studio (the robot's web control panel)
Translated the original Studio into Korean and added features:
- A "get up" button for when the robot has fallen
- Joystick and lidar panels
- An autopilot panel that avoids obstacles with the ToF sensor
- Heading hold so the robot walks straight when driven from the web

Location: [`duck-studio/`](duck-studio/)

## Where things are

| Path | Contents |
|---|---|
| [`software/training/finetune/`](software/training/finetune/) | Per-version training setup, eval results, robot install packages |
| [`software/training/src/mjlab_microduck/tasks/`](software/training/src/mjlab_microduck/tasks/) | Training environments (rewards, slope terrain `slope_terrain.py`, etc.) |
| [`software/training/retrain/`](software/training/retrain/) | Retraining from scratch with the heavy-head model |
| [`software/training/tests/`](software/training/tests/) | Tests for configs and conversion |
| [`duck-studio/`](duck-studio/) | Korean Studio with added features |

## Built with

- Training: [mjlab](https://github.com/mujocolab/mjlab) (MuJoCo Warp) + PPO (rsl_rl)
- Original replica project: [fanhao375/microduck-replica](https://github.com/fanhao375/microduck-replica)
- Original robot: [Pollen Robotics Microduck](https://pollen-robotics.com/microduck/)
- Starting policies: kissqy HD-1910 policies (personal, non-commercial license, so the files are not included)

License follows the original project ([LICENSE](LICENSE)).
