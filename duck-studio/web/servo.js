// 舵机页：servo-web 整个收进 Studio（用户 10-18：「舵机这个工具就是把外部的工具合进去，一模一样」）。
//
// 布局（用户 10-18：「布局写得不好」「每个都没对齐乱乱的」「单颗中位校准就够了，别的用不上」）：
// - 左边：3D 固定在屏幕上（往下滚也不跑），下面一张「常用」卡：一键校准、撤销、去官方姿势、全部保持 / 松开、停；
// - 右边：15 颗按左腿 / 右腿 / 头颈分三组，所有行同一套固定列宽、有表头，上下对齐；
//   点一行才展开电压、负载、电流、偏移、P/D、方向 ±；
// - 最下面折叠的「更多」：运动方式、存的姿态、高级工具（导出寄存器、改 ID……）、日志。
// 没接管总线时数据来自主程序，只能看；点「开始调舵机」才由 Studio 接管总线（主程序停、手柄不能用）。
// 后端是 studio/servo_ops.py（照搬 servo-web 的 server.py）。
import { html, Component, useState, useEffect, useRef, useCallback } from './vendor/preact-htm.module.js';
import { Duck3D, JOINT_NAMES } from './duck3d.js';
import { drawServoLabels } from './labels.js';
import { TwoStep } from './confirm.js';
import { Stepper } from './stepper.js';

// 官方参考姿势：microduck_rl scene.xml 的关键帧（servo-web 同一份），弧度、模型约定，按 JOINT_NAMES 顺序。
const POSES = {
  zero: { label: '영점', rad: Array(15).fill(0) },
  stand: { label: '서기', rad: [0, -0.0873, -0.4579, -0.0049, 0.453, 0.3491, 0.3491, 0, 0, 0, 0, 0.0873, 0.4579, 0.0049, -0.453] },
  sit: { label: '앉기', rad: [0, 0, -0.5236, 1.0472, 0, 0.5, 1.6, 0, 0, 0, 0, 0, 0.5236, -1.0472, 0] },
  fold: { label: '접기', rad: [0, 0, 1.57, 1.57, 0, 1, 1, 0, 0, 0, 0, 0, -1.57, -1.57, 0] },
};
const IDS = [20, 21, 22, 23, 24, 30, 31, 32, 33, 34, 10, 11, 12, 13, 14];       // = JOINT_NAMES 的顺序
const ID_OF = Object.fromEntries(JOINT_NAMES.map((n, i) => [n, IDS[i]]));
const NAME_OF = Object.fromEntries(IDS.map((id, i) => [id, JOINT_NAMES[i]]));
const GROUP_OF = (id) => (id >= 30 ? 'H' : id >= 20 ? 'L' : 'R');
const SEL_COLOR = { R: '#E5484D', L: '#2F7CF6', H: '#F5B400' };
const GROUPS = [['L', '왼쪽 다리', '20–24'], ['R', '오른쪽 다리', '10–14'], ['H', '머리·목', '30–34']];
const DANGER = { 5: 'ID: 바꾸면 ID가 겹칠 수 있어요. 버스에 이 서보 하나만 연결하고 바꾸세요', 6: '보드레이트: 바꾸면 통신이 끊겨요', 8: '응답 레벨: 0으로 바꾸면 쓰기 명령에 응답하지 않아요',
  9: '최소 각도 제한', 11: '최대 각도 제한', 19: '언로드 조건(보호 스위치): 끄면 과열·과전류 때 자동으로 토크 해제되지 않아요', 33: '동작 모드: 속도 모드로 바꾸면 서보가 계속 돌아요' };
const REGS = [[41, '가속도', 1, 'SRAM'], [46, '운행 속도', 2, 'SRAM'], [48, '토크 제한', 2, 'SRAM'],
  [50, '위치 루프 P(동작 중)', 1, 'SRAM'], [51, '위치 루프 D(동작 중)', 1, 'SRAM'], [21, '위치 루프 P', 1, 'EEPROM'],
  [22, '위치 루프 D', 1, 'EEPROM'], [23, '위치 루프 I', 1, 'EEPROM'], [13, '최고 온도 상한', 1, 'EEPROM'], [19, '언로드 조건', 1, 'EEPROM'],
  [28, '보호 전류', 2, 'EEPROM'], [9, '최소 각도 제한', 2, 'EEPROM'], [11, '최대 각도 제한', 2, 'EEPROM'], [8, '응답 레벨', 1, 'EEPROM'],
  [33, '동작 모드', 1, 'EEPROM'], [5, 'ID', 1, 'EEPROM'], [6, '보드레이트', 1, 'EEPROM'], [7, '응답 지연(예약 주소)', 1, 'EEPROM']];

const fmt = (v, d = 0) => (typeof v === 'number' && isFinite(v) ? v.toFixed(d) : '—');
const sign = (v, d = 1) => (typeof v === 'number' ? `${v > 0 ? '+' : ''}${v.toFixed(d)}` : '—');
let calibHandler = null;      // ServoPage 设置：各处的「中位校准」都走同一个预览对话框

// ---------------- 3D ----------------

