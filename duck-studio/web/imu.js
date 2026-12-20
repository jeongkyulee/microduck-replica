// IMU 页：看现在的姿态、选芯片、站着校安装方向。
// 用户 10-18：「开启采集读数，官方站姿的时候收集左移右移前移后移，让代码自己去校准，校准成功写进去保存；旁边有鸭子的 3D」；
// 接进 Studio 以后又定了流程：「点开始采集，采集开始，然后再点采集结束，采集完了，然后自动化校准」「大家装的都不一样，需要重新 offset 一下」。
//
// - 一个大按钮三种状态：开始采集 → 采集中…（点这里结束）→ 正在算… → 出结果。
// - 采集中：先在桌上静止 3 秒；然后前、后、左、右各倾一次（顺序随便），每一步先端平停半秒当零点，再倾、停 1 秒。
//   3D 上一条弯箭头示范下一步往哪倾；做够一个方向，那个方向的圆点亮、响一声短的（Web Audio 自己合成，能静音）。
//   五步齐了自动结束；中途点结束，缺哪步就说哪步，接着采或重来。
// - 算完：3D 变成「校准前 / 校准后」两只并排，竖直参考线 + 大字倾角，下面写差了几度；再下面是写入（后端现在拒，上鸭子才接）。
//   完整站着校完、跟主程序现在用的方向差 < 2°、站姿倾斜 ≤ 5°：后端给总览的上手清单记一笔「核对过」（res.check；只是记录，
//   不往鸭子写任何东西：总览重排审查 O4）。
//   没过：写原因，只让人补做没过的那几步（后端回的 redo）。
// - 「停住了没有」「端平的那一下」两条规则跟 studio/imu_calib.py 的 find_hold / find_ref 一句一句对应，参数同名（RULES 上半截）；
//   前端只是更严（倾 ≥12°、≤30°、停满 1 秒、方向离前后左右之一 ≤35°），前端放行的后端一定收。
//   方向由后端算：link.cmd('imu.op', {op:'solve', samples})，samples 是平铺列表 [{step, t, g}]。
//   端到端测试：tests/imu_wizard_e2e.mjs 喂读数给这里的向导，tests/test_imu_wizard_e2e.py 把采到的交给 Python 算。
// - 后端（studio/imu.py）接 solve / coarse-capture / verify：出厂标定模式下用 busStatus.last_sample.imu
//   采「静止 + 前倾」，算完交给主程序的 verify-imu（摆正 ≤5°，20 秒内往前低头 15–30°）写进标定文件。
//   总线板卡由主程序启动时自动识别；I²C 芯片检测仍用 microduck-firstboot。
import { html, useState, useEffect, useRef } from './vendor/preact-htm.module.js';
import { Duck3D } from './duck3d.js';
import { TwoStep } from './confirm.js';

const RULES = {
  // ---- 跟 imu_calib.py RULES 同名同值（改一边就要改另一边，端到端测试会抓） ----
  still_min_n: 15,
  still_max_spread_deg: 1.5,
  level_deg: 5,              // 端平：离桌上静止这么多以内
  ref_min_n: 5,              // 端平至少连续这么多个读数
  ref_spread_deg: 1.5,       // 端平时自己最多晃这么多
  hold_band_deg: 1.8,        // 停住段：跟最后一个读数差这么多以内（单个乱跳读数跳过）
  // ---- 前端自己的（比后端严） ----
  still_s: 3.0,              // 静止采 3 秒
  hold_min_n: 8,             // 后端 5
  hold_s: 1.0,               // 停满 1 秒算这个方向做够了
  tilt_go_deg: 12,           // 后端最少 10°
  tilt_target_deg: 15,
  tilt_max_deg: 30,          // 后端最多 35°
  dir_max_deg: 35,           // 倾的方向离前后左右之一（按现在的方向）≤ 这么多才认
  stale_ms: 1000,
  dedupe_ms: 40,             // 没有 state_t_ns 时：两帧的「生成时间」差这么少，当成同一个读数
  max_step_n: 600,           // 每段最多留这么多个读数（10 Hz 下 1 分钟）
};

const STEPS = ['still', 'fwd', 'back', 'left', 'right'];
const TILTS = ['fwd', 'back', 'left', 'right'];
// dir：往这边倾时重力偏向哪（按「现在的方向」，从机身 +x 起逆时针，度）。只用来认方向、画箭头，不参与计算
const STEP = {
  still: { cn: '가만히 세워 두기', short: '정지' },
  fwd: { cn: '앞으로 기울이기', short: '앞', dir: 0, how: '머리 쪽이 아래로' },
  back: { cn: '뒤로 기울이기', short: '뒤', dir: 180, how: '엉덩이 쪽이 아래로' },
  left: { cn: '왼쪽으로 기울이기', short: '왼쪽', dir: 90, how: '덕 자신의 왼쪽이 아래로. 덕 뒤에 서서 보면 내 왼쪽' },
  right: { cn: '오른쪽으로 기울이기', short: '오른쪽', dir: -90, how: '덕 자신의 오른쪽이 아래로. 덕 뒤에 서서 보면 내 오른쪽' },
};
const DIRV = { fwd: [1, 0, 0], back: [-1, 0, 0], left: [0, 1, 0], right: [0, -1, 0] };   // 机身系（= 3D 场景的世界系）

const CHIP_CN = { bus: '버스 보드 (ID 200)', bno08x: 'BNO085 (I²C)', lsm6dsv16x: 'LSM6DSV16X (I²C)' };
const BUS_BOARD_CN = { ft6: 'FT6', imu_to_dxl: 'IMU-to-DXL', sflp_124_12: 'SFLP 124/12' };
const BUS_PROTOCOL_CN = { feetech: 'Feetech', dxl2: 'Dynamixel 2.0' };
function chipLabel(imu) {
  if (imu?.source !== 'bus') return CHIP_CN[imu?.source] || imu?.source || '—';
  const info = imu.imu_bus;
  return info ? `${BUS_BOARD_CN[info.board] || info.board || '버스 보드'} · ${BUS_PROTOCOL_CN[info.protocol] || info.protocol} (ID 200)`
    : CHIP_CN.bus;
}
function imuContext(mode, imu) {
  return JSON.stringify([mode, imu?.source, imu?.source === 'bus' ? imu.imu_bus || null : null,
    imu?.redo?.session_id || null, !!imu?.redo?.active]);
}

// ---------------- 小算术（跟 imu_calib.py 同一套） ----------------

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = (a) => Math.sqrt(dot(a, a));
const unit = (a) => { const n = len(a); return Number.isFinite(n) && n > 1e-9 ? [a[0] / n, a[1] / n, a[2] / n] : null; };
const deg = (r) => r * 180 / Math.PI;
const rad = (d) => d * Math.PI / 180;
const angle = (a, b) => { const ua = unit(a), ub = unit(b); return ua && ub ? deg(Math.acos(Math.max(-1, Math.min(1, dot(ua, ub))))) : null; };
const meanDir = (vs) => (vs.length ? unit(vs.reduce((s, v) => [s[0] + v[0], s[1] + v[1], s[2] + v[2]], [0, 0, 0])) : null);
const spread = (vs) => { const m = meanDir(vs); return m ? Math.max(0, ...vs.map((v) => angle(v, m) ?? 0)) : 0; };
// 90% 分位（imu_calib.spread_p90_deg）：静止那一步用，一两帧乱跳不算晃
const spreadP90 = (vs) => {
  const m = meanDir(vs);
  if (!m) return 0;
  const ds = vs.map((v) => angle(v, m) ?? 0).sort((a, b) => a - b);
  return ds[Math.floor(0.9 * (ds.length - 1))];
};
// imu_calib.trimmed_mean_dir：去掉离平均最远的 10% 再平均（静止那一步定「上」用）
const trimmedMeanDir = (vs) => {
  const m = meanDir(vs);
  if (!m) return null;
  const lim = spreadP90(vs);
  return meanDir(vs.filter((v) => (angle(v, m) ?? 0) <= lim + 1e-9)) || m;
};
const okVec = (g) => Array.isArray(g) && g.length === 3 && g.every((x) => typeof x === 'number' && Number.isFinite(x));
const DOWN = [0, 0, -1];

/** 相对 g0 倾了多少度、往哪边（在 g0 定的水平面里从 +x 起逆时针，度）。跟 imu_calib.tilt_of 一样。 */
function tiltOf(g0, g) {
  const t = angle(g0, g);
  const up = [-g0[0], -g0[1], -g0[2]];
  const d = sub(g, g0);
  const h = sub(d, up.map((u) => u * dot(d, up)));
  const x0 = sub([1, 0, 0], up.map((u) => u * up[0]));
  if (!unit(h) || !unit(x0)) return { t, d: null };
  const a = unit(x0), b = unit(h);
  return { t, d: deg(Math.atan2(dot(cross(a, b), up), dot(a, b))) };
}

function qRotate(q, v) {
  const [w, x, y, z] = q;
  const r = [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
    [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
    [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]];
  return r.map((row) => dot(row, v));
}

const fmt = (v, d = 1) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d) : '—');
const sgn = (v, d = 1) => (typeof v === 'number' && Number.isFinite(v) ? `${v > 0 ? '+' : ''}${v.toFixed(d)}` : '—');
const dirDiff = (a, b) => Math.abs(((a - b) % 360 + 540) % 360 - 180);
const names = (ks) => ks.map((k) => STEP[k].cn).join(', ');

// ---------------- 停住段、端平基准（imu_calib.py 的 _run_back / find_hold / find_ref，一句一句对应） ----------------

function runBack(gs, end, band) {
  const last = gs[end];
  const idx = [end];
  let skipped = 0, j = end - 1;
  while (j >= 0) {
    if (angle(gs[j], last) <= band) { idx.push(j); j--; }
    else if (j - 1 >= 0 && angle(gs[j - 1], last) <= band) { skipped++; j--; }   // 单个乱跳：跳过
    else break;
  }
  return { idx: idx.sort((a, b) => a - b), skipped };
}

function findHold(gs) {
  if (!gs.length) return { idx: [], skipped: 0 };
  let best = runBack(gs, gs.length - 1, RULES.hold_band_deg);
  if (gs.length >= 2) {
    const alt = runBack(gs, gs.length - 2, RULES.hold_band_deg);
    if (alt.idx.length > best.idx.length + 1) best = alt;
  }
  return best;
}

