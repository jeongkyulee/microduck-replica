// [duck-patch] #/lidar：把头上的 8×8 ToF 当成一台小激光雷达，画俯视地图。
// 每一帧取中间几行、每一列最近的有效距离当一条「光束」，角度 = 身体朝向（robotd odom yaw，可关）+ 头的 yaw 关节 + 这一列在视场里的角度。
// 点留一段时间再淡出：转头（摇杆页的「머리」模式）或原地转身，就能把周围扫出来。只读：不发任何动作指令。
import { html, useState, useEffect, useRef } from './vendor/preact-htm.module.js';

const CSS = `
.lidar-page { display:grid; gap:12px; }
.lidar-head { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; }
.lidar-head h1 { margin:0; font-size:26px; font-weight:600; }
.lidar-head p { margin:0; color:var(--text-2); font-size:13px; }
.lidar-wrap { display:grid; grid-template-columns:minmax(0, 1fr) 260px; gap:12px; align-items:start; }
@media (max-width: 860px) { .lidar-wrap { grid-template-columns:1fr; } }
.lidar-canvas-box { padding:10px; }
.lidar-canvas-box canvas { width:100%; aspect-ratio:1 / 1; display:block; border-radius:12px; background:#101318; touch-action:none; }
.lidar-side { padding:14px; display:grid; gap:12px; font-size:13px; }
.lidar-side h3 { margin:0; font-size:14px; }
.lidar-side label { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.lidar-side select, .lidar-side input[type=range] { max-width:130px; }
.lidar-stat { display:grid; grid-template-columns:auto 1fr; gap:4px 10px; font-variant-numeric:tabular-nums; }
.lidar-stat span { color:var(--text-2); }
.lidar-btns { display:flex; gap:8px; flex-wrap:wrap; }
.lidar-btns button, .lidar-btns a { height:34px; padding:0 14px; border-radius:999px; border:0; background:#E5E5EA; font:inherit; font-size:13px; color:inherit; text-decoration:none; display:inline-flex; align-items:center; cursor:pointer; }
.lidar-mini { display:grid; grid-template-columns:repeat(8, 1fr); gap:2px; }
.lidar-mini i { aspect-ratio:1 / 1; border-radius:3px; background:#2a2e37; }
.lidar-note { color:var(--text-2); font-size:12px; line-height:1.5; margin:0; }
`;
if (typeof document !== 'undefined' && !document.getElementById('lidar-css')) {
  const el = document.createElement('style');
  el.id = 'lidar-css';
  el.textContent = CSS;
  document.head.appendChild(el);
}

const HEAD_YAW = 7;           // st.joints order (studio/state.py JOINT_NAMES): head_yaw
const MAX_MM = 4000;          // VL53L5/L8 useful range
const SETTINGS_KEY = 'duck.lidar.v1';
const DEFAULTS = { fov: 45, rot: 0, mirror: false, rows: 'mid', keep: 8, body: true, range: 2000 };

export function loadSettings() {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') }; } catch { return { ...DEFAULTS }; }
}

// sensor index (row-major as the sensor reports) -> [row, col] after the user's orientation fix
function orient(i, rot, mirror) {
  let r = Math.floor(i / 8), c = i % 8;
  for (let k = 0; k < ((rot / 90) & 3); k++) [r, c] = [c, 7 - r];
  if (mirror) c = 7 - c;
  return [r, c];
}

// one beam per column: nearest valid distance among the chosen rows
export function beams(frame, s) {
  const rows = s.rows === 'all' ? [0, 8] : s.rows === 'upper' ? [1, 4] : s.rows === 'lower' ? [4, 7] : [3, 5];
  const out = new Array(8).fill(null);
  if (!frame || !Array.isArray(frame.distance_mm) || frame.distance_mm.length !== 64) return out;
  for (let i = 0; i < 64; i++) {
    const st = frame.status[i], mm = frame.distance_mm[i];
    if (!((st === 5 || st === 9) && mm > 0 && mm <= MAX_MM)) continue;
    const [r, c] = orient(i, s.rot, s.mirror);
    if (r < rows[0] || r >= rows[1]) continue;
    if (out[c] === null || mm < out[c]) out[c] = mm;
  }
  return out;
}

const colAngle = (c, fov) => ((3.5 - c) / 8) * fov * Math.PI / 180;   // left of the sensor = positive (counter-clockwise)

