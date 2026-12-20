# walk v10: gentle slope stages (2026-12-19)

v9 (40% of envs on 3–12° at once) collapsed, so this does slopes in two stages from v8. Every
500-iteration checkpoint was gated: flat walk vx >= 0.12 for a 0.2 command, and real-pose get-up
>= 80%. Details are in eval.txt.
- A: 20% of envs on 2–6°, 1500 iters → kept model_31989
- B: 25% on 3–10°, 1500 iters → kept `2026-12-19_08-34-38_walk_v10B/model_33488.pt`

Fall % (sim, 128 envs, 8 s):

| | v8 | v10B |
|---|---|---|
| stand 8° facing uphill / across | 81 / 48 | 23 / 15 |
| stand 10° facing uphill / across | 98 / 92 | 53 / 55 |
| stand 5° facing uphill | 14 | 9 |
| walk uphill 5–10° | does not climb | still does not climb (0 to -0.06 m/s) |
| walk downhill / across at 8° | 95 / 92 | 84 / 85 |

Other checks for v10B:
- Flat walk: forward 0.16 m/s. Backward and sideways are still 0, the same as v8.
- Back get-up: 99% from the real stuck pose, 93% flat (v8: 100 / 100).

Install: `install/sd_package` (8d8a9471…, replaces v6 077e…; backup robotd.toml.before-v10).
