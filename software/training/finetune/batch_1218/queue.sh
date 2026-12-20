#!/usr/bin/env bash
# Walk v6 (2026-12-18): follow forward/backward/sideways commands, straighter, less sway, calmer after getting up.
# Resume from walk v5 (on the card) model_22992, then probes -> eval.txt.
cd "$(dirname "$0")/../.."
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd6
echo "$(date '+%F %T') START walk_v6" >> finetune/status.txt
uv run --frozen train $T --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-2500} \
  --agent.logger tensorboard --agent.resume True --agent.load-run 2026-12-17_16-56-27_getup_roll_v5 \
  --agent.load-checkpoint model_22992.pt --agent.run-name walk_v6 > finetune/batch_1218/logs/train.log 2>&1
echo "$(date '+%F %T') END walk_v6 exit=$?" >> finetune/status.txt
D=$(ls -td logs/rsl_rl/velstand/*_walk_v6 | head -1); C=$(ls $D/model_*.pt | sort -V | tail -1)
echo "== $C" >> finetune/batch_1218/eval.txt
.venv/bin/python finetune/eval/dir_walk_probe.py $T $C "0.2,0,0;0.3,0,0;-0.15,0,0;0,0.15,0;0,-0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> finetune/batch_1218/eval.txt
FACE_DOWN=0 .venv/bin/python finetune/eval/getup_style.py $C 6 $T 2>&1 | grep -A4 "^RES" >> finetune/batch_1218/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v6)" >> finetune/status.txt