function ServoStage({ sv, pose, setPose, selected, onSelect }) {
  const boxRef = useRef(null), canvasRef = useRef(null), duckRef = useRef(null);
  const [ready, setReady] = useState(false);
  const [moved, setMoved] = useState(false);

  useEffect(() => {
    const d = new Duck3D(canvasRef.current, { view: 'front', centerX: 0.5, centerY: 0.52, fill: 0.82 });
    duckRef.current = d;
    d.onUserMove = () => setMoved(true);
    d.onPick = (name) => ID_OF[name] && onSelect(ID_OF[name]);
    d.load('model/').then(() => setReady(true)).catch(() => {});
    return () => d.dispose();
  }, []);

  // 实时：读数换成弧度（方向 ×（读数 − 2048）× 2π / 4096）；参考姿势：官方关键帧
  useEffect(() => {
    const d = duckRef.current;
    if (!d || !ready) return;
    if (pose === 'live') {
      if (!sv?.rows?.length) return;
      d.setJoints(sv.rows.map((r) => (r.raw == null ? 0 : r.dir * (r.raw - 2048) * 2 * Math.PI / 4096)));
    } else {
      d.setJoints(POSES[pose].rad);
    }
    d.setGravity(null);
  }, [sv, pose, ready]);

  useEffect(() => {
    if (!ready) return;
    duckRef.current.select(selected ? NAME_OF[selected] : null, selected ? SEL_COLOR[GROUP_OF(selected)] : null);
  }, [selected, ready]);

  useEffect(() => {
    if (!ready || pose !== 'zero') return undefined;
    return drawServoLabels(duckRef.current, boxRef.current);
  }, [ready, pose]);

  return html`<div class="sv-stage" ref=${boxRef}>
    <canvas ref=${canvasRef}></canvas>
    <div class="sv-poses" role="tablist" aria-label="3D 보기">
      ${[['live', '실시간'], ...Object.entries(POSES).map(([k, p]) => [k, p.label])].map(([k, label]) =>
        html`<button role="tab" aria-selected=${pose === k} class=${pose === k ? 'on' : ''} onClick=${(e) => { e.currentTarget.blur(); setPose(k); }}>${label}</button>`)}
    </div>
    ${!ready ? html`<span class="sv-loading">3D 모델 불러오는 중…</span>` : null}
    <span class="sv-note">${pose !== 'live' ? '참고 자세 · 덕의 현재 모습이 아니에요' : '드래그로 시점 회전 · 서보를 눌러 선택'}</span>
    ${moved ? html`<button class="reset-view" onClick=${(e) => { e.currentTarget.blur(); duckRef.current?.resetView(); setMoved(false); }}>시점 초기화</button>` : null}
  </div>`;
}

// 页头一行「软硬：P5 · D0 · 限力 1000（跟主程序一样 · 来源）」（用户 10-19：上力的 P/D/限力跟主程序一样）。
// 手动在寄存器面板改过、或者有上着力但不一样的，后面标黄说一句。后端 servo_ops.gains_view
function GainsLine({ g }) {
  const man = g.manual || [], off = g.differ_on || [];
  return html`<div class="sv-sub sv-gains" title=${g.detail + (g.warn ? '\n' + g.warn : '')}>
    강성: P${g.kp} · D${g.kd} · 토크 제한 ${g.limit} (메인 프로그램과 같음 · ${g.source})${
    g.warn ? html` · <span class="sv-warn">파라미터 파일이 올바르지 않아 메인 프로그램 기본값을 써요(로그 확인)</span>` : null}${
    man.length ? html` · <span class="sv-warn">수동으로 바꿔서 메인 프로그램과 달라요: ${man.map((m) => `#${m.id} ${m.what || '레지스터'}=${m.value}(레지스터 ${m.addr})`).join(', ')}</span>`
      : off.length ? html` · <span class="sv-warn">${off.map((i) => '#' + i).join(' ')} 토크가 켜져 있지만 강성이 달라요(풀었다가 다시 유지하면 이 값으로 바뀌어요)</span>` : null}
  </div>`;
}

function Why() {
  return html`<section class="board sv-card sv-why">
    <h3>왜 사람이 직접 자세를 잡고 영점을 맞춰야 하나요</h3>
    <ol>
      <li>서보마다 엔코더가 있고, 한 바퀴가 0–4095, 모두 4096칸이에요. 서보 혼은 톱니 단위로 끼우기 때문에 서보마다 끼워진 각도가 다르고, 톱니 한두 개 차이로도 몇 도씩 달라져요.</li>
      <li><b>캘리브레이션</b>은 위 그림처럼 덕을 공식 영점 자세(다리 펴기, 머리 정면, 부리 닫기)로 맞춘 뒤, 각 서보에 ‘지금 이 위치가 <b>2048</b>’이라고 알려 주고 서보에 저장하는 거예요.</li>
      <li>캘리브레이션 후에는 2048을 읽으면 그 관절이 정확히 영점에 있다는 걸 알 수 있어요. 공식 프로그램, 학습된 걷기 정책, Studio 모두 <b>2048을 0으로</b> 삼아 각도를 계산해요.</li>
      <li>캘리브레이션이 틀리면 정책은 다리가 곧다고 생각하지만 실제로는 몇 도 굽어 있어요. 걸을 때 기울거나 바닥에 끌리고 쉽게 넘어져요.</li>
      <li>로봇은 부품이 어떻게 조립됐는지 스스로 알 수 없어서 사람이 공식 영점에 맞춰 자세를 잡아 줘야 해요. 그래서 이 단계는 사람이 해야 해요.</li>
    </ol>
  </section>`;
}

// ---------------- 15 颗：同一套列宽，上下对齐 ----------------

function commDot(r) {
  const c = r.comm || {};
  const tip = c.asked == null
    ? `누적 손실 ${c.missed}회 · 현재 연속 손실 ${c.streak}회 (메인 프로그램 집계)`
    : `요청 ${c.asked} · 응답 ${c.ok} · 손실 ${c.missed} · 최대 연속 손실 ${c.max_streak}${c.alarm ? ` · 경보 ${c.alarm}` : ''}`;
  const kind = !r.fresh || c.streak >= 3 ? 'bad' : c.asked != null && c.missed > 0 && c.missed / Math.max(c.asked, 1) > 0.01 ? 'warn' : 'ok';
  return html`<span class=${'sv-dot ' + kind} title=${tip}></span>`;
}

function tempClass(r) {
  if (typeof r.temp !== 'number' || typeof r.temp_limit !== 'number' || !r.temp_limit) return '';
  if (r.temp >= r.temp_limit) return 'bad';
  if (r.temp >= r.temp_limit - 10) return 'warn';
  return '';
}

