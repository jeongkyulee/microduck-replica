#!/usr/bin/env bash
# Head forward while walking / upright when standing (2026-12-16), from the card-limits walk.
# Waits for the low-pose kicks + their eval, then trains and evaluates.
cd "$(dirname "$0")/../.."
until grep -q DONE finetune/lowpose_kick/eval/survive.txt 2>/dev/null; do sleep 60; done
RUN=$(ls -d logs/rsl_rl/velstand/*_lowpose_cardlimits | tail -1 | xargs basename)
CK=$(ls logs/rsl_rl/velstand/$RUN | grep model_ | sort -t_ -k2 -n | tail -1)
echo "$(date '+%F %T') START lowpose_headfwd from $RUN/$CK" >> finetune/status.txt
uv run --frozen train Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd --env.scene.num-envs ${ENVS:-2560} \
  --agent.max-iterations ${ITERS:-1000} --agent.logger tensorboard \
  --agent.resume True --agent.load-run $RUN --agent.load-checkpoint $CK \
  --agent.run-name lowpose_headfwd > finetune/lowpose/logs/walk_headfwd.log 2>&1
echo "$(date '+%F %T') END lowpose_headfwd exit=$?" >> finetune/status.txt
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd
R=$(ls -d logs/rsl_rl/velstand/*_lowpose_headfwd | tail -1); NEW=$R/$(ls $R | grep model_ | sort -t_ -k2 -n | tail -1)
CAL=finetune/lowpose/eval/card_hd1910-calibration.toml; OUT=finetune/lowpose/eval/eval_headfwd.txt
echo "######## $NEW" >> $OUT
uv run --frozen python finetune/eval/head_walk_probe.py $T $NEW 0.2 2>&1 | grep "^RES" >> $OUT
uv run --frozen python finetune/eval/stand_jitter.py $T $NEW 2>&1 | grep -A6 "^RES" >> $OUT
uv run --frozen python finetune/eval/height_probe.py $T $NEW 2>&1 | grep -A1 "^RES" >> $OUT
FACE_DOWN=0 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
FACE_DOWN=0 REAL=$CAL KP=0.75 VIN=6.0 uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
FACE_DOWN=1 REAL=$CAL uv run --frozen python finetune/eval/getup_style.py $NEW 6 $T 2>&1 | grep -A5 "^RES" >> $OUT
uv run --frozen python finetune/eval/push_probe.py $T $NEW 2>&1 | grep -A8 "^RES" >> $OUT
echo DONE >> $OUT
