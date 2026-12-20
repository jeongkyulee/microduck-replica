#!/usr/bin/env bash
# Walk old (walk_getup3 12500) vs new (head120) — survive, back/face-down/side get-up, pushes.
cd "$(dirname "$0")/../../.."
E=finetune/eval; H=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-Head120
for w in old:logs/rsl_rl/velstand/2026-12-14_11-08-49_walk_getup3_hd1910/model_12500.pt new:logs/rsl_rl/velstand/2026-12-14_16-19-10_head120/model_13999.pt; do
  n=${w%%:*}; ck=${w#*:}; echo "===== $n $ck"
  for t in Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910 Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-Robust; do uv run --frozen python $E/survive.py $t $ck 1500 2>&1 | grep RES; done
  echo "-- back";      FACE_DOWN=0 VIN=6.8 uv run --frozen python $E/getup_style.py $ck 6 $H 2>&1 | grep -A3 RES
  echo "-- face down"; FACE_DOWN=1 VIN=6.8 uv run --frozen python $E/getup_style.py $ck 6 $H 2>&1 | grep -A3 RES
  echo "-- side";      SIDE=1 VIN=6.8 uv run --frozen python $E/getup_style.py $ck 6 $H 2>&1 | grep -A3 RES
  echo "-- push (heavy-head task)"; uv run --frozen python $E/push_probe.py $H $ck 2>&1 | grep "push "
done
