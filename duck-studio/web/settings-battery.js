// 设置页的「电池」一栏（battery-plan.md v2 §4）：型号（2S 锂电 / 台架电源）、提醒线、红线、负载电压线、读数校准
// （带「我量了电池电压」）、提示音、保养提示。设置存在鸭子上（state 目录的 battery-settings.json，后端 battery.op 校验），
// 存了马上生效。只警告：这里没有任何让鸭子动的东西。
import { html, useState, useEffect } from './vendor/preact-htm.module.js';
import { loadMute, saveMute } from './battery.js';
import { Stepper } from './stepper.js';

const f2 = (v) => (typeof v === 'number' && isFinite(v) ? v.toFixed(2) : '—');
const sign = (v) => (typeof v === 'number' && isFinite(v) ? `${v >= 0 ? '+' : ''}${v.toFixed(2)}` : '—');
const CLS = { rest: '토크 해제', light: '서 있음 / 앉아 있음', heavy: '걷기 / 동작 중' };

const CSS = `
.bset { padding: 16px 20px; display: flex; flex-direction: column; gap: 12px; }
.bset h2 { margin: 0; font-size: 15px; font-weight: 600; }
.bset .now { font-size: 13px; color: var(--text-2); }
.bset .row { display: grid; grid-template-columns: 120px 1fr; gap: 6px 14px; align-items: center; }
.bset .row > label, .bset .row > .k { font-size: 14px; }
.bset .note { grid-column: 2; font-size: 13px; line-height: 1.55; color: var(--text-2); }
.bset input[type=number] { width: 96px; height: 32px; padding: 0 8px; border: 1px solid #D2D2D7; border-radius: 8px; font: inherit; font-size: 15px; }
.bset .radio { display: flex; flex-wrap: wrap; gap: 4px 18px; }
.bset .radio label { display: flex; align-items: center; gap: 8px; height: 32px; font-size: 14px; }
.bset .btn { height: 34px; padding: 0 16px; border: 0; border-radius: 999px; background: #E5E5EA; font: inherit; font-size: 14px; cursor: pointer; }
.bset .btn.primary { background: var(--blue); color: #FFF; }
.bset .btn:disabled { opacity: .45; cursor: default; }
.bset .msg { font-size: 13px; line-height: 1.55; }
.bset .msg.bad { color: var(--danger); }
.bset .msg.ok { color: var(--ok); }
.bset .tips { margin: 0; padding-left: 18px; font-size: 13px; line-height: 1.65; color: var(--text-2); }
.bset .cal { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
@media (max-width: 560px) { .bset .row { grid-template-columns: 1fr; } .bset .note { grid-column: 1; } }
`;
if (!document.getElementById('bset-css')) {
  const s = document.createElement('style');
  s.id = 'bset-css';
  s.textContent = CSS;
  document.head.appendChild(s);
}

