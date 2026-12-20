#!/usr/bin/env bash
# Light kicks (2026-12-18, user: "kick just a little"). Ball 0.2 m/s, foot lift <=1.5 cm, foot speed <=0.45 m/s.
# Resume from the 12-17 head-down kicks (on the card), 1500 iters each, then the hand-off probe with the v5 walk (on the card).
cd "$(dirname "$0")/../.."
run() {  # name task exp load_run
  echo "$(date '+%F %T') START soft_$1" >> finetune/status.txt
  uv run --frozen train $2 --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-1500} \
    --agent.logger tensorboard --agent.resume True --agent.load-run $4 --agent.load-checkpoint model_16495.pt \
    --agent.run-name kick_soft > finetune/kick_soft/logs/$1.log 2>&1
  echo "$(date '+%F %T') END soft_$1 exit=$?" >> finetune/status.txt
}
run kick_right Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose-Soft ball_kick_right 2026-12-17_14-40-04_kick_headdown
run kick_left Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose-Soft ball_kick_left 2026-12-17_16-15-46_kick_headdown
W="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd5 logs/rsl_rl/velstand/2026-12-17_16-56-27_getup_roll_v5/model_22992.pt"
for s in right left; do
  if [ $s = right ]; then T=Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose-Soft; E=ball_kick_right; else T=Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose-Soft; E=ball_kick_left; fi
  D=$(ls -td logs/rsl_rl/$E/*_kick_soft | head -1); C=$(ls $D/model_*.pt | sort -V | tail -1)
  echo "== $s $C" >> finetune/kick_soft/eval.txt
  .venv/bin/python finetune/eval/kick_handoff_probe.py $W $T $C 0.5,1.0 2>&1 | grep "^RES" >> finetune/kick_soft/eval.txt
done
echo "$(date '+%F %T') ALL DONE (kick_soft)" >> finetune/status.txt
