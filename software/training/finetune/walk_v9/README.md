# walk v9 — slopes 5–10° (2026-12-18 night)

User: "경사 5-10도에서 걷고 서 있기".

Task `Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd9` = v8 + `_slope_v9`:
- 40% of envs on `TiltedPlaneTerrainCfg` (slope_terrain.py): the whole 8 m tile is one constant
  slope, 3°→12° by row, random uphill direction. Old tiles (flat / 1.5 cm stairs / 1 cm grid /
  gentle pyramid) 15% each.
- `trunk_ground` ray sensor; `mdp._trunk_height()` now measures trunk height above the ground under
  the trunk (31 call sites). Without the sensor (all older tasks), it's unchanged (z - origin z).
  Before this, walking downhill read as "sinking" (height_progress ×30 charged it).
- `tilted_ground_spawn_lift` reset event: spawn z follows the slope at the spawn xy, plus a
  15 cm·tanθ clearance.
- Bug fixes (all tasks, take effect in new processes): prone and crouch spawns set world-absolute z.
  On raised stair/pyramid tiles they started inside the terrain. They now add the tile origin z.
  Check: 4×1024 resets, 0 spawns with trunk < 3 cm above ground.

Baseline v6 on slopes (`baseline_v6_slope*.txt`, 128 envs, 8 s):

| slope | stand falls | walk uphill | walk downhill falls |
|---|---|---|---|
| 5°  | 7% | -0.02 m/s (slides back) | 21% |
| 8°  | 72% | -0.05 m/s | 77% |
| 10° | 95% | -0.07 m/s | 91% |

Sim foot friction is 0.7–1.3, which is well above tan 10° (0.18), so this is the policy, not the physics.

`queue.sh` waits for the v8 queue, probes v8 on slopes, then resumes v8 for 3000 iterations at
1024 envs. Afterwards it runs evals into `eval.txt`: slopes 0/5/8/10°, both get-up tests, and flat walk.

## Result (2026-12-19 07:06): FAILED, do not use
model_33489: stopped walking even on flat ground (cmd 0.2 → vx 0.00). Back get-up from the real pose
fell 100% → 2%. Slopes were barely better than v8. Checkpoint scan: 30750 still walked (0.15);
31250 didn't (0.00). It collapsed ~500 iters in: 40% of envs on up to 12° from the start made falling
the norm, so standing still won. Retried gently in ../walk_v10 (2 stages, every checkpoint gated).
