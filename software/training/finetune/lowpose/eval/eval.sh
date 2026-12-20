#!/usr/bin/env bash
# Sim eval: head120 walk (card now) vs lowpose_steady. All on the LowPose task physics
# (payload 50-120 g, battery 6.0-7.8 V, motor strength DR) for a fair comparison.
cd "$(dirname "$0")/../../.."
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose
CAL=finetune/lowpose/eval/card_hd1910-calibration.toml
OUT=finetune/lowpose/eval/eval.txt
for CK in logs/rsl_rl/velstand/2026-12-14_16-19-10_head120/model_13999.pt logs/rsl_rl/velstand/2026-12-16_13-00-11_lowpose_steady/model_15998.pt; do
  echo "######## $CK" >> $OUT
  uv run --frozen python finetune/eval/stand_jitter.py $T $CK 2>&1 | grep -A6 "^RES" >> $OUT
  uv run --frozen python finetune/eval/height_probe.py $T $CK 2>&1 | grep -A1 "^RES" >> $OUT
  FACE_DOWN=0 uv run --frozen python finetune/eval/getup_style.py $CK 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
  FACE_DOWN=0 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $CK 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
  FACE_DOWN=0 REAL=$CAL KP=0.75 VIN=6.0 uv run --frozen python finetune/eval/getup_style.py $CK 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
  FACE_DOWN=1 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $CK 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
  uv run --frozen python finetune/eval/push_probe.py $T $CK 2>&1 | grep -A8 "^RES" >> $OUT
done
echo DONE >> $OUT