function findRef(gs, g0, before) {
  const n = RULES.ref_min_n;
  for (let end = before; end >= n; end--) {
    const win = gs.slice(end - n, end);
    if (win.every((v) => (angle(g0, v) ?? 0) <= RULES.level_deg)) {
      const m = meanDir(win);
      if (m && spread(win) <= RULES.ref_spread_deg) return m;
    }
  }
  return null;
}

// ---------------- 采集（状态放在 ref 里，每来一帧 st 喂一次） ----------------
// phase：idle → collect →（齐了）solving → done / error；中途点结束、缺步 → short（接着采 / 重来）

function freshWizard() {
  return { phase: 'idle', t0: 0, g0: null,
    buf: { still: [], fwd: [], back: [], left: [], right: [] },          // 每个方向做够时，那一段读数（后端从里面找端平和停住）
    done: { still: false, fwd: false, back: false, left: false, right: false },
    seg: [],                 // 上一个方向做够以后到现在的读数
    ref: null, level: 0, cand: null, inZone: false, repeat: null, needLevel: false,
    live: null, progress: 0, hold: 0, paused: null, moved: false, over: false,
    lastKey: null, lastBirth: null, events: [], missing: [], result: null, error: null };
}

const missingSteps = (W) => STEPS.filter((k) => !W.done[k]);
const nextTodo = (W) => TILTS.find((k) => !W.done[k]) || null;

/** 喂一帧。live：页面给的「跟鸭子的连接是不是实时的」（跟总览同一个判断）；没给就看 joints_age_ms。返回 true = 要重画。
 *  做够一个方向往 W.events 里放一条（'still' / 'fwd' … / 'all'），页面拿去响一声。 */
function feed(W, st, live) {
  if (W.phase !== 'collect') return false;
  const g = st?.gravity;
  const fresh = live !== false && st && st.joints_age_ms != null && st.joints_age_ms < RULES.stale_ms;
  if (!okVec(g) || !fresh) { const p = W.paused; W.paused = '읽기값이 끊겼어요. 다시 들어올 때까지 기다려 주세요 (이미 수집한 값은 그대로 있어요)'; return p !== W.paused; }
  const gu = unit(g);
  if (!gu) return false;
  // 去重：Studio 10 Hz 推状态，robot.state 也是 10 Hz，同一个读数可能推两次（robotd 卡住时会一直推同一个）。
  // 有 state_t_ns（robot.state 的 t_ns）就认它；没有就用「生成时间」= 收到的时间 − joints_age_ms
  const birth = performance.now() - st.joints_age_ms;
  if (st.state_t_ns != null) {
    if (st.state_t_ns === W.lastKey) return false;
    W.lastKey = st.state_t_ns;
  } else {
    if (W.lastBirth != null && Math.abs(birth - W.lastBirth) < RULES.dedupe_ms) return false;
    W.lastBirth = birth;
  }
  W.paused = null;
  const s = { t: +(birth / 1000 - W.t0).toFixed(3), g: gu.map((x) => +x.toFixed(6)) };
  if (!W.done.still) {
    const b = W.buf.still;
    b.push(s);
    if (spreadP90(b.map((x) => x.g)) > RULES.still_max_spread_deg) { W.buf.still = [s]; W.moved = true; }
    const b2 = W.buf.still;
    W.progress = Math.min(1, (b2[b2.length - 1].t - b2[0].t) / RULES.still_s);
    if (W.progress >= 1 && b2.length >= RULES.still_min_n) {
      W.g0 = trimmedMeanDir(b2.map((x) => x.g));
      W.done.still = true; W.moved = false; W.progress = 0; W.seg = []; W.ref = null;
      finishStep(W, 'still');
    }
    return true;
  }
  // 倾的几步：顺序随便。读数一直攒在 seg 里，停住了就看往哪倾、这个方向做过没有
  const b = W.seg;
  b.push(s);
  if (b.length > RULES.max_step_n) b.splice(0, b.length - RULES.max_step_n);
  const gs = b.map((x) => x.g);
  // 端平：最后 ref_min_n 个读数离桌上静止 ≤ level_deg、自己晃 ≤ ref_spread_deg → 下一次倾的零点（以最后一次为准）
  const n = RULES.ref_min_n;
  const tail = gs.slice(-n);
  const levelNow = tail.length === n && tail.every((v) => angle(W.g0, v) <= RULES.level_deg) && spread(tail) <= RULES.ref_spread_deg;
  if (levelNow) W.ref = meanDir(tail);
  let k = 0;
  for (let i = gs.length - 1; i >= 0 && k < n && angle(W.g0, gs[i]) <= RULES.level_deg; i--) k++;
  W.level = levelNow ? 1 : k / n;
  W.live = tiltOf(W.ref || W.g0, gu);
  W.over = W.live.t > RULES.tilt_max_deg;
  W.hold = 0; W.inZone = false; W.cand = null; W.repeat = null; W.needLevel = false;
  // 停住：跟后端同一套（停住段 + 它之前最后一次端平）；再加前端自己的：倾 12–30°、离前后左右之一 ≤35°、停满 1 秒
  const { idx } = findHold(gs);
  const hold = idx.map((i) => b[i]);
  const hm = meanDir(hold.map((x) => x.g));
  if (!hm) return true;
  const href = findRef(gs, W.g0, idx[0]);
  const ht = tiltOf(href || W.g0, hm);
  if (!(ht.t >= RULES.tilt_go_deg && ht.t <= RULES.tilt_max_deg) || ht.d == null) return true;
  const dirK = TILTS.find((x) => dirDiff(ht.d, STEP[x].dir) <= RULES.dir_max_deg) || null;
  W.cand = dirK;
  if (!dirK) return true;
  if (W.done[dirK]) { W.repeat = dirK; return true; }
  if (!href) { W.needLevel = true; return true; }
  W.inZone = true;
  const span = hold.length > 1 ? hold[hold.length - 1].t - hold[0].t : 0;
  W.hold = Math.min(1, (span + 1e-6) / RULES.hold_s);
  if (hold.length >= RULES.hold_min_n && W.hold >= 1) {
    W.buf[dirK] = b.slice();
    W.done[dirK] = true;
    W.seg = []; W.ref = null; W.hold = 0; W.inZone = false; W.cand = null;
    finishStep(W, dirK);
  }
  return true;
}

function finishStep(W, k) {
  if (!missingSteps(W).length) { W.phase = 'solving'; W.events.push('all'); }
  else W.events.push(k);
}

/** 开始采集（全新的一遍）。 */
function startCollect(W, now) {
  Object.assign(W, freshWizard(), { phase: 'collect', t0: now });
}

/** 点「结束」：齐了就去算，缺步就停在 short，说缺哪几步。 */
function endCollect(W) {
  if (W.phase !== 'collect') return;
  const miss = missingSteps(W);
  if (!miss.length) { W.phase = 'solving'; return; }
  W.phase = 'short'; W.missing = miss;
}

/** 接着采（做过的留着）。 */
function resumeCollect(W) {
  W.phase = 'collect'; W.seg = []; W.ref = null; W.paused = null; W.missing = []; W.result = null; W.error = null;
  if (!W.done.still) { W.buf.still = []; W.progress = 0; }
}

/** 只补做这几步（后端回的 redo）：清掉它们再接着采。 */
function redoSteps(W, steps) {
  for (const k of steps) { if (k in W.done) { W.done[k] = false; W.buf[k] = []; } }
  resumeCollect(W);
}

/** 交给后端的读数：平铺列表，每个带 step（studio/imu.py 要列表） */
function payload(W) {
  return STEPS.flatMap((k) => W.buf[k].map((x) => ({ step: k, t: x.t, g: x.g })));
}

// ---------------- 提示音（Web Audio 自己合成，很短很轻；静音记在 localStorage） ----------------

const MUTE_KEY = 'studio.imu.mute';
function loadMute() { try { return localStorage.getItem(MUTE_KEY) === '1'; } catch { return false; } }
function saveMute(v) { try { localStorage.setItem(MUTE_KEY, v ? '1' : '0'); } catch { /* 隐私模式：只在这一页有效 */ } }
let actx = null;
/** 浏览器要求「用户点过」才能出声：在「开始采集」的点击里调一次。 */
function audioUnlock() {
  try {
    const C = window.AudioContext || window.webkitAudioContext;
    if (!C) return;
    actx = actx || new C();
    if (actx.state === 'suspended') actx.resume();
  } catch { actx = null; }
}
function beep(kind) {
  if (!actx) return;
  try {
    const t = actx.currentTime + 0.01;
    // 做够一个方向：一声 990 Hz；静止：低一点 660 Hz；全齐：两声往上走
    const tones = kind === 'all' ? [[880, 0], [1320, 0.13]] : [[kind === 'still' ? 660 : 990, 0]];
    for (const [f, dt] of tones) {
      const o = actx.createOscillator(), gn = actx.createGain();
      o.type = 'sine';
      o.frequency.value = f;
      gn.gain.setValueAtTime(0.0001, t + dt);
      gn.gain.exponentialRampToValueAtTime(0.06, t + dt + 0.012);
      gn.gain.exponentialRampToValueAtTime(0.0001, t + dt + 0.11);
      o.connect(gn); gn.connect(actx.destination);
      o.start(t + dt); o.stop(t + dt + 0.12);
    }
  } catch { /* 出不了声就算了 */ }
}

// ---------------- 3D ----------------

const reduceMotion = () => { try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; } };