function Row({ r, open, selected, onSelect, op, follow, setHint }) {
  const [drag, setDrag] = useState(null);           // 拖动中的滑块值；松手 0.6 秒后回到实际读数
  const last = useRef(0), release = useRef(null);
  const send = (v, force) => {
    if (!open) return;
    if (r.torque !== 1) { setHint(`${r.id} ${r.cn} 토크가 꺼져 있어요: 슬라이더를 끌어도 서보가 움직이지 않아요(먼저 ‘유지’를 켜세요)`); return; }
    const now = performance.now();
    if (!force && now - last.current < 50) return;   // 每 50 ms 最多发一次
    last.current = now;
    op({ op: 'goal', id: r.id, pos: v }, 3000, true);
  };
  const onInput = (e) => { const v = +e.target.value; setDrag(v); clearTimeout(release.current); if (follow) send(v, false); };
  const onDone = (e) => { const v = +e.target.value; send(v, true); clearTimeout(release.current); release.current = setTimeout(() => setDrag(null), 600); };
  const val = drag ?? r.raw ?? 2048;
  const stop = (e) => e.stopPropagation();
  const c = r.comm || {};
  return html`<div class=${'sv-row' + (r.fresh ? '' : ' stale') + (selected ? ' sel ' + r.group : '')} onClick=${() => onSelect(selected ? null : r.id)}>
    <span class=${'sv-id ' + r.group}>${r.id}</span>
    <span class="sv-name" title=${r.en}>${r.cn}</span>
    <input class="sv-slider" type="range" min="0" max="4095" step="1" value=${val} disabled=${!open}
      aria-label=${`${r.cn} 목표 위치`} onClick=${stop} onInput=${onInput} onChange=${onDone} />
    <span class="num r">${fmt(drag ?? r.raw)}</span>
    <span class="num r sv-deg">${r.deg == null ? '—' : sign(r.deg) + '°'}</span>
    <span class=${'num r ' + tempClass(r)} title=${r.temp_limit ? `이 서보의 온도 상한 ${r.temp_limit} °C` : ''}>${fmt(r.temp)}°C</span>
    <label class=${'sv-switch' + (r.torque === 1 ? ' on' : '')} onClick=${stop} title=${r.torque === 1 ? '유지 중: 누르면 풀어요' : '풀림: 누르면 유지(현재 위치에 맞춘 뒤 토크를 켜서 튀지 않아요)'}>
      <input type="checkbox" checked=${r.torque === 1} disabled=${!open}
        onChange=${(e) => op({ op: 'torque', on: e.target.checked ? 1 : 0, ids: [r.id] })} />
      <span>${r.torque === 1 ? '유지' : '풀림'}</span>
    </label>
    <button class="sv-mini" disabled=${!open} onClick=${(e) => { stop(e); calibHandler && calibHandler(String(r.id)); }}
      title="중앙 보정: 이 서보의 현재 위치를 영점 2048로 설정하고, 보정 후 자동으로 유지해요">중앙</button>
    ${commDot(r)}
    ${selected ? html`<div class="sv-more num" onClick=${stop}>
      <span>전압 <b>${fmt(r.volt, 1)} V</b></span><span>부하 <b>${fmt(r.load)}</b></span>
      ${r.current_ma != null ? html`<span>전류 <b>${fmt(r.current_ma)} mA</b></span>` : null}
      ${r.offset != null ? html`<span title="레지스터 31: 서보에 저장된 영점 오프셋">오프셋 <b>${r.offset}</b></span>` : null}
      ${r.p_run != null ? html`<span title=${`동작 중 P / D / 토크 제한(RAM 50 / 51 / 48 읽기. 토크를 켜기 전에 Studio가 메인 프로그램과 같게 써요. 노란색 = 다름). EEPROM에 저장된 P / D(21 / 22): ${r.p ?? '?'} / ${r.d ?? '?'}`}>P/D/토크 제한 <b class=${r.gains_ok === false ? 'warn' : ''}>${r.p_run}/${r.d_run}/${r.limit ?? '?'}</b></span>`
        : r.p != null ? html`<span title="위치 루프 P / D(레지스터 21 / 22)">P/D <b>${r.p}/${r.d}</b></span>` : null}
      <span>통신 <b>손실 ${c.missed ?? 0}${c.asked != null ? ` / 요청 ${c.asked}` : ''}</b></span>
      ${r.status ? html`<span class="sv-alarm">상태 비트 ${r.status}</span>` : null}
      <span class="sv-spacer"></span>
      <span>방향</span><button class="sv-mini" disabled=${!open} onClick=${() => op({ op: 'set_dir', id: r.id, dir: -r.dir })}
        title="방향 ±: 읽은 값이 커질 때 모델에서 어느 방향인지(표시와 변환에만 영향, 서보는 움직이지 않아요)">${r.dir > 0 ? '+1' : '−1'}</button>
    </div>` : null}
  </div>`;
}

// 舵机数据每秒推 10 次：这一行显示的东西没变就不重画（15 行带滑块，整页重画会让 3D 转起来卡）
const rowSig = (p) => { const r = p.r, c = r.comm || {};
  return [r.raw, r.deg, r.volt, r.temp, r.load, r.current_ma, r.torque, r.fresh, r.dir, r.offset, r.p, r.d, r.status,
    r.p_run, r.d_run, r.limit, r.gains_ok, c.missed, c.streak, p.open, p.selected, p.follow].join('|'); };
class RowPure extends Component {
  shouldComponentUpdate(next) { return rowSig(next) !== rowSig(this.props) || next.op !== this.props.op; }
  render(props) { return html`<${Row} ...${props} />`; }
}

function ServoList({ sv, open, selected, onSelect, op, follow, setHint }) {
  const rows = sv.rows || [];
  return html`<section class="board sv-list">
    <div class="sv-row sv-headrow"><span></span><span>서보</span><span>위치(드래그)</span><span class="r">읽은 값</span><span class="r">각도</span>
      <span class="r">온도</span><span>토크</span><span></span><span></span></div>
    ${GROUPS.map(([g, label, range]) => {
      const gr = rows.filter((r) => r.group === g);
      const hold = gr.filter((r) => r.torque === 1).length;
      return html`<div class="sv-group">
        <div class="sv-grouphead"><span class=${'sv-gdot ' + g}></span>${label}<span class="sv-small">${range}</span>
          ${hold ? html`<span class="sv-hold-n">유지 ${hold}</span>` : null}</div>
        ${gr.map((r) => html`<${RowPure} key=${r.id} r=${r} open=${open} selected=${r.id === selected} onSelect=${onSelect}
          op=${op} follow=${follow} setHint=${setHint} />`)}
      </div>`;
    })}
  </section>`;
}

