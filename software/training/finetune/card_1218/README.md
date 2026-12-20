# card_1218 — light kicks onto the card (2026-12-18)

Replaces the 12-17 head-down kicks with the kick_soft models (see ../kick_soft/README.md).
Walk v5 and the Korean voice patch stay as installed by card_1217.

| skill | card before (12-17) | new |
|---|---|---|
| kick_left | b46ad8c5331c69253639c8e4bdd442f7 | 7aa4407374f825f772a8e548f30eaed3 "왼발 살짝 차기 (12-18)" |
| kick_right | e096d8c1f4b918af11386d2f644489c9 | 834e3777785dd648ed824ac1348cb3e3 "오른발 살짝 차기 (12-18)" |

Install: `sudo bash sd_package/install.sh /media/ation1/armbi_root1` (backup robotd.toml.before-1218).
Undo: `sudo bash sd_package/rollback.sh /media/ation1/armbi_root1`. Old library entries stay.
No duck-diag session with walk v5 (a7a10814) on the card at 12-18 -> the 12-17 card was not run yet.
