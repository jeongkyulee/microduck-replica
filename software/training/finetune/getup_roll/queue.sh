#!/usr/bin/env bash
# Walk v5 = v4 + leg-driven side roll from the back (2026-12-17). Waits for the head-down kicks
# (one GPU job at a time; sharing made everything slower on 12-16), then 1500 iters from v4, then evals.
cd "$(dirname "$0")/../.."
until grep -q "ALL DONE (kick_headdown)" finetune/status.txt; do sleep 60; done
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd5
echo "$(date '+%F %T') START getup_roll_v5" >> finetune/status.txt
uv run --frozen train $T --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-1500} \
  --agent.logger tensorboard --agent.resume True --agent.load-run 2026-12-16_22-30-37_lowpose_headfwd4 \
  --agent.load-checkpoint model_21493.pt --agent.run-name getup_roll_v5 > finetune/getup_roll/logs/train.log 2>&1
echo "$(date '+%F %T') END getup_roll_v5 exit=$?" >> finetune/status.txt
D=$(ls -td logs/rsl_rl/velstand/*_getup_roll_v5 | head -1); C=$(ls $D/model_*.pt | sort -V | tail -1)
echo "== $C" > finetune/getup_roll/eval.txt
for cfg in "" "VIN=6.8 KP=0.75"; do
  echo "-- back starts $cfg" >> finetune/getup_roll/eval.txt
  env FACE_DOWN=0 $cfg .venv/bin/python finetune/eval/getup_style.py $C 6 $T 2>&1 | grep -A4 "^RES" >> finetune/getup_roll/eval.txt
done
.venv/bin/python finetune/eval/stance_drift_probe.py $T $C 2>&1 | grep -A16 "^RES" >> finetune/getup_roll/eval.txt
echo "$(date '+%F %T') ALL DONE (getup_roll_v5)" >> finetune/status.txt
