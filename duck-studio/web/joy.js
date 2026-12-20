// [duck-patch] #/joy：全屏摇杆遥控（横屏两个大摇杆）。
// 跟总览里的「网页手柄」走同一条路：useVpad（pad.js）—— 同一个 seq 计数器、同一套 pad.op 指令、同一套安全规则
// （松手就停、离开页面 / 转后台 / 失焦全部松开、一次只有一个页面能遥控、实体手柄连着时只显示不发）。
// 这里只是换了个大界面：左摇杆 = 走路（前后、平移），右摇杆 = 转弯；头 / 身体模式下两个摇杆照 padd 的公式控制头和身体。
import { html, useState, useEffect } from './vendor/preact-htm.module.js';
import { useGetup } from './getup.js';
import { useVpad, nextSeq } from './pad.js';

const CSS = `
.joy { position:fixed; inset:0; z-index:60; display:grid; grid-template-rows:auto 1fr auto; gap:6px;
  padding:max(8px, env(safe-area-inset-top)) max(10px, env(safe-area-inset-right)) max(8px, env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
  background:#14161b; color:#eef0f4; user-select:none; -webkit-user-select:none; touch-action:none; overscroll-behavior:none; outline:none;
  font-family:system-ui,-apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif; }
.joy-top { display:flex; align-items:center; gap:8px; flex-wrap:wrap; font-size:13px; }
.joy-top a, .joy-top button.joy-ghost { color:#9aa0ae; text-decoration:none; background:none; border:1px solid #343844; border-radius:8px; padding:5px 9px; font:inherit; font-size:13px; }
.joy-pill { padding:4px 10px; border-radius:99px; background:#1f222a; color:#9aa0ae; white-space:nowrap; }
.joy-pill.ok { color:#3ccf7a; } .joy-pill.bad { color:#ff6b5e; } .joy-pill.warn { color:#ffb347; }
.joy-grow { flex:1; }
.joy-mid { display:grid; grid-template-columns:1fr minmax(170px, 250px) 1fr; align-items:center; min-height:0; }
.joy-zone { height:100%; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:6px; min-height:0; }
.joy-stick { --s:min(44vh, 30vw, 260px); width:var(--s); height:var(--s); border-radius:50%; position:relative; touch-action:none;
  background:radial-gradient(circle, #ffffff07 0 54%, #ffffff10 55% 100%); border:2px solid #343844; cursor:grab; }
.joy-stick::before, .joy-stick::after { content:""; position:absolute; background:#343844; pointer-events:none; }
.joy-stick::before { left:50%; top:12%; bottom:12%; width:1px; } .joy-stick::after { top:50%; left:12%; right:12%; height:1px; }
.joy-stick.h::before { opacity:.25; }
.joy-knob { --k:calc(var(--s) * .36); width:var(--k); height:var(--k); border-radius:50%; position:absolute; pointer-events:none;
  left:calc(50% - var(--k) / 2); top:calc(50% - var(--k) / 2); background:#f5b400; box-shadow:0 4px 14px #0009, inset 0 -4px 0 #0002;
  transition:transform .1s ease-out; z-index:1; }
.joy-stick.off { opacity:.45; cursor:not-allowed; }
.joy-stick.off .joy-knob { background:#6b6f7a; }
.joy-label { font-size:13px; color:#9aa0ae; text-align:center; }
.joy-read { font-size:12px; color:#9aa0ae; min-height:16px; font-variant-numeric:tabular-nums; }
.joy-center { display:flex; flex-direction:column; gap:8px; padding:0 4px; }
.joy button { font:inherit; color:#eef0f4; background:#1f222a; border:1px solid #343844; border-radius:12px; padding:10px 6px; font-size:14px; cursor:pointer; }
.joy button:active:not(:disabled) { transform:scale(.96); }
.joy button:disabled { opacity:.4; cursor:not-allowed; }
.joy button small { display:block; font-size:10px; color:#9aa0ae; margin-top:2px; line-height:1.2; }
.joy .joy-relax { background:#e5483b; border-color:#e5483b; color:#fff; font-weight:700; font-size:17px; padding:14px 6px; }
.joy .joy-on { background:#f5b400; border-color:#f5b400; color:#1d1d1f; font-weight:600; }
.joy-row3 { display:grid; grid-template-columns:repeat(3,1fr); gap:6px; }
.joy .joy-getup { background:#2f6fde; border-color:#2f6fde; color:#fff; font-weight:600; }
.joy-msg { font-size:12px; color:#9aa0ae; text-align:center; min-height:16px; }
.joy-msg.bad { color:#ff6b5e; }
.joy-bottom { display:flex; gap:6px; overflow-x:auto; padding-bottom:2px; }
.joy-bottom button { flex:1 0 92px; }
.joy-banner { font-size:12px; padding:6px 10px; border-radius:10px; background:#3a2a12; color:#ffcf87; }
.joy-rotate { display:none; position:fixed; inset:0; z-index:61; background:#14161b; color:#eef0f4; align-items:center; justify-content:center; text-align:center; font-size:18px; line-height:1.7; padding:24px; }
@media (orientation: portrait) and (max-width: 720px) { .joy-rotate { display:flex; } }
`;
if (typeof document !== 'undefined' && !document.getElementById('joy-css')) {
  const el = document.createElement('style');
  el.id = 'joy-css';
  el.textContent = CSS;
  document.head.appendChild(el);
}