// ---------------- 常用（3D 下面） ----------------

// 选一颗舵机的下拉框：跟 3D、表格联动（哪边选了，另外两边都跟着变）
function ServoPick({ selected, onSelect, rows }) {
  return html`<select class="sv-pick" value=${selected ?? ''} onChange=${(e) => onSelect(e.target.value === '' ? null : +e.target.value)}>
    <option value="">서보 선택</option>
    ${GROUPS.map(([g, label]) => html`<optgroup label=${label}>${(rows || []).filter((r) => r.group === g).map((r) =>
      html`<option value=${r.id}>${r.id} · ${r.cn}</option>`)}</optgroup>`)}
  </select>`;
}

// 照 servo-web 顶上那一排（用户 10-18：「跟 servo-web 一样，左边 3D、右边各种功能，对齐」）
function Toolbar({ open, op, link, motion, setMotion, idle, setIdle, follow, setFollow, poses, setHint, syncSliders, main }) {
  const ms = { seconds: motion.seconds, mode: motion.mode, acc: motion.acc };
  // 存的姿态里名字带这个词的（实机调好的）优先；站姿没有就用官方站姿
  const named = (word) => poses.find((p) => p.name.includes(word));
  const goNamed = (word, fallbackKey) => {
    const p = named(word);
    if (p) op({ op: 'go_pose', file: p.file, ...ms });
    else if (fallbackKey) op({ op: 'official', key: fallbackKey, ...ms });
    else setHint(`‘${word}’라는 이름의 자세가 아직 없어요: 먼저 자세를 잡고 ‘더보기’에서 ‘${word}’라는 이름으로 저장하세요`);
  };
  return html`<div class="sv-toolbar">
    <button class="btn-ok" disabled=${!open} onClick=${() => op({ op: 'torque', on: 1 })} title="현재 위치에 맞춘 뒤 토크를 켜서 튀지 않아요">전체 토크 켜기</button>
    <button class="btn-danger" disabled=${!open} onClick=${(e) => { e.currentTarget.blur(); link.cmd('relax', {}, 7000); }}
      title="이 페이지의 비상 정지(스페이스 키도 같아요): 15개 모두 토크 해제하고 다시 읽어 확인해요. 해제 후에는 자동으로 토크가 켜지지 않아요. ‘전체 토크 켜기’나 ‘유지’를 직접 누르면 복구돼요">전체 토크 끄기</button>
    <button class="btn-light" onClick=${syncSliders}>슬라이더를 현재 위치로</button>
    <button class="btn-light" disabled=${!open} onClick=${() => op({ op: 'official', key: 'zero', ...ms })}
      title="영점 = 다리 펴기, 발판 수직, 머리 정면, 부리 닫기. 공식 정의상 이때 모든 서보가 2048이에요">전체 영점으로(2048)</button>
    <button class="btn-light" disabled=${!open} onClick=${() => goNamed('站姿', 'stand')}
      title="저장된 자세 중 이름에 ‘站姿’가 들어간 것(실기에서 맞춘 것). 없으면 공식 서기 자세">서기 자세</button>
    <button class="btn-light" disabled=${!open} onClick=${() => goNamed('缩起来', null)} title="저장된 자세 중 이름에 ‘缩起来’가 들어간 것">웅크리기</button>
    <button class="btn-light" disabled=${!open} onClick=${async () => { const r = await op({ op: 'idle', on: !idle }); if (r.ok) setIdle(!idle); }}
      title="머리 랜덤 작은 동작: 고개 갸웃, 좌우 흔들기, 끄덕이기, 부리 벌리기, 좌우 보기. 30–34만 움직여요">${idle ? '⏹ 생동감 끄기' : '🦆 생동감'}</button>
    <button class="btn-light" disabled=${!open} onClick=${() => op({ op: 'scan', ids: '20-24,30-34,10-14' })}>다시 스캔</button>
    <button class="btn-stop" disabled=${!open} onClick=${() => op({ op: 'stop' })} title="진행 중인 전환과 생동감 동작을 끊고 그 자리에 멈춰요">정지</button>
    <span class="sv-inline">소요 시간 <${Stepper} value=${motion.seconds} min=${0} max=${30} step=${0.5}
      onChange=${(v) => setMotion({ ...motion, seconds: v === '' ? 0 : v })} unit="초" aria-label="소요 시간" /></span>
    <label class="sv-inline"><input type="checkbox" checked=${follow} onChange=${(e) => setFollow(e.target.checked)} /> 드래그 따라가기</label>
    ${main}
  </div>`;
}

function CalibCard({ open, op, selected, onSelect, rows }) {
  const [ids, setIds] = useState('20-24,30-34,10-14');
  return html`<section class="board sv-card sv-calib">
    <div class="sv-form">
      <span class="sv-label">서보 하나 중앙 보정</span>
      <div class="sv-ctrl">
        <${ServoPick} selected=${selected} onSelect=${onSelect} rows=${rows} />
        <button class="btn-dark" disabled=${!open || !selected} onClick=${() => calibHandler && calibHandler(String(selected))}>이 서보 중앙 보정</button>
        <span class="sv-small">각 행의 ‘중앙’을 눌러도 돼요</span>
      </div>
      <span class="sv-label">원클릭 보정</span>
      <div class="sv-ctrl">
        <input type="text" value=${ids} onInput=${(e) => setIds(e.target.value)} title="보정할 서보" class="sv-ids" />
        <button class="btn-dark" disabled=${!open} onClick=${() => calibHandler && calibHandler(ids)}>원클릭 보정</button>
        <button class="btn-light" disabled=${!open} onClick=${() => { if (window.confirm('지난 보정을 취소할까요? 그때 백업한 오프셋을 다시 써요.')) op({ op: 'undo' }, 30000); }}>지난 보정 취소</button>
      </div>
      <span></span><p class="sv-small">덕을 공식 영점 자세(다리 펴기, 머리 정면, 부리 닫기)로 맞춘 뒤 누르세요: 현재 위치를 2048로 설정해요. 먼저 미리보기를 보여 주고, 확인해야 저장해요. 보정 후 자동으로 유지해요.</p>
    </div>
  </section>`;
}

