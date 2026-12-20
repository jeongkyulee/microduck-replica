# head120 — retrain every card skill for the heavy head (2026-12-14)

On the real robot the kicks fell right away. The user decided to retrain every skill
with the head payload at 50–120 g, plus stronger robustness to wobble and pushes.

## What changed in sim (all skills): `_head120()` in `src/mjlab_microduck/tasks/__init__.py`
- Head front payload: 50–120 g. Before it was 50–80 g.
- Weak, laggy servos:
  - battery 6.4–7.8 V, sag gain 0–0.3, floor 6.0 V;
  - command delay 2–8 steps.
- Pushes:
  - walk ±0.5 m/s, sit/stand ±0.4, ground pick ±0.2, kicks ±0.4;
  - roulade has no pushes.
- The push curriculum is cut short: half strength at the start, full strength by iteration 300.
  - Kicks are the exception: they keep their own ramp, which reaches ±0.4 at iteration 1000.

## Runs (in order)
| skill | task | starts from | iters | train log |
|---|---|---|---|---|
| kick right | Mjlab-BallKick-Flat-MicroDuck-HD1910-Robust | ball_kick_right/2026-12-12_22-48-39_finetune_hd1910 model_11498 | 2000 | logs/kick_right_robust.log |
| kick left | Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-Robust | ball_kick_left/2026-12-12_23-14-42_finetune_hd1910 model_11498 | 2000 | logs/kick_left_robust.log |
| walk + back get-up | Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-Head120 | velstand/2026-12-14_11-08-49_walk_getup3_hd1910 model_12500 | 1500 | logs/walk_getup.log |
| sit/stand | Mjlab-SitStand-Flat-MicroDuck-HD1910-Head120 | microduck_sitstand/2026-12-12_21-14-37_finetune_hd1910 model_11498 | 2000 | logs/sitstand.log |
| ground pick | Mjlab-GroundPick-Flat-Backlash-MicroDuck-HD1910-Head120 | ground_pick/2026-12-12_21-47-13_finetune_hd1910 model_11498 | 1500 | logs/ground_pick.log |
| roulade | Mjlab-Roulade-Flat-MicroDuck-HD1910-Head120 | microduck_roulade/kissqy_init model_9999 (the original; the 12-12 fine-tune failed to go over on the real robot), actor frozen 100 updates | 2000 | logs/roulade.log |

- Kicks are started by `finetune/queue_kick_robust.sh`. Everything else is started by `queue.sh` here, which waits for the kicks to finish first.
- Checkpoints go to `logs/rsl_rl/<experiment>/<date>_kick_robust_hd1910/` for the kicks and `<date>_head120/` for the rest.
- Progress is in `finetune/status.txt`.

## Folders
- `logs/`: train stdout.
- `eval/`: eval results.
- `export/`: ONNX exports.
- `sd_package/`: card install packages.

## Results (sim, heavy-head conditions; `eval/`)
| skill | old card model | new |
|---|---|---|
| kick right: falls | 3% | 0.5% |
| kick left: falls | 1.4% | 0.1% |
| ground pick: falls | 2% | 0% |
| sit/stand: falls | 0% | 0% |
| roulade at 120 g: over and upright | 64% (head yaw up to 113°) | 81% (head yaw about 90°) |
| walk: normal / robust task falls | 2% / 7% | 3% / 6% |
| walk get-up (6.8 V): from back / face down / side | 83 / 71 / 100% | 84 / 87 / 100% |
| walk push falls at 0.5 / 0.7 m/s | 5 / 13% | 4 / 12% |

- Kick ball speed reward is the same as before (11.4 vs 11.5).
- For the walk, `survive.py` on the GetUp-Head120 task is not meaningful: a fresh env counts prone starts as falls. Use `eval/walk_eval.sh` instead.
- Bug fix: `eval/roulade_probe.py` PAYLOAD used alpha = ln(m/0.065), but mass scales by exp(2α). Fixed to /2. Earlier PAYLOAD numbers were heavier than labelled.

## Card install
- Exports are in `export/*.onnx`. `build_package.py` builds `sd_package/models/<sha[:32]>/`, using card metadata from the models each one replaces.
- To install: `sudo bash sd_package/install.sh`.
  - It checks the current paths in `mapping.txt` first and changes nothing if any is missing.
  - It backs up `robotd.toml.before-head120`.
- To undo: `sudo bash sd_package/rollback.sh`.
- 2026-12-15: installed on the card. All six slots now point to the head120 Studio library entries; backup robotd.toml.before-head120. The previous roulade was the original kissqy 59e15d7b… (/opt). The previous walk was the robust walk 64a2626d….