const MODE_KO = { drive: '걷기', head: '머리', body: '몸' };
const LABELS = {
  drive: ['이동 · 위 앞 / 아래 뒤 / 좌우 옆걸음', '회전 · 좌우로 밀기'],
  head: ['머리 · 좌우 돌리기 / 위아래 끄덕', '목 숙이기 · 머리 기울이기'],
  body: ['몸 높이 · 위아래', '몸 기울이기 · 앞뒤좌우'],
};

function Stick({ side, vp, x, y, label, read, off }) {
  const R = 0.32;   // knob travel as a fraction of the base size
  const onDown = (e) => {
    const k = e.currentTarget.getBoundingClientRect().width * 0.36;   // drag this many px = full stick
    vp.stickDown(side, e, k, true);
  };
  return html`<div class="joy-zone">
    <div class=${`joy-stick${off ? ' off' : ''}`} onPointerDown=${onDown}
      onPointerMove=${(e) => vp.stickMove(side, e)} onPointerUp=${(e) => vp.stickUp(side, e)}
      onPointerCancel=${(e) => vp.stickUp(side, e)} onLostPointerCapture=${(e) => vp.stickUp(side, e)}>
      <div class="joy-knob" style=${`transform:translate(calc(${x} * var(--s) * ${R}), calc(${y} * var(--s) * ${R}))`}></div>
    </div>
    <div class="joy-label">${label}</div>
    <div class="joy-read">${read}</div>
  </div>`;
}