export function LidarPage({ api, st }) {
  const [s, setS] = useState(loadSettings);
  const [frame, setFrame] = useState(null);
  const [info, setInfo] = useState({ state: 'waiting', reason: '', hz: 0 });
  const canvasRef = useRef(null);
  const pts = useRef([]);              // {x, y, t, mm} in mm, world frame (x forward at start, y left)
  const stRef = useRef(st);
  const sRef = useRef(s);
  stRef.current = st; sRef.current = s;

  const set = (k, v) => setS((prev) => { const next = { ...prev, [k]: v }; localStorage.setItem(SETTINGS_KEY, JSON.stringify(next)); return next; });

  // ToF reader: one request at a time, back to back (each /api/tof waits for the next sensor frame)
  useEffect(() => {
    let alive = true, frames = 0, since = performance.now();
    (async () => {
      while (alive) {
        let r;
        try { r = await api('/api/tof', undefined, 3500); } catch { r = null; }
        if (!alive) break;
        const d = r && r.ok ? r.data : null;
        if (d && d.state === 'ready') {
          frames++;
          const now = performance.now();
          const hz = frames / Math.max(0.001, (now - since) / 1000);
          if (now - since > 3000) { frames = 0; since = now; }
          setFrame(d); setInfo({ state: 'ready', reason: '', hz });
          addPoints(d);
        } else {
          setInfo({ state: d?.state || 'error', reason: d?.reason || (r && r.error) || 'ToF를 읽지 못했어요', hz: 0 });
          await new Promise((res) => setTimeout(res, 800));
        }
        await new Promise((res) => setTimeout(res, 40));
      }
    })();
    return () => { alive = false; };
  }, []);

  function heading() {
    const st0 = stRef.current, s0 = sRef.current;
    const fresh = st0 && st0.joints && st0.joints_age_ms != null && st0.joints_age_ms < 1000;
    const head = fresh && typeof st0.joints[HEAD_YAW] === 'number' ? st0.joints[HEAD_YAW] : 0;
    const body = s0.body && typeof st0?.odom_yaw === 'number' ? st0.odom_yaw : 0;
    return { yaw: body + head, head, body, headOk: !!fresh, bodyOk: typeof st0?.odom_yaw === 'number' };
  }

  function addPoints(d) {
    const s0 = sRef.current, h = heading(), now = performance.now();
    const bs = beams(d, s0);
    bs.forEach((mm, c) => {
      if (mm === null) return;
      const a = h.yaw + colAngle(c, s0.fov);
      pts.current.push({ x: mm * Math.cos(a), y: mm * Math.sin(a), t: now, mm });
    });
    const keepMs = s0.keep > 0 ? s0.keep * 1000 : Infinity;
    if (pts.current.length > 20000 || keepMs !== Infinity) pts.current = pts.current.filter((p) => now - p.t < keepMs).slice(-20000);
  }

  // draw loop
  useEffect(() => {
    let raf = 0;
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const cv = canvasRef.current;
      if (!cv) return;
      const w = cv.clientWidth, dpr = window.devicePixelRatio || 1;
      if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(w * dpr); }
      const g = cv.getContext('2d');
      const s0 = sRef.current, h = heading(), now = performance.now();
      const R = cv.width / 2, scale = (R * 0.94) / s0.range;     // px per mm
      // view rotates with the body so "forward" is always up
      const view = -h.body;
      const toPx = (x, y) => {
        const xr = x * Math.cos(view) - y * Math.sin(view), yr = x * Math.sin(view) + y * Math.cos(view);
        return [R - yr * scale, R - xr * scale];      // forward = up, left = left
      };
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.fillStyle = '#101318'; g.fillRect(0, 0, cv.width, cv.height);
      // range rings every 0.5 m
      g.lineWidth = dpr; g.font = `${11 * dpr}px system-ui`; g.fillStyle = '#5d6472';
      for (let mm = 500; mm <= s0.range; mm += 500) {
        g.strokeStyle = mm % 1000 === 0 ? '#2f3541' : '#222731';
        g.beginPath(); g.arc(R, R, mm * scale, 0, Math.PI * 2); g.stroke();
        if (mm % 1000 === 0 || s0.range <= 1000) g.fillText(`${mm / 1000} m`, R + 4 * dpr, R - mm * scale + 12 * dpr);
      }
      g.strokeStyle = '#222731'; g.beginPath(); g.moveTo(R, 0); g.lineTo(R, cv.height); g.moveTo(0, R); g.lineTo(cv.width, R); g.stroke();
      // field of view wedge of the head right now
      const half = (s0.fov / 2) * Math.PI / 180;
      const a0 = h.yaw;
      g.fillStyle = 'rgba(245,180,0,0.10)';
      g.beginPath(); g.moveTo(R, R);
      for (let k = 0; k <= 16; k++) { const a = a0 - half + (2 * half * k) / 16; const [px, py] = toPx(Math.cos(a) * s0.range, Math.sin(a) * s0.range); g.lineTo(px, py); }
      g.closePath(); g.fill();
      // points (older = dimmer), colour by distance
      const keepMs = s0.keep > 0 ? s0.keep * 1000 : null;
      for (const p of pts.current) {
        const age = now - p.t;
        const alpha = keepMs ? Math.max(0, 1 - age / keepMs) : 0.9;
        if (alpha <= 0) continue;
        const [px, py] = toPx(p.x, p.y);
        const hue = Math.max(0, Math.min(200, (p.mm / s0.range) * 200));
        g.fillStyle = `hsla(${hue}, 85%, 58%, ${alpha.toFixed(3)})`;
        g.fillRect(px - 1.6 * dpr, py - 1.6 * dpr, 3.2 * dpr, 3.2 * dpr);
      }
      // the duck
      g.fillStyle = '#f5b400';
      g.beginPath(); g.arc(R, R, 7 * dpr, 0, Math.PI * 2); g.fill();
      g.strokeStyle = '#f5b400'; g.lineWidth = 2 * dpr;
      const L = (22 * dpr) / scale;                     // a short beak line showing where the head looks
      const [hx, hy] = toPx(Math.cos(a0) * L, Math.sin(a0) * L);
      g.beginPath(); g.moveTo(R, R); g.lineTo(hx, hy); g.stroke();
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, []);

  const h = heading();
  const bs = beams(frame, s);
  const valid = bs.filter((v) => v !== null);
  const nearest = valid.length ? Math.min(...valid) : null;
  const deg = (r) => `${(r * 180 / Math.PI).toFixed(0)}°`;
  const mini = frame && Array.isArray(frame.distance_mm) && frame.distance_mm.length === 64
    ? Array.from({ length: 64 }, (_, k) => {
      // show in the oriented layout
      const idx = [...Array(64).keys()].find((i) => { const [r, c] = orient(i, s.rot, s.mirror); return r * 8 + c === k; });
      const st0 = frame.status[idx], mm = frame.distance_mm[idx];
      const ok = (st0 === 5 || st0 === 9) && mm > 0;
      const t = ok ? Math.max(0, Math.min(1, mm / s.range)) : null;
      return t === null ? '#2a2e37' : `hsl(${t * 200}, 85%, ${58 - t * 20}%)`;
    }) : null;

  return html`<section class="lidar-page">
    <div class="lidar-head"><h1>ToF 라이다</h1>
      <p>머리 ToF(8 × 8)를 레이더처럼 위에서 본 지도로 그려요. 머리를 돌리거나 덕이 제자리에서 돌면 주변이 채워져요. 이 화면은 보기만 하고 덕을 움직이지 않아요.</p></div>
    <div class="lidar-wrap">
      <div class="board lidar-canvas-box"><canvas ref=${canvasRef} aria-label="ToF 라이다 지도"></canvas></div>
      <div class="board lidar-side">
        <div class="lidar-stat">
          <span>상태</span><b>${info.state === 'ready' ? `실시간 · ${info.hz.toFixed(1)} Hz` : info.reason || '기다리는 중'}</b>
          <span>가장 가까움</span><b>${nearest !== null ? `${nearest} mm` : '—'}</b>
          <span>머리 방향</span><b>${h.headOk ? deg(h.head) : '관절값 없음'}</b>
          <span>몸 방향</span><b>${!s.body ? '안 씀' : h.bodyOk ? deg(h.body) : '값 없음'}</b>
          <span>점 개수</span><b>${pts.current.length}</b>
        </div>
        ${mini ? html`<div><h3 style="margin-bottom:6px">지금 보이는 8 × 8</h3><div class="lidar-mini">${mini.map((c, i) => html`<i key=${i} style=${`background:${c}`}></i>`)}</div></div>` : null}
        <h3>보기 설정</h3>
        <label>지도 반경<select value=${s.range} onChange=${(e) => set('range', +e.target.value)}>
          ${[1000, 2000, 3000, 4000].map((v) => html`<option value=${v}>${v / 1000} m</option>`)}</select></label>
        <label>점 남기는 시간<select value=${s.keep} onChange=${(e) => set('keep', +e.target.value)}>
          ${[[2, '2초'], [8, '8초'], [30, '30초'], [0, '계속']].map(([v, t]) => html`<option value=${v}>${t}</option>`)}</select></label>
        <label>쓰는 줄<select value=${s.rows} onChange=${(e) => set('rows', e.target.value)}>
          ${[['mid', '가운데'], ['upper', '위쪽'], ['lower', '아래쪽'], ['all', '전부']].map(([v, t]) => html`<option value=${v}>${t}</option>`)}</select></label>
        <label>몸 회전 반영<input type="checkbox" checked=${s.body} onChange=${(e) => set('body', e.target.checked)} /></label>
        <h3>센서 방향 맞추기</h3>
        <label>회전<select value=${s.rot} onChange=${(e) => set('rot', +e.target.value)}>
          ${[0, 90, 180, 270].map((v) => html`<option value=${v}>${v}°</option>`)}</select></label>
        <label>좌우 반전<input type="checkbox" checked=${s.mirror} onChange=${(e) => set('mirror', e.target.checked)} /></label>
        <label>시야각 ${s.fov}°<input type="range" min="30" max="65" step="1" value=${s.fov} onInput=${(e) => set('fov', +e.target.value)} /></label>
        <p class="lidar-note">손을 덕의 왼쪽 앞에 대 보세요. 지도에서 왼쪽 위에 점이 찍히지 않으면 ‘회전’이나 ‘좌우 반전’을 바꿔 맞추세요.</p>
        <div class="lidar-btns">
          <button onClick=${() => { pts.current = []; }}>지우기</button>
          <a href="#/joy">🎮 조이스틱으로 머리 돌리기</a>
        </div>
      </div>
    </div>
  </section>`;
}
