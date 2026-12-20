# card_1217 — one install for the 12-17 batch

- kick_left / kick_right: head-down kicks (finetune/kick_headdown, model_16495) -> b46ad8c5..., e096d8c1...
- walk: v5 leg-driven side roll (finetune/getup_roll, model_22992) -> a7a10814..., lowpass 1.0/1.0
- Korean voice commands (~/microduck/voice-ko)
Replaces 989bf2dc / 9e3d2ed4 (12-16 kicks) and 05dd6b4e (walk v4). Old entries stay in the Studio library,
so walk v4 can be picked again on Studio's Models page. Backup robotd.toml.before-1217; undo sd_package/rollback.sh.

Sim (v5 vs v4):
- back starts: up 81% / median 0.64 s (v4 83% / 0.68 s); max head_yaw median 0.51 rad (v4 1.10); weak motors 83% (v4 87%)
- walk vx=0.2 10 s: heading |change| median 34 deg p90 103 (v4 21 / 71), forward 0.67 m (v4 0.80) -> walking straightness WORSE
- standing: no joint at a card limit
