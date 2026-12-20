# Real duck readout over Wi-Fi SSH (2026-12-18 18:40)

Duck: duck-1372 at 192.168.1.3 (home Wi-Fi), user radxa (key auth; radxa added to group adm to read /var/log/syslog).
Test session = syslog robotd session 271 (boot 6b349ebc, robot clock 2026-11-25 15:00-15:12 UTC),
walk v5 a7a10814 + soft kicks 7aa44073/834e3777. Fall verdict = gravity_z > -0.5.

- 15:07:13.7 kick_left from standing -> no fall verdict until ground_pick at 15:07:45 (falls 3.5 s after it).
- Lying (gravity_z +0.13..+0.41, i.e. past 90 deg) for 3.5-32 s; un-fallen moments may be by hand.
- 15:09:41 -> 15:10:13: 32 s fallen; kick_left/right pressed 4x while lying (15:09:44-56), no recovery.
- roulade (15:06:47, 15:09:40) -> fallen within 0.4-1.4 s.
- duck-diag jsonl has no IMU/joint data (only robotd status at ~1 Hz) -> can't tell self-recovery from hand.
- Voice: microduck-voice-prepare.service fails (amixer -c aic3104: no such card; replica card is
  "duckaudio"), so duck-echo.service never starts.
