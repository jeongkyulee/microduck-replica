#!/usr/bin/env bash
# Heavy-head (50-120 g) robust retrain of every card skill, one at a time (2026-12-14).
# Kicks run first from ../queue_kick_robust.sh; this waits for it, then does the rest.
# Train logs: finetune/head120/logs/<name>.log ; checkpoints: logs/rsl_rl/<experiment>/<date>_head120/
cd "$(dirname "$0")/../.."
H=finetune/head120
while pgrep -f queue_kick_robust.sh > /dev/null; do sleep 60; done
mv finetune/kick_right_robust.log finetune/kick_left_robust.log $H/logs/ 2>/dev/null
run() {  # name task envs load_run ckpt freeze iters
  echo "$(date '+%F %T') START $1" >> finetune/status.txt
  MICRODUCK_ACTOR_FREEZE_ITERS=$6 uv run --frozen train "$2" --env.scene.num-envs "$3" \
     --agent.max-iterations "$7" --agent.logger tensorboard \
     --agent.resume True --agent.load-run "$4" --agent.load-checkpoint "$5" \
     --agent.run-name head120 > "$H/logs/$1.log" 2>&1
  echo "$(date '+%F %T') END $1 exit=$?" >> finetune/status.txt
}
run walk_getup  Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-Head120 2560 2026-12-14_11-08-49_walk_getup3_hd1910 model_12500.pt 0 1500
run sitstand    Mjlab-SitStand-Flat-MicroDuck-HD1910-Head120             4096 2026-12-12_21-14-37_finetune_hd1910 model_11498.pt 0 2000
run ground_pick Mjlab-GroundPick-Flat-Backlash-MicroDuck-HD1910-Head120  4096 2026-12-12_21-47-13_finetune_hd1910 model_11498.pt 0 1500
run roulade     Mjlab-Roulade-Flat-MicroDuck-HD1910-Head120              4096 kissqy_init model_9999.pt 100 2000
echo "$(date '+%F %T') HEAD120 ALL DONE" >> finetune/status.txt
