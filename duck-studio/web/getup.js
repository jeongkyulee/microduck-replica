// [duck-patch] 일어나기: the duck is lying on the floor -> (re)start the walk policy, which is trained to get up by itself.
// Shared by the overview remote (pad.js) and the joystick page (joy.js). Uses only the existing pad.op buttons
// (walk_stop / stand / walk); any refusal from robotd is passed back as-is so we learn what the main program blocks.
import { useState, useRef } from './vendor/preact-htm.module.js';

export const LYING_DEG = 45;

export function useGetup({ st, pad, link }) {
  const [status, setStatus] = useState(null);   // text while running, null when idle
  const [result, setResult] = useState(null);   // { ok, text } after a run
  const now = useRef({ st, pad });
  now.current = { st, pad };

  const lying = typeof st?.tilt_deg === 'number' && st.tilt_deg > LYING_DEG;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const posture = () => now.current.pad?.motion?.posture;
  const postureCn = () => now.current.pad?.motion?.posture_cn || posture() || '알 수 없음';
  const untilPosture = async (want, ms) => {
    for (let t = 0; t < ms; t += 200) { if (want.includes(posture())) return true; await wait(200); }
    return false;
  };

  const run = async () => {
    if (status) return;
    if (!window.confirm('누운 채로 다리와 목이 움직여요. 주변을 비우고, 이상하면 바로 ‘토크 해제’를 누를 준비를 하세요. 시작할까요?')) return;
    setResult(null);
    const step = async (args, label) => {
      setStatus(label);
      const r = await link.cmd('pad.op', args, 10000);
      if (!r.ok) throw new Error(`${label}: ${r.reason || r.error || '거절됨'}`);
      return r;
    };
    try {
      let p = posture();
      if (p === 'policy' || p === 'walking') {            // policy on but lying still: restart it once
        await step({ op: 'walk_stop' }, '걷기 모델 멈추는 중');
        if (!(await untilPosture(['holding', 'limp'], 4000))) throw new Error(`멈춘 뒤 상태: ${postureCn()}`);
        p = posture();
      }
      if (p === 'limp') {
        await step({ op: 'stand' }, '힘 주는 중 (robot.init)');
        if (!(await untilPosture(['holding', 'policy', 'walking'], 8000))) {
          const why = now.current.pad?.motion?.buttons?.walk?.why;
          throw new Error(`서기 자세로 못 갔어요(지금: ${postureCn()})${why ? ` · ${why}` : ''}`);
        }
        p = posture();
      }
      if (p === 'holding') {
        await step({ op: 'walk' }, '걷기 모델 켜는 중 (robot.enable)');
        await untilPosture(['policy', 'walking'], 4000);
      } else if (p !== 'policy' && p !== 'walking') {
        throw new Error(`지금 상태에서는 할 수 없어요(${postureCn()})`);
      }
      setStatus('일어나는 중… (5초 지켜볼게요)');
      await wait(5000);
      const tilt = now.current.st?.tilt_deg;
      if (typeof tilt === 'number' && tilt < 30) setResult({ ok: true, text: '일어났어요!' });
      else setResult({ ok: false, text: `아직 누워 있어요(기울기 ${typeof tilt === 'number' ? Math.round(tilt) : '?'}°, 상태: ${postureCn()}). 다시 눌러 보거나 손으로 세워 주세요` });
    } catch (e) {
      setResult({ ok: false, text: `일어나기 실패 · ${e.message}` });
    } finally {
      setStatus(null);
    }
  };

  return { run, status, result, lying, clear: () => setResult(null) };
}
