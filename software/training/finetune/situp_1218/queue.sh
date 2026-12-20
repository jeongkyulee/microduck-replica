#!/usr/bin/env bash
# Walk v7 = v6 + sit-up get-up from the back (2026-12-18, user: kick the legs, fold forward, sit up, stand).
# Waits for walk v6 (batch_1218) to finish, smoke test, resume from v6 final, 2000 iters, probes -> eval.txt.
cd "$(dirname "$0")/../.."
until grep -q "ALL DONE (walk_v6)" finetune/status.txt; do sleep 60; done
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd7
D6=$(ls -td logs/rsl_rl/velstand/*_walk_v6 | head -1); C6=$(ls $D6/model_*.pt | sort -V | tail -1)
uv run --frozen train $T --env.scene.num-envs 64 --agent.max-iterations 2 --agent.logger tensorboard --agent.resume True \
  --agent.load-run $(basename $D6) --agent.load-checkpoint $(basename $C6) --agent.run-name smoke_v7 > finetune/situp_1218/logs/smoke.log 2>&1 \
  || { echo "$(date '+%F %T') SMOKE FAILED walk_v7" >> finetune/status.txt; exit 1; }
rm -rf logs/rsl_rl/velstand/*_smoke_v7
echo "$(date '+%F %T') START walk_v7 (from $C6)" >> finetune/status.txt
uv run --frozen train $T --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-2000} --agent.logger tensorboard \
  --agent.resume True --agent.load-run $(basename $D6) --agent.load-checkpoint $(basename $C6) --agent.run-name walk_v7 > finetune/situp_1218/logs/train.log 2>&1
echo "$(date '+%F %T') END walk_v7 exit=$?" >> finetune/status.txt
D=$(ls -td logs/rsl_rl/velstand/*_walk_v7 | head -1); C=$(ls $D/model_*.pt | sort -V | tail -1)
echo "== $C" >> finetune/situp_1218/eval.txt
for kp in 1 0.7 0.55; do
  echo "-- back start KP=$kp" >> finetune/situp_1218/eval.txt
  FACE_DOWN=0 KP=$kp .venv/bin/python finetune/eval/getup_style.py $C 6 $T 2>&1 | grep -A5 "^RES" >> finetune/situp_1218/eval.txt
done
.venv/bin/python finetune/eval/dir_walk_probe.py $T $C "0.2,0,0;-0.15,0,0;0,0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> finetune/situp_1218/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v7)" >> finetune/status.txt