// ---------------- 更多（折叠） ----------------

function MoreArea({ open, op, motion, setMotion, follow, setFollow, poses, setPoses, selected, onSelect, sv, dirs, link }) {
  const [name, setName] = useState('');
  const ms = { seconds: motion.seconds, mode: motion.mode, acc: motion.acc };
  return html`<details class="board sv-more-area">
    <summary>더보기: 동작 방식, 저장된 자세, 고급 도구, 로그</summary>
    <div class="sv-more-grid">
      <section class="sv-form">
        <span class="sv-label">공식 자세</span>
        <div class="sv-ctrl">
          ${Object.entries(POSES).map(([k, p]) => html`<button class="btn-light" disabled=${!open} onClick=${() => {
            if (k === 'fold' && !window.confirm('접기 자세로: 무릎은 88°까지만 접어요(공식 90°는 부품에 닿아요). 영점 보정을 안 했다면 쓰지 마세요: 무릎이 몇 도만 어긋나도 부품에 닿아요. 계속할까요?')) return;
            op({ op: 'official', key: k, ...ms });
          }}>${p.label} 자세로</button>`)}
        </div>
        <span class="sv-label">동작 방식</span>
        <div class="sv-ctrl"><select value=${motion.mode} onChange=${(e) => setMotion({ ...motion, mode: e.target.value })}>
          <option value="profile">부드럽게(서보가 직접 사다리꼴 곡선으로)</option><option value="stream">스트리밍(여기서 한 단계씩 전송)</option></select>
          <span class="sv-inline">가속도 <${Stepper} value=${motion.acc} min=${1} max=${254}
            onChange=${(v) => setMotion({ ...motion, acc: v === '' ? 0 : v })} aria-label="가속도" /></span></div>
        <span class="sv-label">저장된 자세</span>
        <div class="sv-ctrl sv-chips">
          ${poses.length ? poses.map((p) => html`<span class="sv-chip"><button disabled=${!open} onClick=${() => op({ op: 'go_pose', file: p.file, ...ms })} title=${p.time}>${p.name}</button>
            <button class="x" disabled=${!open} title="삭제(휴지통으로 옮겨서 되찾을 수 있어요)" onClick=${async () => { if (!window.confirm(`자세 ‘${p.name}’을(를) 삭제할까요?`)) return; const r = await op({ op: 'delete_pose', file: p.file }); if (r.ok) setPoses(r.data.poses); }}>×</button></span>`)
            : html`<span class="sv-small">아직 없어요</span>`}
        </div>
        <span></span>
        <div class="sv-ctrl"><input type="text" placeholder="이름, 예: 缩起来" value=${name} onInput=${(e) => setName(e.target.value)} />
          <button class="btn-light" disabled=${!open || !name.trim()} onClick=${async () => { const r = await op({ op: 'save_pose', name }); if (r.ok) { setPoses(r.data.poses); setName(''); } }}>현재 위치 저장</button></div>
      </section>
      <${Tools} open=${open} op=${op} selected=${selected} onSelect=${onSelect} sv=${sv} dirs=${dirs} />
    </div>
    <${LogBox} link=${link} />
  </details>`;
}

function Tools({ open, op, selected, onSelect, sv, dirs }) {
  const sel = selected ?? 20;
  const [newId, setNewId] = useState('');
  const [reg, setReg] = useState(41);
  const [size, setSize] = useState(1);
  const [val, setVal] = useState('');
  const [unlock, setUnlock] = useState(false);
  const [scanIds, setScanIds] = useState('20-24,30-34,10-14');
  const [out, setOut] = useState(null);
  const online = new Set((sv.rows || []).filter((r) => r.fresh).map((r) => r.id));
  const run = async (args, t) => { const r = await op(args, t); if (r.ok && r.data) setOut({ op: args.op, ...r.data }); };
  const copyDirs = () => {
    const line = 'directions = [' + IDS.map((id) => ((dirs[id] ?? -1) < 0 ? -1 : 1)).join(', ') + ']';
    navigator.clipboard?.writeText(line);
    setOut({ op: 'note', text: `복사됨: ${line} (robotd.toml의 [bus.feetech] directions, 순서 20–24, 30–34, 10–14)` });
  };
  return html`<section class="sv-form">
    <span class="sv-label">서보</span>
    <div class="sv-ctrl"><${ServoPick} selected=${sel} onSelect=${(id) => onSelect(id ?? 20)} rows=${sv.rows} /></div>
    <span class="sv-label">고급</span>
    <div class="sv-ctrl">
      <button class="btn-light" disabled=${!open} onClick=${() => run({ op: 'dump', id: sel })}>레지스터 내보내기</button>
      <button class="btn-light" disabled=${!open} onClick=${() => { if (window.confirm(`${sel}번 서보를 재시작할까요? (먼저 토크를 끄고, 약 0.8초 후 돌아와요)`)) run({ op: 'reboot', id: sel }); }}>재시작</button>
      <button class="btn-light" onClick=${copyDirs}>robotd 방향표 복사</button>
    </div>
    <span class="sv-label">ID 변경</span>
    <div class="sv-ctrl"><span>${sel} →</span>
      <select value=${newId} onChange=${(e) => setNewId(e.target.value)}>
        <option value="">새 ID 선택</option>
        ${Array.from({ length: 254 }, (_, i) => i).filter((i) => i !== sel).map((i) => html`<option value=${i}>${i}${online.has(i) ? ' (사용 중)' : ''}</option>`)}
      </select>
      <button class="btn-danger" disabled=${!open || newId === ''} onClick=${() => {
        if (online.has(+newId)) { window.alert(`ID ${newId}는 이미 다른 서보가 쓰고 있어서 겹쳐요`); return; }
        if (window.confirm(`${sel}번을 ${newId}번으로 바꿀까요? 바꿀 때는 버스에 이 서보 하나만 연결하는 게 좋아요.`)) run({ op: 'set_id', old: sel, new: +newId });
      }}>ID 쓰기</button></div>
    <span class="sv-label">레지스터 쓰기</span>
    <div class="sv-ctrl"><select value=${reg} onChange=${(e) => { const r = REGS.find((x) => x[0] === +e.target.value); setReg(+e.target.value); setSize(r ? r[2] : 1); setUnlock(r ? r[3] === 'EEPROM' : false); }}>
        ${REGS.map(([a, n, s, area]) => html`<option value=${a}>${a} · ${n} (${s}바이트 ${area})</option>`)}</select>
      <input type="number" value=${val} onInput=${(e) => setVal(e.target.value)} placeholder="값" style="width:80px" />
      <label class="sv-inline"><input type="checkbox" checked=${unlock} onChange=${(e) => setUnlock(e.target.checked)} /> 쓰기 잠금 해제</label>
      <button class=${DANGER[reg] ? 'btn-danger' : 'btn-light'} disabled=${!open || val === ''} onClick=${() => {
        if (DANGER[reg] && !window.confirm(`위험: ${DANGER[reg]}\n${sel}번의 레지스터 ${reg}에 ${val}을(를) 쓸까요?`)) return;
        run({ op: 'write_reg', id: sel, addr: +reg, size, value: +val, unlock });
      }}>쓰기</button></div>
    ${DANGER[reg] ? html`<span></span><p class="sv-warn">레지스터 ${reg}: ${DANGER[reg]}</p>` : null}
    <span class="sv-label">버스</span>
    <div class="sv-ctrl">
      <button class="btn-light" disabled=${!open} onClick=${() => run({ op: 'timing', n: 200 }, 30000)}>타이밍 테스트 ×200</button>
      <button class="btn-light" disabled=${!open} onClick=${() => run({ op: 'scan_all' }, 30000)}>전체 스캔 0–253</button>
      <input type="text" value=${scanIds} onInput=${(e) => setScanIds(e.target.value)} style="width:140px" />
      <button class="btn-light" disabled=${!open} onClick=${() => run({ op: 'scan', ids: scanIds })}>스캔</button>
    </div>
    ${out ? html`<span></span><${ToolOut} out=${out} />` : null}
  </section>`;
}

