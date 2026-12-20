// [duck-patch] #/auto：ToF 자율주행 (직진하다가 장애물 앞에서 꺾기).
// 판단은 autopilot.js, 보내기는 웹 원격 조종(useVpad.setAuto)이 해요. 그래서 Studio의 안전 규칙이 그대로 적용돼요:
// 페이지를 떠나거나 / 숨기거나 / 창을 벗어나거나 / Esc·스페이스 / 토크 해제 / 다른 화면이 제어를 가져가면 바로 멈추고,
// 브라우저가 끊기면 덕이 0.5초 안에 스스로 멈춰요(robotd deadman). 스틱이나 키보드를 직접 잡으면 자율주행이 꺼져요.
import { html, useState, useEffect, useRef } from './vendor/preact-htm.module.js';
import { useVpad } from './pad.js';
import { loadSettings as loadView } from './lidar.js';
import { AUTO_DEFAULTS, perceive, decide, toSticks } from './autopilot.js';

const CSS = `
.auto-page { display:grid; gap:12px; outline:none; }
.auto-head { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; }
.auto-head h1 { margin:0; font-size:26px; font-weight:600; }
.auto-head p { margin:0; color:var(--text-2); font-size:13px; }
.auto-wrap { display:grid; grid-template-columns:minmax(0, 1fr) 280px; gap:12px; align-items:start; }
@media (max-width: 860px) { .auto-wrap { grid-template-columns:1fr; } }
.auto-main { padding:16px; display:grid; gap:14px; }
.auto-state { display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
.auto-state b { font-size:22px; }
.auto-dot { width:14px; height:14px; border-radius:50%; background:#8E8E93; }
.auto-dot.go { background:#34C759; } .auto-dot.turn { background:#F5B400; } .auto-dot.wait { background:#FF9500; } .auto-dot.stop { background:#FF3B30; }
.auto-why { color:var(--text-2); font-size:14px; }
.auto-ctrl { display:flex; gap:10px; flex-wrap:wrap; }
.auto-ctrl button { height:48px; padding:0 20px; border-radius:14px; border:0; font:inherit; font-size:16px; font-weight:600; cursor:pointer; background:#E5E5EA; color:inherit; }
.auto-ctrl button:disabled { opacity:.4; cursor:not-allowed; }
.auto-ctrl .start { background:#34C759; color:#fff; }
.auto-ctrl .halt { background:#1D1D1F; color:#fff; }
.auto-ctrl .relax { background:#E5483B; color:#fff; }
.auto-ctrl .small { height:40px; font-size:14px; font-weight:500; }
.auto-sectors { display:grid; grid-template-columns:repeat(3, 1fr); gap:8px; }
.auto-sec { border-radius:12px; padding:10px; background:#F2F2F7; text-align:center; font-variant-numeric:tabular-nums; }
.auto-sec span { display:block; color:var(--text-2); font-size:12px; }
.auto-sec b { font-size:20px; }
.auto-sec.near { background:#FFE5E3; } .auto-sec.mid { background:#FFF4D6; }
.auto-grid { display:grid; grid-template-columns:repeat(8, 1fr); gap:3px; max-width:320px; }
.auto-grid i { aspect-ratio:1 / 1; border-radius:4px; background:#2a2e37; font-style:normal; font-size:9px; color:#fff9; display:flex; align-items:center; justify-content:center; }
.auto-grid i.dim { opacity:.35; }
.auto-out { font-variant-numeric:tabular-nums; color:var(--text-2); font-size:13px; }
.auto-side { padding:14px; display:grid; gap:12px; font-size:13px; }
.auto-side h3 { margin:0; font-size:14px; }
.auto-side label { display:grid; grid-template-columns:1fr auto; gap:2px 8px; align-items:center; }
.auto-side label input[type=range] { grid-column:1 / -1; width:100%; }
.auto-side label output { font-variant-numeric:tabular-nums; color:var(--text-2); }
.auto-note { color:var(--text-2); font-size:12px; line-height:1.5; margin:0; }
.auto-warn { padding:10px 12px; border-radius:12px; background:#FFF4D6; font-size:13px; line-height:1.5; }
`;
if (typeof document !== 'undefined' && !document.getElementById('auto-css')) {
  const el = document.createElement('style');
  el.id = 'auto-css';
  el.textContent = CSS;
  document.head.appendChild(el);
}

