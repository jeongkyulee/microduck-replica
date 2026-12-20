#!/usr/bin/env bash
# Head-down kicks (2026-12-17, user: real duck falls after kicking -> kick with head bowed).
# Resume from the 12-16 lowpose kicks (on the card), 1500 iters each, then the card-like hand-off probe with the v4 walk.
cd "$(dirname "$0")/../.."
run() {  # name task exp load_run
  echo "$(date '+%F %T') START headdown_$1" >> finetune/status.txt
  uv run --frozen train $2 --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-1500} \
    --agent.logger tensorboard --agent.resume True --agent.load-run $4 --agent.load-checkpoint model_14996.pt \
    --agent.run-name kick_headdown > finetune/kick_headdown/logs/$1.log 2>&1
  echo "$(date '+%F %T') END headdown_$1 exit=$?" >> finetune/status.txt
}
run kick_right Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose-HeadDown ball_kick_right 2026-12-16_16-39-53_lowpose_kick
run kick_left Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose-HeadDown ball_kick_left 2026-12-16_16-52-19_lowpose_kick
W="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd4 logs/rsl_rl/velstand/2026-12-16_22-30-37_lowpose_headfwd4/model_21493.pt"
for s in right left; do
  if [ $s = right ]; then T=Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose-HeadDown; E=ball_kick_right; else T=Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose-HeadDown; E=ball_kick_left; fi
  D=$(ls -td logs/rsl_rl/$E/*_kick_headdown | head -1); C=$(ls $D/model_*.pt | sort -V | tail -1)
  echo "== $s $C" >> finetune/kick_headdown/eval.txt
  .venv/bin/python finetune/eval/kick_handoff_probe.py $W $T $C 0.5,1.0 2>&1 | grep "^RES" >> finetune/kick_headdown/eval.txt
done
echo "$(date '+%F %T') ALL DONE (kick_headdown)" >> finetune/status.txt