export function JoyPage({ st, pad, link }) {
  const vp = useVpad({ pad, st, link });
  const [err, setErr] = useState(null);
  const gu = useGetup({ st, pad, link });
  const m = pad?.motion || {};
  const v = pad?.virtual || {};
  const d = v.driver;
  const locked = !!(d && !d.mine);
  const lim = v.limits || {};
  const B = m.buttons || {};
  const a = vp.axes || {};
  const off = !vp.usable;

  useEffect(() => { if (!err) return undefined; const t = setTimeout(() => setErr(null), 6000); return () => clearTimeout(t); }, [err]);

  const op = async (args, timeout = 10000) => {
    setErr(null);
    const r = await link.cmd('pad.op', args, timeout);
    if (!r.ok) setErr(r.reason || r.error || '실패했어요');
    return r;
  };
  const main = (b) => {
    if (!b) return null;
    const press = () => {
      if (b.op === 'stand' && typeof st?.tilt_deg === 'number' && st.tilt_deg > 30
        && !window.confirm(`지금 누워 있어요(기울기 ${Math.round(st.tilt_deg)}°). 일어설 때 다리에 갑자기 힘이 들어가요. 잘 받쳐 들었나요?`)) return;
      op({ op: b.op });
    };
    const disabled = !b.ok || (b.op !== 'walk_stop' && locked);
    return html`<button class=${b.op === 'walk' ? 'joy-on' : ''} disabled=${disabled} title=${b.ok ? '' : b.why} onClick=${press}>
      ${b.label}${!b.ok && b.why ? html`<small>${b.why}</small>` : null}</button>`;
  };
  // mode chips reuse the pad picture's Y (north = head) / B (east = body) roles, so the backend handshake is identical
  const modeChip = (want) => {
    const cur = vp.mode;
    const role = want === 'drive' ? (cur === 'head' ? 'north' : cur === 'body' ? 'east' : null) : want === 'head' ? 'north' : 'east';
    return html`<button class=${cur === want ? 'joy-on' : ''} disabled=${off && want !== 'drive'}
      onPointerDown=${(e) => { if (role && cur !== want) vp.down(role, e); }}
      onPointerUp=${() => role && vp.up(role)} onPointerCancel=${() => role && vp.up(role)}>${MODE_KO[want]}</button>`;
  };
  const takeOver = () => {
    if (!window.confirm(`지금 ${d?.by || '다른 페이지'}에서 원격 조종 중이에요. 제어를 가져올까요?`)) return;
    op({ op: 'drive', on: true, force: true, seq: nextSeq() });
  };
  const fullscreen = async () => {
    try {
      if (!document.fullscreenElement) { await document.documentElement.requestFullscreen(); await screen.orientation?.lock?.('landscape'); }
      else await document.exitFullscreen();
    } catch { /* not allowed here (iOS Safari): fine */ }
  };

  // readouts: same formula as the backend (pad_drive.sticks_to_intent): y down is positive on the page
  const vmax = lim.v ?? 0.3, wmax = lim.w ?? 1.5;
  const dz = (q) => (Math.abs(q || 0) < 0.1 ? 0 : q);
  const vx = -dz(a.ly) * vmax, vy = -dz(a.lx) * vmax, wz = -dz(a.rx) * wmax;
  const leftRead = vp.mode === 'drive' && (vx || vy) ? `앞 ${vx.toFixed(2)} · 옆 ${vy.toFixed(2)} m/s` : '';
  const rightRead = vp.mode === 'drive' && wz ? `회전 ${wz.toFixed(2)} rad/s` : '';

  const live = st && st.robotd_ok !== false;
  const bat = st?.battery || {};
  const pct = typeof bat.pct === 'number' ? Math.round(bat.pct) : null;
  const msg = err ? { text: err, bad: true } : gu.result ? { text: gu.result.text, bad: !gu.result.ok } : vp.msg;
  const labels = LABELS[vp.mode] || LABELS.drive;

  return html`<div class="joy pd-zone" ...${vp.zoneProps}>
    <div class="joy-top">
      <a href="#/">← Studio</a>
      <b>🎮 조이스틱</b>
      <span class=${`joy-pill ${live ? 'ok' : 'bad'}`}>${live ? (m.posture_cn || '연결됨') : '덕 연결 안 됨'}</span>
      ${pct !== null ? html`<span class=${`joy-pill ${pct < 20 ? 'bad' : pct < 40 ? 'warn' : 'ok'}`}>🔋 ${pct}%${typeof bat.volts === 'number' ? ` · ${bat.volts.toFixed(1)} V` : ''}</span>` : null}
      ${d ? html`<span class=${`joy-pill ${d.mine ? 'ok' : 'warn'}`}>${d.mine ? '이 화면에서 조종 중' : `${d.by || '다른 페이지'}에서 조종 중`}</span>` : null}
      ${locked ? html`<button class="joy-ghost" onClick=${takeOver}>제어 가져오기</button>` : null}
      <span class="joy-grow"></span>
      <span class="joy-pill">${vp.kbOn ? '⌨ W A S D · Q E' : '화면을 누르면 키보드도 돼요'}</span>
      <button class="joy-ghost" onClick=${fullscreen}>전체 화면</button>
    </div>

    <div class="joy-mid">
      <${Stick} side="l" vp=${vp} x=${a.lx || 0} y=${a.ly || 0} label=${labels[0]} read=${leftRead} off=${off} />
      <div class="joy-center">
        <button class="joy-relax" onClick=${(e) => { e.currentTarget.blur(); vp.estop(); }}>⛔ 토크 해제</button>
        <div class="joy-row3">${main(B.stand)}${main(B.walk)}${main(B.sit)}</div>
        <button class="joy-getup" disabled=${!!gu.status || locked || !gu.lying} title=${gu.lying ? '' : '누워 있을 때만 눌러요(기울기 45° 이상)'}
          onClick=${gu.run}>🙃 일어나기${gu.status ? html`<small>${gu.status}</small>` : !gu.lying ? html`<small>넘어졌을 때만</small>` : null}</button>
        <div class="joy-row3">${modeChip('drive')}${modeChip('head')}${modeChip('body')}</div>
        ${vp.mirror ? html`<div class="joy-banner">실제 게임패드가 연결돼 있어서 화면 스틱은 표시만 해요.</div>` : null}
        <div class=${`joy-msg${msg?.bad ? ' bad' : ''}`} role="status">${msg?.text || (off && !vp.mirror ? '덕 상태를 기다리는 중이에요' : '')}</div>
      </div>
      <${Stick} side="r" vp=${vp} x=${a.rx || 0} y=${vp.mode === 'drive' ? 0 : (a.ry || 0)} label=${labels[1]} read=${rightRead} off=${off} />
    </div>

    <div class="joy-bottom">
      ${(m.skills || []).map((s) => html`<button disabled=${!s.ok || locked} title=${s.ok ? `robot.do ${s.name}` : s.why}
        onClick=${() => { if (s.name === 'roulade' && !window.confirm('앞구르기는 세게 넘어지는 동작이에요. 매트 위인가요?')) return; op({ op: 'skill', name: s.name }); }}>
        ${s.label}</button>`)}
      ${(m.sounds || []).slice(0, 3).map((s) => html`<button disabled=${!s.ok} title=${s.ok ? `robot.sound ${s.tag}` : s.why}
        onClick=${() => op({ op: 'sound', tag: s.tag })}>🔊 ${s.label}</button>`)}
    </div>
    <div class="joy-rotate">📱↻<br />휴대폰을 가로로 돌려 주세요<br /><a href="#/" style="color:#9aa0ae">← Studio로 돌아가기</a></div>
  </div>`;
}