export function BatterySettings({ link, st }) {
  const [data, setData] = useState(null);         // 后端给的：settings、defaults、ranges、presets
  const [form, setForm] = useState(null);
  const [msg, setMsg] = useState(null);           // {kind, text}
  const [busy, setBusy] = useState(false);
  const [meter, setMeter] = useState('');
  const [cal, setCal] = useState(null);           // calibrate 的回执
  const [muted, setMuted] = useState(loadMute());

  const load = async () => {
    await link.whenOpen();
    const r = await link.cmd('battery.op', { op: 'get' }, 8000);
    if (r.ok) { setData(r.data); setForm({ ...r.data.settings }); } else setMsg({ kind: 'bad', text: `배터리 설정을 읽을 수 없어요: ${r.reason || r.error}` });
  };
  useEffect(() => { load(); }, []);

  if (!form) {
    return html`<div class="board bset" aria-label="배터리"><h2>배터리</h2><div class="now">${msg ? msg.text : '읽는 중…'}</div></div>`;
  }
  const s0 = data.settings, rg = data.ranges || {};
  const bench = form.preset === 'bench';
  const dirty = Object.keys(s0).some((k) => s0[k] !== form[k]);
  const b = st?.battery || {};
  const set = (k, v) => { setForm({ ...form, [k]: v }); setMsg(null); };
  const num = (k, step, unit) => html`<${Stepper} value=${form[k]} min=${rg[k]?.[0]} max=${rg[k]?.[1]} step=${step}
    aria-label=${k} unit=${unit} onChange=${(v) => set(k, v)} />`;

  const save = async (values) => {
    setBusy(true);
    const r = await link.cmd('battery.op', { op: 'set', values }, 8000);
    setBusy(false);
    if (r.ok) { setData(r.data); setForm({ ...r.data.settings }); setMsg({ kind: 'ok', text: '저장했어요. 바로 적용돼요' }); setCal(null); return true; }
    setMsg({ kind: 'bad', text: `저장하지 못했어요: ${r.reason || r.error}` });
    return false;
  };
  const measure = async () => {
    const v = Number(meter);
    setCal(null);
    setMsg(null);
    const r = await link.cmd('battery.op', { op: 'calibrate', measured_v: meter === '' ? null : v }, 8000);
    if (!r.ok) { setCal({ ok: false, reason: r.reason || r.error }); return; }
    setCal(r.data);
  };

  const now = b.mode === 'no_data' ? '현재 서보 전압을 읽을 수 없어요'
    : b.mode === 'estimating' ? '현재: 추정 중'
      : `현재: 서보 읽기값 ${f2(b.volts)} V (${CLS[b.cls] || '상태 알 수 없음'})${bench || b.mode === 'bench' ? '' : `, 잔량 약 ${b.pct ?? '—'}%`}`;
  return html`<div class="board bset" aria-label="배터리">
    <h2>배터리</h2>
    <div class="now num">${data.presets?.[s0.preset] || s0.preset} · ${s0.preset === 'bench' ? '전압만 표시' : '범용 조회표'} · 보정 ${sign(s0.cal_offset_v)} V　${now}</div>

    <div class="row">
      <span class="k">종류</span>
      <div class="radio">
        ${Object.entries(data.presets || {}).map(([k, label]) => html`<label>
          <input type="radio" name="bat-preset" value=${k} checked=${form.preset === k} onChange=${() => set('preset', k)} /> ${label}</label>`)}
      </div>
      <div class="note">${bench
        ? '벤치 전원 (가변 전원 공급): 전압만 표시하고 퍼센트나 잔량은 계산하지 않아요. 전압이 30초 연속으로 아래 부하 전압선보다 낮으면 똑같이 알려요 (전원이 전류 제한에 걸리거나 선이 너무 가늘면 전압이 떨어져요)'
        : 'HD-1910은 최대 8.4 V라서 2S만 쓸 수 있어요. 잔량은 서보 전압을 조회표로 추정한 값이라 (배터리 게이지 없음) 오차가 약 ±15%이고, 보정하지 않으면 보수적으로 (실제보다 낮게) 표시돼요'}</div>
    </div>

    ${bench ? null : html`
    <div class="row">
      <label>알림선 (노랑)</label>
      <span>${num('warn_pct', 1, '%')}</span>
      <div class="note">기본값 ${data.defaults.warn_pct}%. 조회표의 30%는 예전 메인 프로그램 직선 계산의 30%보다 전압이 높아서 (7.42 V 대 7.08 V) 노란 막대가 예전보다 일찍 켜져요</div>
    </div>
    <div class="row">
      <label>빨간선</label>
      <span>${num('red_pct', 1, '%')}</span>
      <div class="note">기본값 ${data.defaults.red_pct}%, 알림선보다 최소 5% 낮아야 해요. 빨간선에 닿아도 계속 서고 걸을 수 있으며, 알림만 해요</div>
    </div>`}
    <div class="row">
      <label>부하 전압선</label>
      <span>${num('load_floor_v', 0.1, 'V')}</span>
      <div class="note">기본값 ${data.defaults.load_floor_v} V (셀당 3.45 V). 전압이 30초 연속으로 이보다 낮으면 가장 눈에 띄는 알림을 띄워요</div>
    </div>
    <div class="row">
      <label>읽기값 보정</label>
      <span>${num('cal_offset_v', 0.01, 'V')}</span>
      <div class="note">배터리 단자 전압 − 서보 읽기값, 기본값 0. 서보 15개마다 ±0.1 V 편차가 있어 전체적으로 조금 낮게 읽힐 수 있어요</div>
    </div>
    <div class="row">
      <span class="k">배터리 전압 직접 측정</span>
      <div class="cal">
        <${Stepper} value=${meter} min=${6} max=${9} step=${0.01} placeholder="7.62" aria-label="멀티미터 읽기값" unit="V"
          onChange=${(v) => { setMeter(v); setCal(null); }} />
        <button class="btn" type="button" disabled=${meter === ''} onClick=${measure}>계산하기</button>
      </div>
      <div class="note">먼저 덕을 토크 해제하고 30초 이상 가만히 둔 뒤, 멀티미터로 HAT의 배터리 입력 단자를 재서 입력하면 읽기값 보정을 자동으로 계산해요.
        가변 전원을 쓸 때는 전원 화면의 전압과 여기 값을 비교해도 돼요 (덕이 움직이지 않을 때)</div>
      ${cal ? html`<div class=${'note msg ' + (cal.ok ? '' : 'bad')}>${cal.reason}
        ${cal.ok ? html`<div style="margin-top:6px"><button class="btn primary" type="button" disabled=${busy}
          onClick=${() => save({ cal_offset_v: cal.offset })}>${cal.confirm ? '확인, ' : ''}이 값으로 보정 (${sign(cal.offset)} V)</button></div>` : null}</div>` : null}
    </div>

    <div class="row">
      <span class="k">알림음</span>
      <label style="font-size:14px"><input type="checkbox" checked=${!muted}
        onChange=${(e) => { const m = !e.target.checked; setMuted(m); saveMute(m); }} /> 빨간선 아래이거나 전압이 아주 낮으면 소리 한 번 울리기</label>
      <div class="note">열려 있는 웹페이지에서만 울려요 (페이지를 닫으면 들리지 않아요). IMU 페이지의 음소거 스위치와 같은 설정이에요</div>
    </div>

    <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px">
      <button class="btn primary" type="button" disabled=${!dirty || busy} onClick=${() => save(form)}>저장</button>
      <button class="btn" type="button" disabled=${busy} onClick=${() => { setForm({ ...data.defaults }); setMsg(null); }}>기본값 복원</button>
      ${msg ? html`<span class=${'msg ' + msg.kind}>${msg.text}</span>` : null}
    </div>

    <ul class="tips">
      ${bench ? null : html`<li>경고만 해요: 배터리가 다 돼도 덕은 스스로 멈추지 않으니, 다 쓰면 전원을 끄고 배터리를 빼세요 (토크 해제 상태로 두어도 전력을 써요). 끄는 걸 잊으면 배터리가 과방전되고,
        보호 회로가 (있다면) 약 5 V에서 전원을 끊어 보드도 함께 꺼져요</li>
      <li>다 쓰면 빨리 충전하세요. 오래 안 쓸 때는 절반 정도 (약 7.4–7.6 V) 충전해 보관하세요</li>`}
      <li>설정은 덕에 저장돼요 (${data.path}). 다른 컴퓨터나 휴대폰에서도 똑같이 적용돼요</li>
    </ul>
  </div>`;
}
