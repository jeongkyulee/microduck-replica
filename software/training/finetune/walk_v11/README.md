# walk v11: walk without falling over (2026-12-20)

Real duck on v10B: stands well and takes hits, but falls when walking forward and ends up on its side.

Sim check (`eval/walk_push_probe.py`): walk at 0.2 m/s and get one sideways push. Fall %:

| push | v6 | v8 | v10A | v10B (installed) |
|---|---|---|---|---|
| 0.5 m/s | 2 | 5 | 3 | 41 |
| 0.7 m/s | 11 | 40 | 34 | 75 |

v11 resumes v10B-33488 with harder, more frequent sideways pushes during training:
- push y 0.5 → 0.8 m/s
- interval 3–6 s → 2–5 s
- slopes lighter: 15% of envs on 2–8°

Checkpoints are kept only if they still walk, still get up, and fall ≤ 10% at a 0.5 m/s push.
Among those, the one with the fewest falls at 0.7 m/s wins. Results are in `eval.txt`.