const KEY = 'duck.auto.v1';
const HEAD_YAW = 7;          // st.joints order: head_yaw
const STALE_MS = 500;        // no fresh ToF frame for this long -> stand still
const DRIVING = ['policy', 'walking'];

function loadParams() {
  try { return { ...AUTO_DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch { return { ...AUTO_DEFAULTS }; }
}
const mmText = (x) => (x === Infinity || x == null ? '열림' : `${Math.round(x)} mm`);
const secCls = (x, p) => (x < p.stop ? 'near' : x < p.slow ? 'mid' : '');

export function AutoPage({ api, st, pad, link }) {
  const vp = useVpad({ pad, st, link });
  const [p, setP] = useState(loadParams);
  const [run, setRun] = useState(false);
  const [view, setView] = useState({ state: 'idle', why: '' });   // idle | go | turn | wait | stop
  const [seen, setSeen] = useState(null);
  const [frame, setFrame] = useState(null);
  const [tof, setTof] = useState({ ok: false, hz: 0, err: '' });
  const [out, setOut] = useState({ vx: 0, vyaw: 0 });
  const R = useRef({ run: false, mem: null, lastFrame: 0, p, st, pad, vp, lens: loadView() });
  Object.assign(R.current, { p, st, pad, vp });

  const m = pad?.motion || {};
  const lim = pad?.virtual?.limits || {};
  const B = m.buttons || {};
  const driving = DRIVING.includes(m.posture);
  const d = pad?.virtual?.driver;
  const locked = !!(d && !d.mine);

  const setParam = (k, v) => setP((prev) => { const next = { ...prev, [k]: v }; localStorage.setItem(KEY, JSON.stringify(next)); return next; });

  const halt = (why, state = 'stop') => {
    const S = R.current;
    S.run = false; S.mem = null;
    S.vp.setAuto(null);
    setRun(false); setOut({ vx: 0, vyaw: 0 });
    setView({ state, why: why || '멈춤' });
  };

  const start = () => {
    const S = R.current;
    S.lens = loadView();     // orientation (rot / mirror / rows) from the lidar page, read fresh each start
    S.mem = null;
    if (!tof.ok) { setView({ state: 'stop', why: 'ToF가 아직 준비되지 않았어요' }); return; }
    // set a zero input first: this checks the page may drive (visible, nobody else driving, walk mode)
    const ok = S.vp.setAuto({ lx: 0, ly: 0, rx: 0, ry: 0 }, (why) => { if (R.current.run) halt(`자율주행 꺼짐: ${why}`); });
    if (!ok) { setView({ state: 'stop', why: '지금은 조종할 수 없어요(다른 화면이 조종 중이거나 걷기 모드가 아니에요)' }); return; }
    S.run = true; setRun(true);
    setView({ state: 'go', why: '출발' });
  };

  // one control step per ToF frame
  const step = (fr) => {
    const S = R.current;
    const s = perceive(fr, S.lens, S.p.corridor);
    setSeen(s);
    if (!S.run) return;
    const st0 = S.st, m0 = S.pad?.motion || {};
    if (!DRIVING.includes(m0.posture)) { halt(`덕이 걷기 상태가 아니에요(${m0.posture_cn || m0.posture || '알 수 없음'})`); return; }
    if (typeof st0?.tilt_deg === 'number' && st0.tilt_deg > 30) { halt(`많이 기울었어요(${Math.round(st0.tilt_deg)}°)`); return; }
    const head = st0?.joints && typeof st0.joints[HEAD_YAW] === 'number' ? st0.joints[HEAD_YAW] : 0;
    if (Math.abs(head) > S.p.maxHeadRad) {
      S.vp.setAuto({ lx: 0, ly: 0, rx: 0, ry: 0 });
      setOut({ vx: 0, vyaw: 0 }); setView({ state: 'wait', why: `머리가 옆을 보고 있어요(${Math.round(head * 57.3)}°): 정면으로 돌아오길 기다려요` });
      return;
    }
    const r = decide(s, S.mem, S.p, performance.now());
    S.mem = r.mem;
    if (r.mem.mode === 'stuck') { halt(r.why); return; }
    const vmax = Math.min(S.pad?.virtual?.limits?.v ?? 0.3, 0.3);
    const vx = Math.min(r.vx, vmax);
    if (!S.vp.setAuto(toSticks(vx, r.vyaw, S.pad?.virtual?.limits))) { halt('조종 권한을 잃었어요'); return; }
    setOut({ vx, vyaw: r.vyaw });
    setView({ state: r.vx === 0 && r.vyaw === 0 ? 'wait' : r.mem.mode === 'turn' ? 'turn' : 'go', why: r.why });
  };

  // ToF reader (same as the lidar page: one request at a time, each waits for the next sensor frame)
  useEffect(() => {
    let alive = true, frames = 0, since = performance.now();
    (async () => {
      while (alive) {
        let r;
        try { r = await api('/api/tof', undefined, 3500); } catch { r = null; }
        if (!alive) break;
        const fr = r && r.ok ? r.data : null;
        if (fr && fr.state === 'ready') {
          frames++;
          const now = performance.now();
          if (now - since > 3000) { frames = 0; since = now; }
          R.current.lastFrame = now;
          setFrame(fr); setTof({ ok: true, hz: frames / Math.max(0.001, (now - since) / 1000), err: '' });
          step(fr);
        } else {
          setTof({ ok: false, hz: 0, err: fr?.reason || (r && r.error) || 'ToF를 읽지 못했어요' });
          await new Promise((res) => setTimeout(res, 300));
        }
      }
    })();
    // watchdog: frames stopped coming -> stand still (the duck keeps walking otherwise, the stick input is resent at 10 Hz)
    const wd = setInterval(() => {
      const S = R.current;
      if (S.run && performance.now() - S.lastFrame > STALE_MS) {
        S.vp.setAuto({ lx: 0, ly: 0, rx: 0, ry: 0 });
        setOut({ vx: 0, vyaw: 0 }); setView({ state: 'wait', why: 'ToF 값이 끊겼어요: 제자리에서 기다려요' });
      }
    }, 100);
    return () => { alive = false; clearInterval(wd); const S = R.current; S.run = false; S.vp.setAuto(null); };
  }, []);

  const main = (b) => {
    if (!b) return null;
    const disabled = !b.ok || (b.op !== 'walk_stop' && locked);
    return html`<button class="small" disabled=${disabled} title=${b.ok ? '' : b.why} onClick=${() => link.cmd('pad.op', { op: b.op }, 10000)}>${b.label}</button>`;
  };

  const lens = R.current.lens;
  const [r0, r1] = lens.rows === 'all' ? [0, 8] : lens.rows === 'upper' ? [1, 4] : lens.rows === 'lower' ? [4, 7] : [3, 5];
  const cells = [];
  if (frame && Array.isArray(frame.distance_mm)) {
    const grid = new Array(64);
    for (let i = 0; i < 64; i++) {
      let r = Math.floor(i / 8), c = i % 8;
      for (let k = 0; k < ((lens.rot / 90) & 3); k++) [r, c] = [c, 7 - r];
      if (lens.mirror) c = 7 - c;
      grid[r * 8 + c] = { mm: frame.distance_mm[i], st: frame.status[i], r };
    }
    for (const g of grid) {
      const ok = g && (g.st === 5 || g.st === 9) && g.mm > 0;
      const t = ok ? Math.max(0, Math.min(1, g.mm / 2000)) : 1;
      const bg = ok ? `hsl(${Math.round(t * 130)} 70% ${30 + t * 15}%)` : g?.st === 255 ? '#1f3a2a' : '#2a2e37';
      cells.push(html`<i class=${g && (g.r < r0 || g.r >= r1) ? 'dim' : ''} style=${`background:${bg}`}>${ok ? (g.mm / 100).toFixed(0) : ''}</i>`);
    }
  }

  const canStart = !run && tof.ok && driving && vp.usable && vp.mode === 'drive';
  const why = !tof.ok ? `ToF: ${tof.err || '기다리는 중'}` : !vp.usable ? (vp.mirror ? '실제 게임패드가 연결돼 있어요' : locked ? `${d?.by || '다른 화면'}에서 조종 중이에요` : '덕 상태를 기다리는 중')
    : !driving ? `먼저 ‘서기’, ‘걷기 시작’을 눌러 주세요(지금: ${m.posture_cn || '—'})` : vp.mode !== 'drive' ? '조이스틱 모드를 ‘걷기’로 바꿔 주세요' : '';
  const sl = (k, label, min, max, stepv, unit, fmt = (x) => x) => html`<label>${label}<output>${fmt(p[k])} ${unit}</output>
    <input type="range" min=${min} max=${max} step=${stepv} value=${p[k]} onInput=${(e) => setParam(k, +e.currentTarget.value)} /></label>`;

  return html`<section class="auto-page pd-zone" ...${vp.zoneProps}>
    <div class="auto-head">
      <h1>🚗 자율주행</h1>
      <p>머리 ToF로 앞을 보고 직진하다가, 장애물 앞에서 넓은 쪽으로 돌아요. 스틱·키보드를 잡거나 Esc를 누르면 바로 꺼져요.</p>
    </div>
    <div class="auto-wrap">
      <div class="card auto-main">
        <div class="auto-state">
          <span class=${`auto-dot ${view.state}`}></span>
          <b>${run ? (view.state === 'turn' ? '도는 중' : view.state === 'wait' ? '기다리는 중' : '주행 중') : '꺼짐'}</b>
          <span class="auto-why">${view.why || why}</span>
        </div>
        <div class="auto-ctrl">
          ${run ? html`<button class="halt" onClick=${() => halt('멈춤 버튼', 'idle')}>■ 멈추기</button>`
            : html`<button class="start" disabled=${!canStart} title=${why} onClick=${start}>▶ 자율주행 시작</button>`}
          <button class="relax" onClick=${(e) => { e.currentTarget.blur(); halt('토크 해제'); vp.estop(); }}>⛔ 토크 해제</button>
          ${main(B.stand)}${main(B.walk)}${main(B.sit)}
        </div>
        ${!run && why ? html`<div class="auto-warn">${why}</div>` : null}
        <div class="auto-sectors">
          <div class=${`auto-sec ${seen ? secCls(seen.left, p) : ''}`}><span>왼쪽</span><b>${seen ? mmText(seen.left) : '—'}</b></div>
          <div class=${`auto-sec ${seen ? secCls(seen.path, p) : ''}`}><span>앞 (몸 폭 안)</span><b>${seen ? mmText(seen.path) : '—'}</b></div>
          <div class=${`auto-sec ${seen ? secCls(seen.right, p) : ''}`}><span>오른쪽</span><b>${seen ? mmText(seen.right) : '—'}</b></div>
        </div>
        <div class="auto-out">보내는 값: 앞 ${out.vx.toFixed(2)} m/s · 회전 ${out.vyaw.toFixed(2)} rad/s${out.vyaw > 0 ? ' (왼쪽)' : out.vyaw < 0 ? ' (오른쪽)' : ''}
          · ToF ${tof.hz.toFixed(1)} Hz${lim.v ? ` · 최대 ${lim.v} m/s` : ''}</div>
        <div class="auto-grid">${cells}</div>
        <p class="auto-note">숫자는 dm(10 cm)예요. 흐린 줄은 판단에 안 써요. 센서 방향(회전, 좌우 반전, 쓸 줄)은 <a href="#/lidar">라이다</a> 페이지 설정을 같이 써요.</p>
      </div>
      <div class="card auto-side">
        <h3>설정</h3>
        ${sl('speed', '직진 속도', 0.05, 0.3, 0.01, 'm/s', (x) => x.toFixed(2))}
        ${sl('turn', '도는 속도', 0.3, 1.5, 0.05, 'rad/s', (x) => x.toFixed(2))}
        ${sl('stop', '멈추고 돌 거리', 200, 800, 10, 'mm')}
        ${sl('slow', '느려지는 거리', 400, 1500, 10, 'mm')}
        ${sl('clear', '다시 직진할 거리', 300, 1200, 10, 'mm')}
        ${sl('corridor', '몸 폭 절반 + 여유', 60, 250, 5, 'mm')}
        <label>도는 방향
          <select value=${p.side} onChange=${(e) => setParam('side', e.currentTarget.value)}>
            <option value="auto">넓은 쪽</option><option value="left">항상 왼쪽</option><option value="right">항상 오른쪽</option>
          </select></label>
        <label>벽 피해 살짝 꺾기 <input type="checkbox" checked=${p.steer} onChange=${(e) => setParam('steer', e.currentTarget.checked)} /></label>
        <div class="auto-ctrl"><button class="small" onClick=${() => { localStorage.removeItem(KEY); setP({ ...AUTO_DEFAULTS }); }}>기본값</button></div>
        <p class="auto-note">처음엔 느리게(0.10 m/s) 시작하고, 손을 덕 옆에 두세요. ‘다시 직진할 거리’는 ‘멈추고 돌 거리’보다 커야 해요.</p>
      </div>
    </div>
  </section>`;
}