function ToolOut({ out }) {
  if (out.op === 'note') return html`<p class="sv-small">${out.text}</p>`;
  if (out.op === 'timing') return html`<p class="sv-out num">타이밍: ${out.n}회 × ${out.ids}개 · 최소 ${out.min_ms} ms · 평균 ${out.avg_ms} ms · p99 ${out.p99_ms} ms · 최대 ${out.max_ms} ms · 읽기 실패 ${out.fails}</p>`;
  if (out.op === 'scan' || out.op === 'scan_all') return html`<p class="sv-out">온라인 ${out.found.length}개: ${out.found.join(', ') || '없음'}${out.lost?.length ? `; 오프라인: ${out.lost.join(', ')}` : ''}</p>`;
  if (out.op === 'set_id') return html`<p class="sv-out">${out.ok ? '변경 완료, 새 ID로 ping 성공' : '새 ID로 ping 실패'}</p>`;
  if (out.op === 'write_reg') return html`<p class="sv-out">이전 ${out.old} → 읽은 값 ${out.new}${out.same ? ' ✓' : ' (읽은 값이 쓴 값과 달라요)'}</p>`;
  if (out.op === 'dump') {
    const md = ['| 주소 | 이름 | 영역 | 값 |', '|---|---|---|---|', ...out.rows.map((r) => `| ${r.addr} | ${r.name} | ${r.area} | ${r.value} |`)].join('\n');
    const download = () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 1)], { type: 'application/json' }));
      a.download = `HD-1910-id${out.id}-regs-${new Date().toISOString().slice(0, 10)}.json`; a.click();
    };
    return html`<div class="sv-out">
      <div class="sv-ctrl"><b>#${out.id} 레지스터</b><button class="btn-light" onClick=${download}>JSON 다운로드</button>
        <button class="btn-light" onClick=${() => navigator.clipboard?.writeText(md)}>Markdown 표 복사</button></div>
      <div class="sv-dump">${out.rows.map((r) => html`<span class=${DANGER[r.addr] ? 'danger' : ''}><i>${r.addr}</i> ${r.name} <b class="num">${r.value}</b></span>`)}</div>
    </div>`;
  }
  return null;
}

function LogBox({ link }) {
  const [items, setItems] = useState([]);
  useEffect(() => link.on((m) => {
    if (m.t === 'log' && ['总线', '校准', '安全', '命令'].includes(m.entry.cat)) setItems((xs) => [m.entry, ...xs].slice(0, 60));
  }), []);
  return html`<div class="sv-logwrap">
    <div class="sv-label">로그 <span class="sv-small">(버스, 보정, 안전. 전체 로그는 왼쪽 ‘로그’ 페이지에서)</span></div>
    <div class="sv-log">${items.length ? items.map((e) => html`<div key=${e.n} class=${e.level}><span class="num">${e.t}</span> [${({'系统':'시스템','连接':'연결','网络':'네트워크','命令':'명령','安全':'안전','总线':'버스','校准':'보정','手柄':'게임패드','页面':'페이지','电池':'배터리','调参':'튜닝','传感器':'센서','模型':'모델','运动':'동작','姿态':'자세','寄存器':'레지스터','方向':'방향'})[e.cat] || e.cat}] ${e.msg}${e.raw ? html` <small>${e.raw}</small>` : null}</div>`)
      : html`<span class="sv-small">아직 없어요</span>`}</div>
  </div>`;
}

