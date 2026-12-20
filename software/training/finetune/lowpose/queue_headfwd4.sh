#!/usr/bin/env bash
# HeadFwd4 (2026-12-16): standing neck sat at -0.63 rad; tighter head tracking (fine_std 0.12, w 3).
# Resumes from the HeadFwd run.
cd "$(dirname "$0")/../.."

RUN=$(ls -d logs/rsl_rl/velstand/*_lowpose_headfwd3 | tail -1 | xargs basename)
CK=$(ls logs/rsl_rl/velstand/$RUN | grep model_ | sort -t_ -k2 -n | tail -1)
echo "$(date '+%F %T') START lowpose_headfwd4 from $RUN/$CK" >> finetune/status.txt
uv run --frozen train Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd4 --env.scene.num-envs ${ENVS:-2560} \
  --agent.max-iterations ${ITERS:-1500} --agent.logger tensorboard \
  --agent.resume True --agent.load-run $RUN --agent.load-checkpoint $CK \
  --agent.run-name lowpose_headfwd4 > finetune/lowpose/logs/walk_headfwd4.log 2>&1
echo "$(date '+%F %T') END lowpose_headfwd4 exit=$?" >> finetune/status.txt
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd4
R=$(ls -d logs/rsl_rl/velstand/*_lowpose_headfwd4 | tail -1); NEW=$R/$(ls $R | grep model_ | sort -t_ -k2 -n | tail -1)
CAL=finetune/lowpose/eval/card_hd1910-calibration.toml; OUT=finetune/lowpose/eval/eval_headfwd4.txt
echo "######## $NEW" >> $OUT
uv run --frozen python finetune/eval/head_walk_probe.py $T $NEW 0.2 2>&1 | grep "^RES" >> $OUT
uv run --frozen python finetune/eval/stand_jitter.py $T $NEW 2>&1 | grep -A6 "^RES" >> $OUT
uv run --frozen python finetune/eval/height_probe.py $T $NEW 2>&1 | grep -A1 "^RES" >> $OUT
FACE_DOWN=0 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
FACE_DOWN=0 REAL=$CAL KP=0.75 VIN=6.0 uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
FACE_DOWN=1 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
uv run --frozen python finetune/eval/push_probe.py $T $NEW 2>&1 | grep -A8 "^RES" >> $OUT
uv run --frozen python finetune/eval/stance_drift_probe.py $T $NEW 2>&1 | grep -A16 "^RES" >> $OUT
echo DONE >> $OUT