/** 在 3D 上面画：竖直参考线、示范箭头（从头顶往要倾的方向弯过去，来回摆）。用鸭子自己的相机投影，转视角也跟着。 */
function drawOverlay(d, canvas, svg, arrow, plumb, now) {
  if (!svg) return;
  if (!d || !d.ready || !d.home || !d.blob) { svg.innerHTML = ''; return; }
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const V = d.camera.position.constructor;           // three.js 的 Vector3（不用另外 import three）
  d.camera.updateMatrixWorld();
  const P = d.blob.position;                          // 脚下（地面）中心
  const H = 2 * (d.home.target.z - P.z);              // 鸭子高度
  const pr = (x, y, z) => { const v = new V(x, y, z).project(d.camera); return [(v.x + 1) / 2 * w, (1 - v.y) / 2 * h]; };
  let out = '';
  if (plumb) {
    const [x1, y1] = pr(P.x, P.y, P.z), [x2, y2] = pr(P.x, P.y, P.z + H * 1.12);
    out += `<line class="plumb" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
  }
  if (arrow && DIRV[arrow]) {
    const u = DIRV[arrow], R = H * 1.08;
    const swing = reduceMotion() ? 1 : 0.55 + 0.45 * Math.sin(now / 260);
    const end = 6 + 20 * swing;                        // 弧从头顶（0°）摆到 6–26°
    const pts = [];
    for (let a = 0; a <= end + 1e-6; a += 2) {
      const s = Math.sin(rad(a)), c = Math.cos(rad(a));
      pts.push(pr(P.x + R * s * u[0], P.y + R * s * u[1], P.z + R * c));
    }
    if (pts.length >= 2) {
      const [ex, ey] = pts[pts.length - 1], [px, py] = pts[pts.length - 2];
      const dx = ex - px, dy = ey - py, L = Math.hypot(dx, dy) || 1, ux = dx / L, uy = dy / L, sz = Math.max(12, h * 0.03);
      const head = `${ex + ux * sz},${ey + uy * sz} ${ex - uy * sz * 0.6},${ey + ux * sz * 0.6} ${ex + uy * sz * 0.6},${ey - ux * sz * 0.6}`;
      // 示范的「倾下去的鸭子」：从脚下到箭头尖的一条虚线（机身中线倒向那边）
      const [gx, gy] = pr(P.x, P.y, P.z);
      out += `<line class="ghost" x1="${gx}" y1="${gy}" x2="${ex}" y2="${ey}"/>`;
      out += `<polyline class="arc" points="${pts.map((p) => p.join(',')).join(' ')}"/><polygon class="head" points="${head}"/>`;
      // 字放在箭头尖下面一点；别压到左上角的大字倾角、也别出框
      const lx = Math.min(w - 50, Math.max(50, ex)), ly = Math.min(h - 50, Math.max(120, ey + sz + 26));
      out += `<text class="lbl" x="${lx}" y="${ly}">${STEP[arrow].short} 방향으로 기울이기</text>`;
    }
  }
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  svg.innerHTML = out;
}

/** 换机位。字符串用 Duck3D 自带的（front34 / front / back34 / back）；{az, el} 是自己定的角度（度，跟 Duck3D 的 VIEWS 同一个算法：
 *  az 0 = 正前方，−90 = 鸭子右侧），先按 front 算好距离和看的点，再把机位挪过去（「回正」也回到这里）。 */
function applyView(d, view) {
  if (typeof view === 'string') { d.setView(view); return; }
  d.setView('front');
  const h = d.home;
  if (!h) return;
  const t = h.target, dist = h.pos.distanceTo(t), az = rad(view.az), el = rad(view.el);
  h.pos.set(t.x + dist * Math.cos(el) * Math.cos(az), t.y + dist * Math.cos(el) * Math.sin(az), t.z + dist * Math.sin(el));
  d.camera.position.copy(h.pos);
  d.controls.target.copy(t);
  d.controls.update();
  d.dirty = true;
}

function DuckView({ g, joints, stale, arrow, plumb, view = 'front34', children }) {
  const canvasRef = useRef(null), duckRef = useRef(null), svgRef = useRef(null);
  const [ready, setReady] = useState(false);
  const [moved, setMoved] = useState(false);
  const [err, setErr] = useState(null);

  useEffect(() => {
    const d = new Duck3D(canvasRef.current, { view: 'front34', centerX: 0.5, centerY: 0.56, fill: 0.7 });
    duckRef.current = d;
    d.onUserMove = () => setMoved(true);
    d.load('model/').then(() => setReady(true)).catch((e) => setErr(`3D 모델을 불러오지 못했어요: ${e.message}`));
    return () => d.dispose();
  }, []);

  useEffect(() => {
    const d = duckRef.current;
    if (!d || !ready) return;
    if (Array.isArray(joints)) d.setJoints(joints);
    d.setGravity(g);
  }, [g, joints, ready]);

  const viewKey = JSON.stringify(view);
  useEffect(() => {
    if (!ready || !duckRef.current) return;
    applyView(duckRef.current, view);
    setMoved(false);
  }, [ready, viewKey]);

  useEffect(() => {
    if (!ready) return undefined;
    if (!arrow && !plumb) { if (svgRef.current) svgRef.current.innerHTML = ''; return undefined; }
    let raf = 0;
    const tick = (now) => { drawOverlay(duckRef.current, canvasRef.current, svgRef.current, arrow, plumb, now || 0); raf = requestAnimationFrame(tick); };
    tick(performance.now());
    return () => cancelAnimationFrame(raf);
  }, [ready, arrow, plumb]);

  return html`<div class="imu-view">
    <canvas ref=${canvasRef} class=${stale ? 'stale' : ''}></canvas>
    <svg class="imu-overlay" ref=${svgRef} aria-hidden="true"></svg>
    ${err ? html`<span class="imu-note" role="alert">${err}</span>` : children}
    ${moved ? html`<button class="reset-view" onClick=${(e) => { e.currentTarget.blur(); duckRef.current?.resetView(); setMoved(false); }}>시점 초기화</button>` : null}
  </div>`;
}

/** 平时一只鸭子（采集中带示范箭头）；算完一左一右「校准前 / 校准后」。第一只始终是同一个实例（key 不变），切换不重新加载。
 *  机位：采集中从后面看（鸭子的左 = 屏幕左 = 方向盘的左 = 站在它后面的人的左）；
 *  对比时，修正以前后为主就从侧面看（前倾、后倾正面看不出来），以左右为主就从正面看。 */
function ImuStage({ st, stale, corr, parts, collecting, arrow, cue }) {
  const g = okVec(st?.gravity) ? st.gravity : null;
  const joints = st?.joints;
  const after = g && corr ? qRotate(corr, g) : null;
  const tb = g ? angle(g, DOWN) : null, ta = after ? angle(after, DOWN) : null;
  const old = stale || !g;
  const sideways = corr && Math.abs(parts?.pitch_deg ?? 0) >= Math.abs(parts?.roll_deg ?? 0);
  const view = corr ? (sideways ? { az: -80, el: 6 } : 'front') : collecting ? 'back34' : 'front34';
  const noteLive = old ? html`<span class="imu-note">${g ? '오래된 읽기값이에요. 지금 자세가 아니에요' : '자세 데이터 없음'} · 메인 프로그램이 동작 모드일 때만 나와요</span>`
    : html`<span class="imu-note">실시간 · 몸체가 IMU에 따라 기울어요</span>`;
  return html`<div class="imu-stage-wrap">
    <div class=${'imu-stage' + (corr ? ' duo' : '')}>
      <${DuckView} key="before" g=${g} joints=${joints} stale=${old} arrow=${corr ? null : arrow} plumb=${!!corr} view=${view}>
        <div class="imu-stage-read num"><span>${corr ? '보정 전' : '몸체 기울기 (수직 기준)'}</span><b>${fmt(tb)}°</b></div>
        ${!corr && cue ? html`<span class="imu-cue">${cue}</span>` : null}
        ${corr ? html`<span class="imu-note">현재 저장된 방향</span>` : noteLive}
      <//>
      ${corr ? html`<${DuckView} key="after" g=${after} joints=${joints} stale=${old} plumb=${true} view=${view}>
        <div class="imu-stage-read num after"><span>보정 후</span><b>${fmt(ta)}°</b></div>
        <span class="imu-note">새 방향 기준 · 아직 저장 안 함</span>
      <//>` : null}
    </div>
    ${corr ? html`<p class="imu-diff num">서 있을 때: 보정 전 기울기 <b>${fmt(tb)}°</b> → 보정 후 <b>${fmt(ta)}°</b>, 차이 <b>${fmt(g && after ? angle(g, after) : null)}°</b>.
      두 덕 모두 지금의 실시간 읽기값이고, 점선은 수직 방향이에요. ${sideways ? '옆에서 본 모습 (이번에는 주로 앞뒤로 기울어짐)' : '정면에서 본 모습 (이번에는 주로 좌우로 기울어짐)'}.</p>` : null}
  </div>`;
}

// ---------------- 方向盘：前后左右四个点 + 中间静止；做够的亮，下一个闪，蓝点是现在往哪倾 ----------------

function DirPad({ W }) {
  const C = 100, R = 80, MAX = 32;
  const r = (t) => Math.min(t, MAX) / MAX * R;
  const pt = (t, d) => [C - r(t) * Math.sin(rad(d)), C - r(t) * Math.cos(rad(d))];   // 头朝上：前 → 上，鸭子的左 → 左
  const collecting = W.phase === 'collect';
  const next = collecting && W.done.still ? nextTodo(W) : null;
  const L = collecting && W.done.still ? W.live : null;
  const p = L && L.t != null ? pt(L.t, L.d ?? 0) : [C, C];
  const ring = (t) => html`<circle cx=${C} cy=${C} r=${r(t)} class="pad-ring" />`;
  return html`<svg class="imu-pad" viewBox="0 0 200 200" role="img"
    aria-label=${`완료: ${names(STEPS.filter((k) => W.done[k])) || '아직 없음'}`}>
    <circle cx=${C} cy=${C} r=${R + 6} class="pad-bg" />
    ${ring(RULES.tilt_go_deg)}${ring(RULES.tilt_max_deg)}
    ${TILTS.map((k) => {
      const [x, y] = pt(20, STEP[k].dir), [lx, ly] = pt(33, STEP[k].dir);
      const cls = W.done[k] ? 'done' : k === next ? 'next' : (k === W.cand && W.inZone ? 'hot' : '');
      return html`<g class=${'pad-dot ' + cls}><circle cx=${x} cy=${y} r="13" />
        ${W.done[k] ? html`<path d=${`M${x - 5.5},${y} l4,4 l7,-8`} class="tick" />` : null}
        <text x=${lx} y=${ly + 4} class="pad-lbl">${STEP[k].short}</text></g>`;
    })}
    <g class=${'pad-dot center ' + (W.done.still ? 'done' : collecting ? 'next' : '')}>
      <circle cx=${C} cy=${C} r="11" />
      ${W.done.still ? html`<path d=${`M${C - 5},${C} l3.5,3.5 l6.5,-7.5`} class="tick" />` : null}
    </g>
    ${L && W.hold > 0 ? html`<circle cx=${p[0]} cy=${p[1]} r="12" class="pad-hold"
      style=${`stroke-dasharray:${(W.hold * 75.4).toFixed(1)} 76`} transform=${`rotate(-90 ${p[0]} ${p[1]})`} />` : null}
    ${L ? html`<circle cx=${p[0]} cy=${p[1]} r="6" class=${'pad-live' + (W.over ? ' over' : W.inZone ? ' on' : '')} />` : null}
  </svg>`;
}

// ---------------- 右边几块 ----------------

// 方向确认没有，只认 imu 消息里的 mount.verified（calibration-status 回读，studio/imu.py 的 view）。
// 不看 robotd 起不来时的原话：关节没标定时报的也是「…and verified IMU mounting」（feetech.rs:1018-1029）。
// 主程序只有「确认 / 没确认」两种；「临时方向」是 Studio 以后可能加的（方案拍板 3 的 ②），后端给 imu.temporary 才显示。
function statusOf(st, imu, live) {
  const s = st?.imu?.status;
  const v = imu?.mount?.verified;
  if (imu?.mount_protocol_mismatch) return { word: '방향 재캘리브레이션 필요', kind: 'warn',
    hint: '현재 버스 프로토콜이 저장된 장착 방향과 맞지 않아요. 아래에서 다시 캘리브레이션하고 메인 프로그램 검증을 받으세요' };
  if (v === false) {
    return { word: '방향 미확인', kind: 'warn',
      hint: st?.posture === 'starting' ? '메인 프로그램이 동작 모드로 들어가지 못해요 (일어설 수 없음). 먼저 대략 보정을 한 번 하세요' : '비뚤게 장착되면 걸을 때 앞으로 쏠려요. 먼저 보정하세요' };
  }
  if (imu?.temporary) return { word: '임시 방향', kind: 'warn', hint: '위쪽 방향만 확인했고 앞쪽은 검증하지 않았어요. 서는 건 괜찮지만 걷지는 마세요' };
  if (live !== false && s === 'missing') return { word: 'IMU를 읽을 수 없음', kind: 'bad', hint: '모듈 배선을 확인하거나 아래에서 칩을 다시 인식하세요' };
  if (live !== false && s === 'frozen') return { word: '읽기값 멈춤', kind: 'bad', hint: '자세가 갱신되지 않아요. 걷지 마세요' };
  // imu 消息还没到时：运动模式下 IMU 正常就说明方向确认过（没确认 robotd 进不了运动模式）
  if (v === true || (v == null && s === 'ok' && st?.mode === 'motion')) {
    const when = imu?.stand_calib_at;
    return { word: '방향 확인됨', kind: 'ok', hint: when ? `마지막 서서 보정: ${when}` : '메인 프로그램이 위쪽과 앞쪽 방향을 검증했어요. 서서 보정은 아직 하지 않았어요' };
  }
  return { word: '알 수 없음', kind: null, hint: '메인 프로그램에 저장된 장착 방향을 아직 읽지 못했어요' };
}

function freshText(st, live, age) {
  if (live === false) return { live: false, text: Number.isFinite(age) ? `${Math.round(age / 1000)}초째 갱신 없음` : '덕에 연결할 수 없음' };
  const a = st?.joints_age_ms;
  if (a == null) return { live: false, text: '없음' };
  if (a >= RULES.stale_ms) return { live: false, text: `${Math.round(a / 1000)}초째 갱신 없음` };
  return { live: true, text: `실시간 · ${(a / 1000).toFixed(1)}초 전` };
}

function StatusCard({ st, imu, live, age }) {
  const S = statusOf(st, imu, live);
  const F = freshText(st, live, age);
  const src = imu?.source;
  const guard = st?.guard;
  return html`<section class=${'board imu-card' + (F.live ? '' : ' imu-stale')}>
    <h3>현재 상태${F.live ? '' : html` <span class="sv-small">(${F.text}, 아래는 연결이 끊기기 전 값)</span>`}</h3>
    <div class="imu-kv">
      <span>방향</span><b class=${'imu-word ' + (S.kind || '')}>${S.kind === 'warn' || S.kind === 'bad' ? html`<span class=${'badge ' + S.kind}>${S.kind === 'bad' ? '×' : '!'}</span>` : S.kind === 'ok' ? '✓ ' : ''}${S.word}</b>
      <span></span><span class="sv-small">${S.hint}</span>
      <span>칩</span><b>${chipLabel(imu)}</b>
      <span>기울기</span><b class="num">${fmt(st?.tilt_deg)}°<small> 수직 기준. 메인 프로그램은 ${guard?.tilt_tolerance_deg ?? 10}° 이내일 때만 걷기를 허용해요</small></b>
      <span>서기 자세</span><b class="num">${st?.hold ? html`HOME과 최대 ${fmt(st.hold.max_error_deg)}° 차이<small> 캘리브레이션 모드 서기 자세 토크 켜기${st.hold.stage === 'holding' ? ': 서 있음' : ': 일어서는 중'}</small>`
        : guard?.max_joint_error_deg != null ? html`HOME과 최대 ${fmt(guard.max_joint_error_deg)}° 차이<small> ${guard.joint_tolerance_deg ?? 5}° 이내면 바로 선 것으로 봐요</small>` : '—'}</b>
      <span>읽기값</span><b class=${'num' + (F.live ? '' : ' imu-dim')}>${F.text}${imu?.reader?.errors ? html`<small> 읽기 오류 ${imu.reader.errors}회</small>` : null}</b>
    </div>
    ${src === 'bus' && imu?.imu_bus?.protocol === 'dxl2' ? html`<p class="sv-small">이 종류의 보드는 샘플 번호, 상태 비트, 센서 읽기값 경과 시간을 제공하지 않아요. 메인 프로그램은 보드가 받은 값이 최신인지, 원시 바이트가 멈췄는지로 읽기값을 확인해요.</p>` : null}
    ${imu?.mount?.quat ? html`<details class="imu-details"><summary>장착 방향 (쿼터니언 w, x, y, z)</summary>
      <code class="num">${imu.mount.quat.map((x) => fmt(x, 4)).join(', ')}</code>${imu.mount.verified ? ' · 검증됨' : ' · 미검증'}
      <p class="sv-small">장착 방식이 바뀌었거나 지난번에 제대로 맞추지 못했다면 아래 ‘IMU 장착 방향’에서 다시 캘리브레이션하고 다시 검증할 수 있어요.</p></details>` : null}
  </section>`;
}

function ChipCard({ imu }) {
  return html`<section class="board imu-card">
    <h3>칩 <span class="sv-small">사용 중: ${chipLabel(imu)}</span></h3>
    <p class="sv-small">서보 버스 ID 200의 보드는 메인 프로그램이 시작할 때 자동으로 인식해요. 지원: FT6, IMU-to-DXL (Feetech), SFLP 124/12 (Dynamixel 2.0). 보드를 바꾸거나 장착 방식이 달라지면 장착 방향을 다시 캘리브레이션하세요.</p>
    <p class="sv-small">I²C 모듈은 처음 부팅하기 전에 연결해야 해요. 나중에 연결했다면 SSH로 덕에 접속해 다음을 실행하세요</p>
    <p><code class="num">sudo microduck-firstboot --detect-imu-only --force</code></p>
    <p class="sv-small">IMU를 다시 감지하고 빠진 시작 설정을 채워 줘요. 실행이 끝나면 메인 프로그램을 한 번 다시 시작하세요.</p>
  </section>`;
}

function blockReason(st, imu, live) {
  if (!st) return '아직 덕에 연결되지 않았어요';
  if (live === false) return '덕에 연결할 수 없어요. 다시 연결될 때까지 기다려 주세요';
  if (imu?.redo?.active) return '장착 방향을 다시 캘리브레이션하는 중이에요. 먼저 메인 프로그램 검증을 끝내거나, 취소하고 원래 파라미터로 복원하세요';
  if (st.posture === 'servo_session') return '서보 페이지가 아직 버스를 쓰고 있어요 (유지 중인 서보가 있으면 자동으로 돌려주지 않아요). 상단의 ‘제어 돌려주기’를 누르세요';
  if (st.posture === 'absent') return '덕의 메인 프로그램이 실행 중이 아니에요';
  if (st.posture === 'starting') return `메인 프로그램이 아직 시작 중이에요${st.start_error ? `: ${st.start_error}` : ''}`;
  if (st.mode === 'commissioning') {
    // 标定模式也能站（fork hold-home，用户 10-21）：站住了就能站着校，方向没确认过也能校（算出整份新方向，第 3 步写进去）
    if (!st.hold) return '캘리브레이션 모드에서 힘이 빠져 있어요. 위의 ‘서기 자세 토크 켜기’를 눌러 일으켜 세우세요 (두 손으로 붙잡아 주세요)';
    if (st.hold.stage !== 'holding') return '일어서는 중이에요. 안정적으로 설 때까지 기다려 주세요';
    if (!okVec(st.gravity) || st.joints_age_ms == null || st.joints_age_ms > RULES.stale_ms) return '실시간 자세 데이터가 없어요';
    return null;
  }
  if (imu?.mount?.verified === false) return '방향이 아직 확인되지 않았어요. 먼저 위의 ‘대략 보정’을 하세요';
  // 站姿没使能：提示先点上面的「站姿使能」（任务 17）
  if (st.posture === 'limp') return '힘이 빠져 있어요. 위의 ‘서기 자세 토크 켜기’를 눌러 일으켜 세우세요 (두 손으로 받쳐 주세요)';
  if (st.posture === 'homing') return '일어서는 중이에요. 안정적으로 설 때까지 기다려 주세요';
  if (st.posture === 'walking') return '걷는 중이에요. 먼저 멈추세요';
  if (st.posture === 'policy') return '정책이 실행 중이라 들어 올리면 다리를 내디뎌요. 게임패드 +를 한 번 눌러 서 있는 상태로 돌아온 뒤에 하세요';
  if (st.posture === 'sitting') return '앉아 있어요. 위의 ‘서기 자세 토크 켜기’를 눌러 일으켜 세우세요';
  if (st.posture !== 'holding') return '지금 자세를 알 수 없어요';
  if (!okVec(st.gravity) || st.joints_age_ms == null || st.joints_age_ms > RULES.stale_ms) return '실시간 자세 데이터가 없어요';
  if (st.imu?.status === 'missing' || st.imu?.status === 'frozen') return 'IMU 읽기값이 비정상이에요. 먼저 배선을 확인하세요';
  return null;
}

// ---------------- 站姿使能 / 失能（任务 17，用户 10-21：「得有个按钮站姿使能、失能」） ----------------
// 「站姿使能」走遥控卡「站起来」同一条路：link.cmd('pad.op', {op: 'stand'})，后端按姿势再判一遍（软着 robot.init、坐着 sit_toggle）；
// 能不能按用手柄快照里遥控卡那颗「站起来」的判断（pd.motion.buttons.stand）。「失能（卸力）」走顶上「卸力」同一条路：link.cmd('relax')。
// 标定模式也能站（用户 10-21：「咱标定也能站姿不就好了吗？非要切到运动模式」）：「站姿使能」发 imu.op hold →
// fork 标定模式的 hold-home，15 颗一起 3 秒转到 HOME 锁住（没有平衡，扶着点），IMU 照常读，站着校准就在标定模式做；
// 「失能」一样走顶上「卸力」（标定模式下 robot.relax 就是总线 relax）。
const POSE_CN = { holding: '서 있음', policy: '서 있음 (정책 실행 중)', walking: '걷는 중', limp: '힘 빠짐', homing: '일어서는 중',
  sitting: '앉아 있음', commissioning: '캘리브레이션 모드 (힘 빠짐)', starting: '메인 프로그램 시작 중', absent: '메인 프로그램 실행 안 됨', servo_session: '서보 조정 중' };
const HOLD_CN = { holding: '캘리브레이션 모드 (서 있음)', ramping: '캘리브레이션 모드 (일어서는 중)' };
const HOLD_CONFIRM = '캘리브레이션 모드 서기 자세 토크 켜기: 서보 15개가 3초 안에 함께 서기 자세로 돌아가 고정돼요.\n'
  + '캘리브레이션 모드는 균형을 잡지 않으니 일어선 뒤에도 붙잡고 있어야 해요. 방향은 서보 페이지에서 설정한 값을 써요 (설정하지 않았다면 메인 프로그램 파일의 값을 그대로 써요).\n두 손으로 덕을 잘 붙잡아 주세요. 계속할까요?';

function StanceCard({ st, imu, pd, link, live }) {
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const commissioning = (st?.mode || imu?.mode) === 'commissioning';
  const open = link.status === 'open';
  const hold = st?.hold || imu?.hold || null;
  const now = !st ? '아직 연결 안 됨' : live === false ? '덕에 연결할 수 없음' : st.posture === 'servo_session' ? POSE_CN.servo_session
    : commissioning && hold ? HOLD_CN[hold.stage] || '캘리브레이션 모드 (서 있음)' : (POSE_CN[st.posture] || '알 수 없음');
  const sb = pd?.motion?.buttons?.stand;              // 遥控卡「站起来」的判断（后端推的手柄快照，1 Hz 也够用）
  const standWhy = !st || live === false ? '덕에 연결할 수 없어요. 다시 연결될 때까지 기다려 주세요'
    : imu?.redo?.active ? '방향을 다시 캘리브레이션하는 동안은 토크 해제 상태를 유지해요. 두 손으로 받쳐 주고, 완료하거나 취소한 뒤에 일으켜 세우세요'
    : st.posture === 'servo_session' ? '서보 페이지가 아직 버스를 쓰고 있어요. 상단의 ‘제어 돌려주기’를 누르세요'
      : st.posture === 'starting' ? '메인 프로그램이 아직 시작 중이에요. 시작될 때까지 기다려 주세요'
        : commissioning ? (hold ? (hold.stage === 'holding' ? '이미 서 있어요' : '일어서는 중이에요') : null)
          : sb && !sb.ok ? sb.why : null;
  const stand = async () => {
    if (commissioning) {
      if (!window.confirm(HOLD_CONFIRM)) return;
      setBusy(true); setMsg(null);
      const r = await link.cmd('imu.op', { op: 'hold' }, 25000);
      setBusy(false);
      setMsg(r.ok ? { ok: true, text: '섰어요. 두 손으로 붙잡은 채 처음 장착 방향 캘리브레이션이나 ‘서서 보정’을 할 수 있어요. 끝나면 ‘토크 끄기’ 또는 상단의 ‘토크 해제’를 누르세요' }
        : { ok: false, text: r.reason || r.error || '일어서지 못했어요' });
      return;
    }
    if (typeof st?.tilt_deg === 'number' && st.tilt_deg > 30
      && !window.confirm(`지금 누워 있어요 (기울기 ${Math.round(st.tilt_deg)}°). 일어설 때 다리에 갑자기 힘이 들어가요. 잘 받쳐 들었나요?`)) return;
    setBusy(true); setMsg(null);
    const r = await link.cmd('pad.op', { op: 'stand' }, 10000);
    setBusy(false);
    setMsg(r.ok ? { ok: true, text: '‘일어서기’ 명령을 보냈어요. 두 손으로 받쳐 주고, 안정적으로 서면 서서 보정을 시작하세요' } : { ok: false, text: r.reason || r.error || '일어서지 못했어요' });
  };
  const relax = async () => {
    setMsg(null);
    const r = await link.cmd('relax', {}, 7000);
    setMsg(r.ok ? { ok: true, text: '토크 해제 명령을 보냈어요. 덕의 힘이 빠지니 붙잡아 주세요' } : { ok: false, text: r.reason || r.error || '토크 해제 명령을 보내지 못했어요. 게임패드 − 를 누르거나 전원을 끄세요' });
  };
  return html`<section class="board imu-card imu-stance">
    <h3>서기 자세 <span class="sv-small">서서 보정하려면 먼저 서 있어야 해요</span></h3>
    <div class="imu-actions">
      <button class="btn-dark imu-stand" disabled=${!!standWhy || busy} onClick=${stand}
        title=${standWhy || '원격 조종 카드의 ‘일어서기’와 같은 동작'}>${busy ? '응답 기다리는 중…' : '서기 자세 토크 켜기'}</button>
      <button class="btn-light imu-relax" disabled=${!open} onClick=${relax}
        title="상단의 ‘토크 해제’와 같은 동작: 서보 15개 모두 토크 해제">토크 끄기 (토크 해제)</button>
      <span class="sv-small imu-stance-now">현재: <b>${now}</b></span>
    </div>
    ${standWhy ? html`<p class="sv-small imu-stance-why">${standWhy}</p>` : null}
    ${imu?.redo?.active ? null : commissioning
      ? html`<p class="sv-small">캘리브레이션 모드에서도 설 수 있어요. 서기 자세 토크 켜기 = 서보 15개가 함께 서기 자세로 돌아가 고정 (균형은 잡지 않으니 붙잡아 주세요). 토크 끄기 = 상단의 ‘토크 해제’, 덕의 힘이 빠지니 붙잡아 주세요. 선 뒤에는 아래의 ‘서서 보정’을 할 수 있어요.</p>`
      : standWhy ? null
        : html`<p class="sv-small">서기 자세 토크 켜기 = 원격 조종 카드의 ‘일어서기’ (두 손으로 받쳐 주세요). 토크 끄기 = 상단의 ‘토크 해제’, 덕의 힘이 빠지니 붙잡아 주세요.</p>`}
    ${msg ? html`<div class=${'banner ' + (msg.ok ? 'warn' : 'bad')} role="status"><span>${msg.text}</span></div>` : null}
  </section>`;
}

/** 采集中这一刻该跟人说的一句话（大字）+ 一句补充（小字）。 */
function collectWords(W) {
  if (W.paused) return [W.paused, ''];
  if (!W.done.still) {
    return [W.moved ? '움직였어요. 처음부터 다시 셀게요' : '덕을 평평한 책상 위에 세우고 손을 떼세요. 건드리지 마세요',
      `덕이 혼자 서 있는 이 3초가 ‘공식 서기 자세’의 기준이 돼요 · ${Math.max(0, RULES.still_s * (1 - W.progress)).toFixed(1)}초 남음`];
  }
  const next = nextTodo(W);
  const n = next ? STEP[next] : null;
  const tip = n ? `두 손으로 몸통 양옆을 잡고 살짝 들어 올리세요 (발이 책상에서 2–3 cm 뜨게). 수평으로 0.5초 멈춘 다음, ${n.short} 방향으로 (${n.how}) 15° 정도 기울이고 1초 동안 멈추세요. 순서는 상관없어요` : '';
  if (W.over) return ['너무 많이 기울었어요. 조금 되돌리세요', tip];
  if (W.repeat) return [`${STEP[W.repeat].cn}: 이미 기록됐어요`, `수평으로 되돌린 뒤 다음 단계를 하세요: ${next ? STEP[next].cn : '다음 방향'}`];
  if (W.needLevel) return ['먼저 수평으로 잠깐 멈추세요', '영점이 기록되지 않았어요. 기울이기 전에 매번 수평으로 0.5초 멈추세요'];
  if (W.inZone && W.cand) return [`${STEP[W.cand].cn}: 그대로 멈추세요…`, '조금만 더 멈추면 기록돼요'];
  return [n ? `다음: ${n.cn}` : '모두 완료', tip];
}

function CollectCard({ st, imu, live, W, act, muted, setMuted }) {
  const block = blockReason(st, imu, live);
  const ph = W.phase;
  const guardErr = st?.guard?.max_joint_error_deg;
  const res = W.result;
  const mute = html`<label class="imu-mute" title="한 방향을 마칠 때마다 소리가 나요"><input type="checkbox" checked=${muted}
    onChange=${(e) => setMuted(e.target.checked)} /> 음소거</label>`;
  let button;
  if (ph === 'collect') button = html`<button class="imu-big rec" onClick=${act.end}><span class="rec-dot"></span>수집 중… (여기를 눌러 종료)</button>`;
  else if (ph === 'solving') button = html`<button class="imu-big" disabled>계산 중…</button>`;
  else if (ph === 'short') button = html`<button class="imu-big" onClick=${act.resume}>이어서 수집</button>`;
  else button = html`<button class="imu-big" disabled=${!!block} onClick=${act.start}>${ph === 'idle' ? '수집 시작' : '다시 수집'}</button>`;
  const [say, sub] = ph === 'collect' ? collectWords(W) : ['', ''];
  return html`<section class="board imu-card imu-collect">
    <h3>서서 보정 <span class="sv-small">약 1분 · 두 손 필요</span>${mute}</h3>
    ${ph === 'idle' ? html`<ol class="imu-howto">
      <li>덕을 세우세요 (위의 ‘서기 자세 토크 켜기’를 누르거나 게임패드 +를 누르고, 걷기는 켜지 마세요). 그다음 ‘수집 시작’을 누르세요.</li>
      <li>평평한 책상 위에 세워 두고 <b>3초 동안 건드리지 마세요</b>.</li>
      <li>덕 뒤에 서서 (덕과 같은 방향을 보면 덕의 왼쪽이 내 왼쪽), 두 손으로 몸통 양옆을 잡고 들어 올린 뒤 <b>앞, 뒤, 왼쪽, 오른쪽으로 한 번씩 기울이세요</b>:
        매번 먼저 수평으로 0.5초 멈추고, 15° 정도 기울여 1초 동안 멈추세요. 순서는 상관없고, 3D 화면의 화살표가 방향을 보여 줘요.</li>
      <li>한 방향을 마치면 그 점이 켜지고 소리가 나요. 네 점이 모두 켜지면 자동으로 끝나고 계산해요.</li>
    </ol>` : null}
    ${ph === 'collect' || ph === 'solving' || ph === 'short' ? html`<div class="imu-live">
      <${DirPad} W=${W} />
      <div class="imu-live-txt">
        ${ph === 'collect' ? html`<p class="imu-say"><b>${say}</b><br /><span class="sv-small">${sub}</span></p>
          ${!W.done.still ? html`<div class="imu-bar" aria-label="정지 진행률"><span style=${{ width: `${Math.round(W.progress * 100)}%` }}></span></div>`
            : html`<p class="imu-tilt num"><b>${fmt(W.live?.t)}°</b><span>수평 기준에서</span></p>`}`
        : ph === 'solving' ? html`<p class="imu-say"><b>수집 완료, 계산 중…</b></p>`
          : html`<p class="imu-say"><b>남은 단계: ${names(W.missing)}</b><br />
            <span class="sv-small">완료한 단계는 그대로 남아 있어요. ‘이어서 수집’을 눌러 남은 단계(${names(W.missing)})를 채우거나, 이번 수집을 버리려면 ‘처음부터’를 누르세요.</span></p>`}
      </div>
    </div>` : null}
    ${ph === 'error' ? html`<div class="banner bad" role="alert"><b>계산 실패</b><span class="more">${W.error}</span></div>` : null}
    ${ph === 'done' && res && !res.ok ? html`<p class="sv-warn">보정하지 못했어요. 원인과 다시 해야 할 단계는 아래 ‘결과’에 있어요.</p>` : null}
    ${block && ph !== 'solving' ? html`<p class="sv-warn">${block}</p>`
      : ph === 'idle' && guardErr != null && guardErr > 5 ? html`<p class="sv-warn">다리가 HOME과 아직 ${fmt(guardErr)}° 차이 나요. 서기 자세가 정확하지 않으면 보정값도 부정확해져요. 먼저 서보 영점을 맞추세요</p>` : null}
    <div class="imu-actions">${button}
      ${ph === 'short' || ph === 'collect' ? html`<button class="btn-light" onClick=${act.start} disabled=${!!block && ph !== 'collect'}>처음부터</button>` : null}</div>
  </section>`;
}

const GRADE = { good: ['좋음', 'ok'], ok: ['사용 가능', 'warn'], coarse: ['대략 보정', 'warn'] };

function ResultCard({ res, imu, link, onRedo }) {
  const [checks, setChecks] = useState({});
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState(null);
  useEffect(() => { setChecks({}); setOut(null); }, [res]);
  if (!res) return null;
  const P = res.parts || {}, Q = res.quality || {}, R = res.rules || {};
  const confirms = res.confirm || [];
  const allChecked = confirms.every((_, i) => checks[i]);
  const [gw, gk] = GRADE[Q.grade] || ['—', ''];
  const redo = (res.redo || []).filter((k) => STEP[k]);
  const save = () => {
    // 站着精校的结果后端已经记进 imu-pending.json；真正写进主程序统一走第 3 步
    setOut({ ok: true, text: '이번 방향을 Studio에 기록했어요. 시작 체크리스트 3단계에서 ‘메인 프로그램에 저장’을 누르세요.' });
    location.hash = '#/';
    setTimeout(() => document.querySelector('[data-step="commit"]')?.scrollIntoView({ block: 'center' }), 300);
  };
  const detail = html`<table class="imu-table num">
      <thead><tr><th>단계</th><th class="r">기울기</th><th class="r">어긋남</th><th class="r">흔들림</th><th></th></tr></thead>
      <tbody>${STEPS.map((k) => { const s = (res.steps || {})[k] || {}; return html`<tr class=${s.ok === false ? 'bad' : ''}
        title=${s.ref ? `영점: ${s.ref}${s.ref_offset_deg != null ? ` (책상 위 정지 자세와 ${fmt(s.ref_offset_deg)}° 차이)` : ''}` : ''}>
        <td>${STEP[k].cn}</td><td class="r">${k === 'still' ? '—' : `${fmt(s.tilt_deg, 0)}°`}</td>
        <td class="r">${s.skew_deg != null ? `${fmt(s.skew_deg, 0)}°` : '—'}</td><td class="r">${s.spread_deg != null ? `${fmt(s.spread_deg)}°` : '—'}</td>
        <td>${s.ok ? '✓' : s.msg || (s.ok === false ? '×' : '')}</td></tr>`; })}</tbody>
    </table>
    ${res.ok && Q.grade !== 'coarse' ? html`<p class="sv-small">자체 점검: 앞뒤 두 번의 차이 ${fmt(Q.fb_pair_deg)}°, 좌우 두 번의 차이 ${fmt(Q.lr_pair_deg)}°, 앞뒤와 좌우의 차이 ${fmt(Q.cross_deg)}°,
      가장 많이 어긋난 단계 ${fmt(Q.max_skew_deg)}° (작을수록 좋아요. 단계별 어긋남 ≤${R.good_skew_deg ?? 10}°, 두 쌍의 차이 ≤${R.good_cross_deg ?? 6}°이면 ‘좋음’,
      어긋남 >${R.skew_max_deg ?? 20}° 또는 두 쌍의 차이 >${R.cross_max_deg ?? 12}°이면 실패)</p>` : null}
    ${res.standard ? html`<p class="sv-small">새 방향: ${res.standard.text}${res.standard.off_deg > 0.5 ? ` (추가로 ${fmt(res.standard.off_deg)}° 벗어남)` : ''}</p>` : null}
    ${res.mount ? html`<details class="imu-details"><summary>새 장착 방향 (쿼터니언 w, x, y, z)</summary><code class="num">${res.mount.map((x) => fmt(x, 6)).join(', ')}</code></details>` : null}`;
  return html`<section class="board imu-card">
    <h3>결과 ${res.ok ? html`<span class=${'imu-grade ' + gk}>${gw}</span>` : html`<span class="imu-grade bad">통과 못 함</span>`}</h3>
    ${!res.ok ? html`<p class="sv-warn">${res.reason}</p>
      ${redo.length ? html`<div class="imu-actions"><button class="btn-dark" onClick=${() => onRedo(redo)}>다시 하기: ${names(redo)}</button>
        <span class="sv-small">다른 단계는 그대로 두고 이 ${redo.length > 1 ? '단계들' : '단계'}만 다시 해요</span></div>` : null}` : html`
      <div class="imu-parts num">
        <div><span>앞뒤</span><b>${sgn(P.pitch_deg)}°</b><small>+ = 서 있을 때 읽기값이 앞으로 기울어짐</small></div>
        <div><span>좌우</span><b>${sgn(P.roll_deg)}°</b><small>+ = 왼쪽으로 기울어짐</small></div>
        <div><span>방위</span><b>${sgn(P.yaw_deg)}°</b><small>수직축 기준 회전, 서 있을 때는 알 수 없음</small></div>
        <div><span>합계</span><b>${fmt(P.total_deg)}°</b><small>현재 방향 대비</small></div>
      </div>`}
    ${res.check ? html`<p class=${res.check.ok ? 'sv-small imu-check' : 'sv-warn imu-check'}>${res.check.ok
      ? `✓ 메인 프로그램이 지금 쓰는 방향과 ${fmt(res.check.diff_deg)}° 차이, 서기 자세 기울기 ${fmt(res.check.tilt_deg)}°: ${res.check.recorded ? '‘확인됨’으로 기록했어요 (개요 시작 체크리스트 2단계)' : '충분히 가깝지만 기록하지 못했어요 (로그 확인)'}`
      : `이번에는 ‘확인됨’으로 기록하지 않아요: ${res.check.why}`}</p>` : null}
    ${(res.notes || []).map((n) => html`<p class="sv-small">· ${n}</p>`)}
    ${res.ok ? html`<details class="imu-details"><summary>상세 데이터</summary>${detail}</details>` : detail}
    ${confirms.map((c, i) => html`<label class="imu-confirm"><input type="checkbox" checked=${!!checks[i]} onChange=${(e) => setChecks({ ...checks, [i]: e.target.checked })} /> ${c}</label>`)}
    ${res.ok ? html`<div class="imu-save">
      <button class="btn-dark" disabled=${!res.mount} onClick=${save}>시작 체크리스트 3단계로</button>
      <span class="sv-small">여기서는 방향만 기록해요. 3단계 ‘메인 프로그램에 저장’에서 메인 프로그램을 다시 시작하고 동작 모드로 전환해요</span>
    </div>` : null}
    ${!res.mount && res.ok ? html`<p class="sv-warn">새 방향을 계산할 수 없어서 (현재 방향을 몰라요) 저장할 수 없어요</p>` : null}
    ${out ? html`<div class=${'banner ' + (out.ok ? 'warn' : 'bad')} role="status"><b>${out.ok ? '기록됨' : '기록 실패'}</b><span class="more">${out.text}</span></div>` : null}
  </section>`;
}

// 站着精校的结果先记在 Studio（imu-pending.json）；写进主程序统一在上手清单第 3 步做。

// ---------------- 方向没确认、站不起来：先粗校 ----------------

function CoarseCard({ st, imu, link, live }) {
  const [opened, setOpened] = useState(false);
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const mode = st?.mode || imu?.mode;
  const redo = imu?.redo || {};
  const context = imuContext(mode, imu);
  useEffect(() => { setOpened(false); setMsg(null); }, [context]);
  const open = link.status === 'open' && live !== false;
  const commissioning = mode === 'commissioning';
  const verified = imu?.mount?.verified === true;
  const working = !!(imu?.job && !imu.job.done && !imu.job.failed);
  const canCollect = commissioning && (!redo.active || ['commissioning', 'finish_failed'].includes(redo.phase));
  const showSteps = canCollect && (!verified || opened || redo.active);
  const startWhy = !open ? '덕에 연결할 수 없어요. 다시 연결될 때까지 기다려 주세요' : working ? '이전 작업이 아직 끝나지 않았어요'
    : commissioning ? null : !redo.can_start ? redo.reason || '지금은 캘리브레이션 모드로 돌아갈 수 없어요. 먼저 토크를 해제하고 읽기값이 갱신될 때까지 기다리세요' : null;
  const run = async (op) => {
    setBusy(true); setMsg(null);
    const r = await link.cmd('imu.op', { op, confirmed: true }, 90000);
    setBusy(false);
    setMsg({ ok: r.ok, text: r.ok ? r.data?.note || (op === 'redo-start'
      ? '캘리브레이션 모드로 돌아왔어요. 토크 해제 상태를 유지하고, 두 손으로 덕을 받친 채 수집을 시작하세요.' : '취소했어요. 원래 장착 방향과 모드를 복원했어요.')
      : r.reason || r.error || '작업이 완료되지 않았어요. 현재 상태를 확인한 뒤 다시 시도하세요' });
  };
  const start = async () => {
    if (startWhy || busy) return;
    if (commissioning) { setMsg(null); setOpened(true); }
    else await run('redo-start');
  };
  return html`<section class="board imu-card imu-coarse">
    <h3>IMU 장착 방향 <span class="sv-small">${redo.active ? '재캘리브레이션 진행 중' : verified ? '저장됨, 다시 검증 가능' : '첫 캘리브레이션'}</span></h3>
    <p class="sv-small">먼저 정지 자세와 앞으로 기울인 자세를 수집해 장착 방향(쿼터니언)을 계산하고, 메인 프로그램이 검증해요. 장착 방식이 바뀌었거나 지난번에 제대로 맞추지 못했다면 다시 할 수 있어요.</p>
    ${imu?.mount_protocol_mismatch ? html`<p class="sv-warn">버스 프로토콜이 저장된 장착 방향과 맞지 않아요. 다시 캘리브레이션해야 하며, 메인 프로그램 검증을 통과해야 이 방향이 확정돼요.</p>` : null}
    ${redo.active ? html`<p class="sv-warn">${canCollect
      ? '이번 재캘리브레이션이 아직 끝나지 않았어요. 두 손으로 덕을 받치고 토크 해제 상태를 유지하세요. 검증을 통과하면 원래 모드로 돌아가요. 취소하고 원래 파라미터로 복원할 수도 있어요.'
      : '캘리브레이션 세션을 전환하거나 복원하는 중이에요. 현재 작업이 끝날 때까지 기다려 주세요. 복원되지 않으면 취소하고 원래 파라미터로 복원할 수 있어요.'}</p>
      <div class="imu-actions"><${TwoStep} label="취소하고 원래 파라미터 복원" ask="덕을 잘 붙잡아 주세요. 원래 방향과 모드로 복원할까요?"
        disabled=${!open || busy || working}
        onConfirm=${() => run('redo-cancel')} busyLabel="복원 중…" /></div>` : null}
    ${!showSteps && !redo.active ? html`<div class="imu-actions"><${TwoStep}
      label="방향 다시 캘리브레이션" ask=${commissioning ? '덕을 잘 붙잡아 주세요. 다시 수집할까요?' : '덕을 잘 붙잡고 토크를 해제했나요? 메인 프로그램을 다시 시작하고 캘리브레이션 모드로 들어갈까요?'}
      cls="btn-dark" disabled=${!!startWhy || busy} title=${startWhy} onConfirm=${start} busyLabel="캘리브레이션 모드로 들어가는 중…" /></div>
      <p class="sv-small">${commissioning
        ? '두 손으로 잘 붙잡아 주세요. 토크를 해제하고 받쳐 들거나, 서기 자세 토크 켜기 후 안정적으로 설 때까지 기다린 다음 다시 수집하세요. '
        : '다시 캘리브레이션하기 전에 먼저 ‘토크 끄기 (토크 해제)’를 누르고 덕을 붙잡아 주세요. 시작할 때와 끝날 때 메인 프로그램이 다시 시작되고, 원래 IMU 방향은 백업돼요. '}서보 영점, 방향, 제한 범위는 그대로 유지돼요. 검증을 통과해야 새 방향을 적용해요.</p>
      ${startWhy ? html`<p class="sv-warn">${startWhy}</p>` : null}` : null}
    ${showSteps ? html`<${CoarseSteps} key=${context} link=${link} disabled=${!open || busy || working} unloadedOnly=${!!redo.active}
      onBegin=${() => setOpened(true)} onDone=${(text) => setMsg({ ok: true, text })} />` : null}
    ${msg ? html`<div class=${'banner ' + (msg.ok ? 'warn' : 'bad')} role="status"><span>${msg.text}</span></div>` : null}
  </section>`;
}

function CoarseSteps({ link, disabled, unloadedOnly, onBegin, onDone }) {
  const [step, setStep] = useState('idle');       // idle / still / fwd / confirm / verifying / done / failed
  const [still, setStill] = useState(null);
  const [res, setRes] = useState(null);
  const [checks, setChecks] = useState({});
  const [out, setOut] = useState(null);
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const grab = async (phase, seconds) => {
    if (disabled || busy) return null;
    onBegin();
    setBusy(true); setOut(null);
    const r = await link.cmd('imu.op', { op: 'coarse-capture', phase, seconds }, 15000);
    if (!alive.current) return null;
    setBusy(false);
    if (!r.ok) { setOut({ ok: false, text: r.reason || r.error || '읽기값을 수집하지 못했어요' }); return null; }
    return r.data || {};
  };
  const takeStill = async () => {
    const d = await grab('still', 3);
    if (!d) return;
    setStill(d); setStep('fwd');
    setOut({ ok: true, text: `정지 자세 읽기값 ${d.n}개를 수집했어요. 이제 몸통 전체를 앞으로 15–30° 기울여 (머리 쪽이 아래로) 그대로 멈춘 다음, 다음 버튼을 누르세요.` });
  };
  const takeFwd = async () => {
    const d = await grab('fwd', 3);
    if (!d) return;
    const samples = [...((still && still.samples) || []), ...(d.samples || [])];
    setBusy(true);
    const r = await link.cmd('imu.op', { op: 'solve', mode: 'coarse', frame: 'body', samples }, 20000);
    if (!alive.current) return;
    setBusy(false);
    if (!r.ok || !r.data || r.data.ok !== true) {
      setStep('failed');
      setOut({ ok: false, text: r.reason || (r.data && r.data.reason) || r.error || '방향을 계산할 수 없어요' });
      return;
    }
    setRes(r.data); setStep('confirm');
    setOut({ ok: true, text: '방향을 계산했어요. 모듈이 실제로 장착된 모습과 비교해 항목을 체크한 뒤 메인 프로그램에 검증을 요청하세요.' });
  };
  const reset = () => { setStep('idle'); setStill(null); setRes(null); setChecks({}); setOut(null); };
  const verify = async () => {
    if (disabled || busy || !res?.mount) return;
    setBusy(true); setStep('verifying'); setOut(null);
    const r = await link.cmd('imu.op', { op: 'verify', confirmed: true, mount_wxyz: res.mount }, 90000);
    if (!alive.current) return;
    if (r.ok) onDone(r.data?.note || '메인 프로그램 검증을 통과했어요. 장착 방향을 저장했어요.');
    setBusy(false);
    if (r.ok) { setStep('done'); setOut({ ok: true, text: (r.data && r.data.note) || '메인 프로그램 검증을 통과했어요. 장착 방향을 캘리브레이션 파일에 저장했어요' }); }
    else { setStep('failed'); setOut({ ok: false, text: r.reason || r.error || '메인 프로그램 검증을 통과하지 못했어요' }); }
  };
  const confirms = (res && res.confirm) || [];
  const allChecked = confirms.every((_, i) => checks[i]);
  const nowStep = step === 'idle' ? 'still' : step;
  return html`<div class="imu-coarse-steps">
    <p class="sv-small">${unloadedOnly
      ? '이번 재캘리브레이션 세션은 끝나면 원래 실행 모드로 돌아가요. 토크 끄기 (토크 해제) 상태를 유지하고 두 손으로 덕을 받쳐 주세요.'
      : '대략 보정은 캘리브레이션 모드에서 해요. ‘서기 자세 토크 켜기’를 누르고 안정적으로 선 뒤 두 손으로 붙잡거나, 토크 끄기 (토크 해제) 후 두 손으로 받쳐 들어도 돼요. 서기 자세 토크 켜기는 관절만 고정하니 계속 잘 붙잡고 있어야 해요.'}
      먼저 덕 전체를 똑바로 세운 채 움직이지 않게 잡고 3초 동안 수집해요. 다음으로 몸통 전체를 앞으로 15–30° 기울여 멈춘 채 3초 동안 수집해요. 컴퓨터가 방향을 계산하면 메인 프로그램이 한 번 더 직접 검증해요.</p>
    ${nowStep === 'still' ? html`<div class="imu-coarse-step">
      <p class="imu-say"><b>① 덕을 붙잡고 똑바로 세운 채 움직이지 마세요</b></p>
      <p class="sv-small">두 손으로 몸통을 잡고, 실제 덕이 발을 아래로 향한 채 똑바로 서도록 한 뒤 움직이지 마세요. 서기 자세 토크 켜기를 했다면 먼저 안정적으로 설 때까지 기다리세요. 화면은 아직 예전 방향으로 표시되니, 화면이 아니라 실제 덕이 똑바로 섰는지를 기준으로 하세요.</p>
      <button class="btn-dark" disabled=${busy || disabled} onClick=${takeStill}>${busy ? '수집 중…' : '정지 자세 수집 (3초)'}</button>
    </div>` : null}
    ${nowStep === 'fwd' ? html`<div class="imu-coarse-step">
      <p class="imu-say"><b>② 몸통 전체를 앞으로 15–30° 기울이고 멈추세요</b></p>
      <p class="sv-small">몸통 전체를 받쳐 들고 머리 쪽이 아래로 가도록 앞으로 천천히 15–30° 기울인 뒤, 3초 동안 그대로 유지하세요. 머리만 돌리지 말고, 좌우로 기울이지도 마세요.</p>
      <div class="imu-actions">
        <button class="btn-dark" disabled=${busy || disabled} onClick=${takeFwd}>${busy ? '수집 / 계산 중…' : '앞으로 기울인 자세 수집 (3초)'}</button>
        <button class="btn-light" disabled=${busy || disabled} onClick=${takeStill}>정지 자세 다시 수집</button>
      </div>
    </div>` : null}
    ${nowStep === 'confirm' && res ? html`<div class="imu-coarse-step">
      <p class="sv-small">대략 보정 결과: ${res.standard ? `${res.standard.text}${res.standard.off_deg > 0.5 ? ` (추가로 ${fmt(res.standard.off_deg)}° 벗어남)` : ''}` : '방향 계산됨'}.
        이번에는 정지 자세와 앞으로 기울인 자세만 수집해서 좌우는 아직 검증하지 않았어요. 나중에 아래의 ‘서서 보정’으로 한 번 더 정밀하게 보정하세요.</p>
      ${(res.notes || []).map((n) => html`<p class="sv-small">· ${n}</p>`)}
      ${confirms.map((c, i) => html`<label class="imu-confirm"><input type="checkbox" checked=${!!checks[i]}
        onChange=${(e) => setChecks({ ...checks, [i]: e.target.checked })} /> ${c}</label>`)}
      <div class="imu-actions">
        <button class="btn-dark" disabled=${busy || disabled || !res.mount || !allChecked} onClick=${verify}>메인 프로그램에 검증 요청</button>
        <button class="btn-light" disabled=${busy} onClick=${reset}>다시 하기</button>
      </div>
      <p class="sv-small"><b>검증을 누르기 전에 먼저 실제 덕을 똑바로 세우고 멈추세요.</b> 누른 뒤에는 안내에 따라 20초 안에 앞으로 15–30° 기울이고 멈추세요.</p>
    </div>` : null}
    ${nowStep === 'verifying' ? html`<div class="imu-coarse-step">
      <p class="imu-say"><b>메인 프로그램 안내에 따라 20초 안에 앞으로 15–30° 기울이세요</b></p>
      <p class="sv-small">계속 두 손으로 받쳐 주세요. 메인 프로그램이 먼저 똑바로 섰는지 확인하고, 그다음 앞으로 기울였는지 확인해요. 검증에 성공하면 저장돼요. 재캘리브레이션 세션이라면 원래 모드로 복원될 때까지 기다려야 해요.</p>
    </div>` : null}
    ${nowStep === 'done' ? html`<p class="sv-small">메인 프로그램 검증을 통과했어요. 방향을 캘리브레이션 파일에 저장했어요. 아래 ‘서서 보정’으로 한 번 더 정밀하게 보정할 수도 있어요.</p>` : null}
    ${nowStep === 'failed' ? html`<div class="imu-actions">
      <button class="btn-dark" onClick=${reset}>다시 하기</button>
      <span class="sv-small">아래의 구체적인 원인에 따라 조치하세요. 재캘리브레이션 세션은 취소하고 원래 파라미터로 복원할 수 있어요.</span>
    </div>` : null}
    ${out ? html`<div class=${'banner ' + (out.ok ? 'warn' : 'bad')} role="status"><span>${out.text}</span></div>` : null}
  </div>`;
}

// ---------------- 后端在做的事（粗校、写入、换芯片）：一步一步报给页面 ----------------
// imu.job = { kind: 'coarse'|'save'|'set_chip'|'detect', title, msg, tilt_deg?, target_deg?, hold?, failed?, done? }
// 托着鸭子的那几步（摆正 ≤5°、低头 15–30°）要看倾角，所以 tilt_deg 放大写

function JobBanner({ job }) {
  if (!job) return null;
  const kind = job.failed ? 'bad' : 'warn';
  return html`<div class=${'banner imu-job ' + kind} role="status" aria-live="polite">
    <b>${job.title || '진행 중'}</b><span class="more">${job.msg || ''}</span>
    ${job.tilt_deg != null ? html`<span class="imu-job-tilt num">${fmt(job.tilt_deg)}°${job.target_deg ? html`<small> / ${job.target_deg}</small>` : null}</span>` : null}
    ${job.hold != null && !job.done ? html`<span class="imu-bar small"><span style=${{ width: `${Math.round(Math.min(1, job.hold) * 100)}%` }}></span></span>` : null}
  </div>`;
}

// 给测试用（不接浏览器也能喂一串读数，看采集怎么走）
export const _test = { RULES, STEPS, TILTS, feed, freshWizard, startCollect, endCollect, resumeCollect, redoSteps,
  missingSteps, payload, findHold, findRef, spreadP90, tiltOf, qRotate };

// ---------------- 页面 ----------------

/** live / age：跟总览同一个判断（app.js 的 Main 里算好传进来）；没传就只看 st.joints_age_ms。 */
export function ImuPage({ st, imu, link, live, age, pd }) {
  const W = useRef(freshWizard());
  const [, bump] = useState(0);
  const redraw = () => bump((n) => n + 1);
  const [res, setRes] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const [muted, setMutedState] = useState(loadMute);
  const mutedRef = useRef(muted);
  const setMuted = (v) => { mutedRef.current = v; setMutedState(v); saveMute(v); };
  const context = imuContext(st?.mode || imu?.mode, imu);

  useEffect(() => {
    W.current = freshWizard(); setRes(null); setMsg(null); redraw();
  }, [context]);

  useEffect(() => {
    if (!feed(W.current, st, live)) return;
    for (const e of W.current.events.splice(0)) if (!mutedRef.current) beep(e);
    redraw();
  }, [st, live]);

  // 采完了：交给后端算（旧方向后端自己从 calibration-status 拿，不用页面传）
  const phase = W.current.phase;
  useEffect(() => {
    if (phase !== 'solving') return undefined;
    let dead = false;
    const w = W.current;
    link.cmd('imu.op', { op: 'solve', frame: 'body', mode: 'full', samples: payload(w) }, 15000).then((r) => {
      if (dead || W.current !== w) return;
      if (r.ok && r.data) { w.phase = 'done'; w.result = r.data; setRes(r.data); }
      else { w.phase = 'error'; w.error = r.reason || r.error || '계산하지 못했어요'; }
      redraw();
    });
    return () => { dead = true; };
  }, [phase, context]);

  const act = {
    start: () => { audioUnlock(); startCollect(W.current, performance.now() / 1000); setRes(null); redraw(); },
    end: () => { endCollect(W.current); redraw(); },
    resume: () => { audioUnlock(); resumeCollect(W.current); redraw(); },
  };
  const onRedo = (steps) => { audioUnlock(); redoSteps(W.current, steps); setRes(null); redraw(); };

  const run = async (args, what, timeout = 15000) => {
    setBusy(true); setMsg(null);
    const r = await link.cmd('imu.op', args, timeout);
    setBusy(false);
    setMsg(r.ok ? { ok: true, text: `${what}: ${r.data?.note || '완료'}` } : { ok: false, text: `${what} 실패: ${r.reason || r.error || '원인 불명'}` });
    return r;
  };
  const w = W.current;
  const S = statusOf(st, imu, live);
  const F = freshText(st, live, age);
  const arrow = w.phase === 'collect' && w.done.still ? nextTodo(w) : null;
  const cue = w.phase === 'collect' ? (!w.done.still ? '3초 정지: 건드리지 마세요' : arrow ? `다음: ${STEP[arrow].cn} (순서 상관없음)` : null) : null;
  return html`<div class="imu-page">
    <header class="sv-head">
      <h1>IMU</h1>
      <span class="sv-metrics num">
        <span>방향 <b>${S.word}</b></span>
        <span>기울기 <b>${fmt(st?.tilt_deg)}°</b>${F.live ? '' : ` (${F.text})`}</span>
        <span>칩 <b>${chipLabel(imu)}</b></span>
      </span>
    </header>
    <div class="sv-sub">IMU는 정책에 ‘몸체가 어느 쪽으로 기울었는지’ 알려 줘요. 덕마다 장착 상태가 달라서, 몇 도 비뚤어져도 서 있을 때는 티가 안 나지만 걷기 시작하면 앞으로 쏠려요 (1호 덕이 10-12에 8.5° 비뚤게 장착돼서 그랬어요). 그래서 다시 보정해야 해요.</div>
    <${JobBanner} job=${imu?.job} />
    ${msg ? html`<div class=${'banner ' + (msg.ok ? 'warn' : 'bad')} role="status"><span>${msg.text}</span>
      <a href="#" onClick=${(e) => { e.preventDefault(); setMsg(null); }}>확인</a></div>` : null}
    <div class="imu-grid">
      <${ImuStage} st=${st} stale=${!F.live} corr=${res?.ok ? res.correction : null} parts=${res?.parts}
        collecting=${w.phase === 'collect'} arrow=${arrow} cue=${cue} />
      <div class="imu-side">
        <${StatusCard} st=${st} imu=${imu} live=${live} age=${age} />
        <${CoarseCard} st=${st} imu=${imu} link=${link} live=${live} />
        <${StanceCard} st=${st} imu=${imu} pd=${pd} link=${link} live=${live} />
        <${CollectCard} st=${st} imu=${imu} live=${live} W=${w} act=${act} muted=${muted} setMuted=${setMuted} />
        <${ResultCard} res=${w.phase === 'done' ? res || w.result : null} imu=${imu} link=${link} onRedo=${onRedo} />
        <${ChipCard} imu=${imu} />
      </div>
    </div>
  </div>`;
}