function CalibDialog({ plan, onOk, onCancel }) {
  const big = plan.rows.filter((r) => r.diff_deg != null && Math.abs(r.diff_deg) > plan.big_deg);
  return html`<div class="sv-modal" role="dialog" aria-modal="true">
    <div class="board sv-modal-box">
      <h2>중앙 보정(공식 영점 2048)</h2>
      <p class="sv-small">덕을 공식 영점 자세로 맞춰 주세요: 다리 펴기, 머리 정면, 부리 닫기. 서보마다 몇 밀리초만 토크를 꺼요. 보정 후 자동으로 유지해요.${plan.sim ? ' (데모: 서보가 연결되지 않아 실제로 보정하지 않아요)' : ''}</p>
      <table class="sv-plan"><thead><tr><th>서보</th><th class="r">현재</th><th class="r">쓸 값</th><th class="r">차이</th></tr></thead>
        <tbody>${plan.rows.map((r) => html`<tr class=${big.includes(r) ? 'big' : ''}><td>${r.id}</td><td class="r num">${fmt(r.pos)}</td>
          <td class="r num">2048</td><td class="r num">${r.diff_deg == null ? '읽기 실패' : sign(r.diff_deg) + '°'}</td></tr>`)}</tbody></table>
      ${big.length ? html`<p class="sv-warn">${big.length}개가 ${plan.big_deg}° 이상 차이 나요. 서보 혼을 반 바퀴 돌려 끼운 건 괜찮지만, 방향 ±가 반대로 설정돼 있으면 잘못된 영점이 저장돼요.</p>` : null}
      <div class="sv-modal-btns"><button class="btn-light" onClick=${onCancel}>취소</button>
        <button class="btn-dark" onClick=${() => { if (!big.length || window.confirm(`${big.length}개가 ${plan.big_deg}° 이상 차이 나요. 현재 위치로 보정할까요?`)) onOk(); }}>확인, ${plan.rows.length}개 보정</button></div>
    </div>
  </div>`;
}

// ---------------- 页面 ----------------

// 「交还主程序」：页面内两步确认（confirm.js 的 TwoStep，跟测急停的跳过共用：审查 D4）——第一下旁边冒出确认按钮，
// 700 ms 后、3 秒内点它才交还（舵机页头上、每一页顶上的提示条都用它）。
// 交还走后端 hand_back：先等在路上的舵机操作做完，再在总线上全部卸力并回读确认、关总线、起主程序（小助手在的话）。
// 交还是 Studio 当场卸力（审查 D7：以前写「主程序起来时会松开」不对；不卸力的交接要等 fork 的 robotd 部署）
const HANDBACK_ASK = '제어 돌려주기: 15개 서보를 바로 모두 풀어서 덕이 힘없이 처져요. 먼저 붙잡아 주거나 눕혀 주세요';
export function HandBackButton({ link }) {
  const [err, setErr] = useState(null);
  const confirm = async () => {
    setErr(null);
    const r = await link.cmd('servo.close', {}, 90000);     // 小助手起主程序要等启动四步（最多 60 秒）
    if (!r.ok) setErr(r.reason || r.error || '제어를 돌려주지 못했어요');
  };
  return html`<span class="sv-handback"><${TwoStep} label="제어 돌려주기" ask=${HANDBACK_ASK} busyLabel="돌려주는 중…" onConfirm=${confirm} />${
    err ? html`<span class="sv-warn">${err}</span>` : null}</span>`;
}

export function ServoPage({ sv, link, leaveGuards }) {
  const [pose, setPose] = useState('live');
  const [selected, setSelected] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const [hint, setHint] = useState(null);
  const [motion, setMotion] = useState({ seconds: 2, mode: 'profile', acc: 30 });
  const [follow, setFollow] = useState(true);
  const [poses, setPoses] = useState([]);
  const [idle, setIdle] = useState(false);
  const [plan, setPlan] = useState(null);
  const [syncKey, setSyncKey] = useState(0);
  const open = sv?.state === 'open';
  // 滑块对齐当前位置：重建表格，所有滑块丢掉拖动中的值、回到实际读数（平时松手 0.6 秒也会自己回去）
  const syncSliders = useCallback(() => { setSyncKey((k) => k + 1); setHint('슬라이더를 현재 위치로 맞췄어요'); }, []);
  const dirs = Object.fromEntries((sv?.rows || []).map((r) => [r.id, r.dir]));

  // 这几个函数要固定不变（useCallback）：每行按「数据变没变」决定重不重画，函数一变就白比了
  const onSelect = useCallback((id) => setSelected(id), []);
  // 舵机操作：不成就在页头显示原因；quiet = 滑块这种高频的，成功了不打扰
  const op = useCallback(async (args, timeout = 15000, quiet = false) => {
    const r = await link.cmd('servo.op', args, timeout);
    if (!r.ok) setMsg(r.reason || r.error || '실패했어요');
    else if (!quiet) setMsg(null);
    return r;
  }, []);
  const run = async (name, args = {}) => {
    setBusy(true); setMsg(null);
    const r = await link.cmd(name, args, 15000);
    setBusy(false);
    if (!r.ok) setMsg(r.reason || r.error || '실패했어요');
  };
  // 用户 10-18：「点开舵机页自然就接进来了」——进来自动接管。离开：后来又定了「舵机这个页面出去的时候应该保持住使能，
  // 不应该泄力」——有舵机保持着就不交还（fork 的 robotd 一起来就先全部卸力：duck-control feetech.rs:1495），会话留着、
  // 每一页顶上有提示条；没有舵机保持着才自动交还。要交还点「交还主程序」（两步确认）
  const [ports, setPorts] = useState(null);       // {ports, port, sim}：电脑上插 USB 转 TTL 时选串口（跟 servo-web 一样）
  const [pick, setPick] = useState('');
  const loadPorts = async () => {
    const r = await link.cmd('servo.ports', {}, 5000);
    if (r.ok) { setPorts(r.data); setPick((p) => p || (r.data.sim ? 'sim' : r.data.port || '')); }
    return r.ok ? r.data : null;
  };
  useEffect(() => {
    // 配好了串口（鸭子上是 /dev/ttyS2）或者模拟：进来直接接管；电脑上没配：等人选好串口点「连接」
    let alive = true;
    link.whenOpen().then(() => loadPorts()).then((d) => { if (alive && d && (d.port || d.sim)) run('servo.open'); });
    // 离开：后端看现在有没有舵机保持着（页面上的数可能旧了），有就不交还，没有才交还。不再弹「确定离开？」
    return () => { alive = false; link.cmd('servo.close', { if_idle: true }, 15000); };
  }, []);
  calibHandler = useCallback(async (ids) => {
    const text = Array.isArray(ids) ? ids.join(',') : String(ids);
    const r = await op({ op: 'calib_plan', ids: text });
    if (r.ok) setPlan({ ...r.data, ids: text });
  }, []);
  useEffect(() => { if (open) op({ op: 'poses' }).then((r) => r.ok && setPoses(r.data.poses)); else setIdle(false); }, [open]);
  useEffect(() => { if (!hint) return undefined; const t = setTimeout(() => setHint(null), 4000); return () => clearTimeout(t); }, [hint]);

  const dr = sv?.drop_rate;
  return html`<div class="sv-page">
    <header class="sv-head">
      <div class="sv-titles">
        <div class="sv-titleline">
          <h1>서보</h1>
          ${sv?.rows ? html`<div class="sv-stats num">
            <div><b>${sv.online}<small>/${sv.total}</small></b><span>온라인</span></div>
            <div><b>${fmt(sv.avg_volts, 1)}<small> V</small></b><span>평균 전압</span></div>
            <div><b>${open ? fmt(sv.hz, 0) : '—'}<small> Hz</small></b><span>갱신율</span></div>
            <div><b>${open && dr != null ? (dr * 100).toFixed(1) : '—'}<small> %</small></b><span>프레임 손실</span></div>
            <div><b>${sv.holding}</b><span>유지</span></div>
          </div>` : null}
        </div>
        <div class="sv-sub">${open
          ? html`<b class="sv-live">서보 조정 중</b> · ${sv.port} · 메인 프로그램 정지됨, 게임패드 사용 불가${sv.latched ? ' · 전체 토크 해제됨' : ''} · 이 페이지를 떠나도 서보는 유지돼요. ‘제어 돌려주기’를 눌러야 메인 프로그램에 돌려줘요
            <${HandBackButton} link=${link} />`
          : busy ? '서보 버스 제어 가져오는 중…'
            : html`제어 안 가져옴 · 읽기 전용`}
        <span class="sv-port">시리얼 포트
          <select value=${pick} onFocus=${loadPorts} onChange=${(e) => setPick(e.target.value)} disabled=${open}
            title=${open ? '서보 조정 중에는 시리얼 포트를 바꿀 수 없어요: 먼저 메인 프로그램에 제어를 돌려주세요' : ''}>
            <option value="">시리얼 포트 선택…</option>
            ${(ports?.ports || []).map((p) => html`<option value=${p.device}>${p.device}${p.desc ? ` · ${p.desc}` : ''}</option>`)}
            ${ports?.port && !(ports.ports || []).some((p) => p.device === ports.port) ? html`<option value=${ports.port}>${ports.port}</option>` : null}
            <option value="sim">데모(서보 없이 페이지 둘러보기)</option>
          </select>
          <button class="btn-light" disabled=${open || busy || !pick} onClick=${() => run('servo.open', { port: pick })}
            title=${open ? '서보 조정 중에는 시리얼 포트를 바꿀 수 없어요: 먼저 메인 프로그램에 제어를 돌려주세요' : ''}>${open ? '이걸로 변경' : '연결'}</button>
        </span></div>
        ${open && sv.gains ? html`<${GainsLine} g=${sv.gains} />` : null}
      </div>
      <div class="sv-actions">
        <${Toolbar} open=${open} op=${op} link=${link} motion=${motion} setMotion=${setMotion} idle=${idle} setIdle=${setIdle}
          follow=${follow} setFollow=${setFollow} poses=${poses} setHint=${setHint} syncSliders=${syncSliders}
          main=${null} />
      </div>
    </header>
    ${msg || sv?.error ? html`<div class="banner bad" role="alert"><b>${msg || '서보 버스를 열 수 없어요'}</b><span class="more">${msg ? '' : sv?.error || ''}</span>
      <a href="#" onClick=${(e) => { e.preventDefault(); setMsg(null); }}>확인</a></div>` : null}
    ${sv?.marker_error ? html`<div class="banner warn" role="status"><b>세션 표시를 저장하지 못했어요</b>
      <span class="more">${sv.marker_error}</span></div>` : null}
    ${hint ? html`<div class="banner warn" role="status"><span>${hint}</span></div>` : null}
    <div class="sv-main">
      <div class="sv-left">
        <${ServoStage} sv=${sv} pose=${pose} setPose=${setPose} selected=${selected} onSelect=${onSelect} />
        ${pose === 'zero' ? html`<${Why} />` : null}
      </div>
      <div class="sv-right">
        <${CalibCard} open=${open} op=${op} selected=${selected} onSelect=${onSelect} rows=${sv?.rows} />
        <${ServoList} key=${'list' + syncKey} sv=${sv || { rows: [] }} open=${open} selected=${selected} onSelect=${onSelect} op=${op} follow=${follow} setHint=${setHint} />
      </div>
    </div>
    <${MoreArea} open=${open} op=${op} motion=${motion} setMotion=${setMotion} follow=${follow} setFollow=${setFollow}
      poses=${poses} setPoses=${setPoses} selected=${selected} onSelect=${onSelect} sv=${sv || { rows: [] }} dirs=${dirs} link=${link} />
    ${plan ? html`<${CalibDialog} plan=${plan} onCancel=${() => setPlan(null)} onOk=${async () => {
      const ids = plan.ids; setPlan(null);
      const r = await op({ op: 'calibrate', ids }, 60000);
      if (r.ok) {
        const d = r.data, bad = Object.keys(d.bad || {});
        setHint(`보정 완료: 성공 ${d.ok.length}개${bad.length ? `, 실패 ${bad.join(', ')} (로그 확인)` : ''}. 성공한 서보는 유지 중이에요`);
      }
    }} />` : null}
  </div>`;
}
