// 手柄区块（并进了总览，往下一刷就是：总览重排方案 §1.2）：看手柄现在怎么样、配新手柄（可视化向导）、测急停、
// 网页手柄（图上的键就能按）、网页遥控（站起来 / 开始走 / 坐下、摇杆、技能、动作）。#/pad 是总览上的锚点，打开就滚到这一块。
//
// 数据全来自后端 studio/pad.py 推的 {t:'pad', …}（这一块在屏幕上时 10 Hz，不在 1 Hz）。
// 页面发的指令统一是 link.cmd('pad.op', {op, …})：
//   watch                 我在看手柄这一块（在屏幕上连续 0.3 秒以后每 2 秒一次，后端 6 秒没收到就关掉 padd 旁路、放慢轮询）
//   refresh / scan {seconds} / pair {mac?} / cancel / forget {mac} / keys_done / wizard_reset   配对向导
//   estop_test {action}   测急停：start / cancel
//   drive {open, seq}     进了手柄区（只解开「离开了」，不拿方向盘）；drive {on:false, seq} 离开；drive {on:true, force} 接管
//                         「在手柄区」= 路由是 / 或 /pad ∧ 页面可见 ∧ 这一块在视口里（审查 O1，见下面的 padActivity）
//   sticks {mode,lx,ly,rx,ry,seq}  网页手柄的摇杆（图上的那两个）：-1..1，x 向右、y 向下为正；后端按 padd 的公式
//                         换算成 robot.move / head / pose；按住才发（10 Hz），seq 是页面的递增序号
//   stop {seq}            松手：走路模式发一次 0，头模式头回正，身体模式身体回中。比 stop 旧的帧后端一律丢掉
//   mode {mode, seq}      图上的 Y / B：drive / head / body
//   mode {mode, hb:true}  头、身体模式时每秒报一次「还在」（后端 3 秒没听到就退出）；只续不进：后端已经退出了就回 dropped
//   keys {held, down, seq}   按住的键 LT / RT / X：按下、松开时发，按住时每 0.15 秒报一次（后端 0.45 秒、X 0.3 秒没听到当松开）
//   key {key, src:'svg'}  图上的 A / X / LB / RB / 十字下按下那一下（按 pad.bindings 做）
//   start {expect, src:'svg'}   图上的 Start：后端挑的跟 expect 不一样就拒（状态刚变了）
//   reboot {src:'svg'}    图上的十字右：重启全部舵机（照官方：按一下就发、不用确认；主程序先全身卸力）
//   drive_mode {expect, src:'svg'}   图上的十字上按住 3 秒（计时在页面）：切走路 / 轮滑，expect 是要切到的
//   stand / walk / walk_stop / sit         站起来 / 开始走 / 停下（站好）/ 坐下（后端按姿势再判一遍）
//   skill {name} / sound {tag}             官方技能（robot.do）/ 叫一声（robot.sound）
//   action_start {id, press} / action_hold {press} / action_stop   动作和组合动作：按住才做（每 0.15 秒说一次「还按着」），松手就停；
//                         press 是这一次按下的序号，后端只认同一次按下的续命（代码审查 C7）
// 图上的 Select 走顶上卸力同一条路：link.cmd('relax')，按下就发、什么时候都能按（审查三 V3）。
// 按键作用照鸭子上 fork 的 padd（fork 固件 padd/src/main.rs），键名按手柄上印的字。
// 虚拟手柄：网页发整帧、实体手柄连着就让位，代码是自己写的。
import { html, useState, useEffect, useRef, useCallback } from './vendor/preact-htm.module.js';
import { useGetup } from './getup.js';   // [duck-patch]
import { Duck3D } from './duck3d.js';
import { InlineCamera } from './sensors.js';
import { MotionStudio } from './motion-studio.js';
import { AudioInteraction } from './audio-interaction.js';

const SEND_MS = 100;        // 摇杆按住时每秒发 10 次；松手发一次 0，鸭子 0.5 秒收不到也会自己停（robotd 的 deadman）
const WATCH_MS = 2000;
const HOLD_MS = 150;        // 动作 / 按住的键每 0.15 秒说一次「还按着」；后端 0.45 秒没听到就停
const MODE_HB_MS = 1000;    // 头 / 身体模式每秒报一次「还在」
const MODE_GRACE_MS = 800;  // 刚按了 Y / B：这么久以内以页面自己的为准（后端的快照还没跟上）
const DRIVE_HOLD_MS = 3000; // 十字上按住这么久才切走路 / 轮滑（官方 padd:247-252：走着走着容易靠上去，所以要按住）
const KEY_STALE_MS = 1000;  // 键盘按住时浏览器会一直重复发按下；超过 1 秒没收到当作松开（卡键：审查 12）
const BUSY_MS = 3000;       // 站 / 走 / 坐按下后按钮先变灰，直到姿势变了或 3 秒
const DZ = 0.1;             // 摇杆死区（跟 padd 一样，padd:184-187）：每个轴小于这个当 0
const STICK_TRAVEL = 40;    // 图上的摇杆：手指拖开这么多（图的坐标，图宽 400）算满杆
const WATCH_SETTLE_MS = 300;   // 手柄这一块连续在屏幕上这么久才发 watch（一划而过别开 padd 旁路：审查 O1）
const TAP_MS = 120;         // 触屏：按下这么久没动、也没被浏览器取消（开始滚页面），才算按下（审查 O2）
const TAP_MOVE_PX = 8;      // 触屏：按下以后动了这么多就当是在滚页面
const SCROLL_GUARD_MS = 500;   // 触屏：页面滚动后这么久以内的按下不认（惯性滑动里手指一碰就是这种：审查 O2）
const STICK_GRAB = 30;      // 图上的摇杆：触屏起手区（半径，图的坐标；帽 17）。放大到 30 也不碰旁边的键 / 十字键
let SEQ = 0;
export const nextSeq = () => ++SEQ;   // [duck-patch] joy.js shares this counter (backend fences by seq per connection)

// ---------------- 「在手柄区」：路由是 / 或 /pad ∧ 页面可见 ∧ 手柄这一块在视口里（总览重排审查 O1） ----------------
// 手柄并进总览以后这一块一直挂着（总览只是藏起来、不卸载），以前挂在「挂上 / 卸载」上的清理（全部松开、drive off、
// HoldButton 停、模式心跳）永远不会跑。所以这些都挂在 active 上：由真变假的那一刻全部松开、发 drive {on:false}、
// 马上发一次心跳（pad_visible:false）；由假变真发 drive {open}。路由一变，app.js 在 hashchange 里同步先调 setRoute，
// 不等 IntersectionObserver（藏起来以后 IO 晚一帧才报「不相交」，安全不能押在它上面）。
const ACT = { route: location.hash.replace(/^#/, '') || '/', visible: document.visibilityState === 'visible',
  inView: false, active: false, subs: new Set(), link: null };
function actRecompute(why) {
  // [duck-patch] #/joy (full-screen remote) and #/auto (ToF autopilot) count as being in the pad area whenever visible
  const a = ACT.visible && (((ACT.route === '/' || ACT.route === '/pad') && ACT.inView) || ACT.route === '/joy' || ACT.route === '/auto');
  const changed = a !== ACT.active;
  ACT.active = a;
  for (const fn of ACT.subs) {
    try { fn({ active: a, inView: ACT.inView, changed }, why); } catch (e) { console.error('手柄区的订阅出错', e); }
  }
  if (changed && ACT.link) ACT.link.heartbeat();   // 后端马上知道：10 Hz ↔ 1 Hz（app.py sender 只看 pad_visible）
}
export const padActivity = {
  get active() { return ACT.active; },
  get inView() { return ACT.inView; },
  bind(link) { ACT.link = link; },
  setRoute(route) { ACT.route = route || '/'; actRecompute(`다른 페이지로 이동함(#${ACT.route})`); },
  setInView(v) { if (v !== ACT.inView) { ACT.inView = v; actRecompute('게임패드 영역 밖으로 스크롤함'); } },
  subscribe(fn) { ACT.subs.add(fn); return () => ACT.subs.delete(fn); },
};
document.addEventListener('visibilitychange', () => { ACT.visible = document.visibilityState === 'visible'; actRecompute('페이지가 백그라운드로 전환됨'); });
window.__pad = padActivity;          // 排查用（e2e 也看它）：现在算不算「在手柄区」

// 上手清单的「去做」要直接到位（审查 O17）：配对向导、测急停、配过的手柄、遥控在这一块里面，清单在外面，靠这个小事件
const GO = new Set();
export function padGo(what) { for (const fn of GO) fn(what); }

// 触屏防误触（审查 O2）：总览是往下刷的首页，刷的路上全是一碰就生效的控件
let lastScrollAt = -1e9;
window.addEventListener('scroll', () => { lastScrollAt = performance.now(); }, { passive: true, capture: true });
const scrolledRecently = () => performance.now() - lastScrollAt < SCROLL_GUARD_MS;
const isTouch = (e) => e.pointerType === 'touch' || e.pointerType === 'pen';
// 触屏上的一次按下：TAP_MS 内没动（< TAP_MOVE_PX）、没被浏览器取消才算按下（press），之后松手 / 被取消 = release；
// TAP_MS 以内就松手 = 点一下（tap，没给就什么都不做）；动了、被取消 = 什么都不做（是在滚页面）。
// 不 preventDefault：浏览器照样能拿这一下去滚页面（它一滚就发 pointercancel）。回一个「作废」函数
function touchHold(e, { press, release, tap }) {
  const pid = e.pointerId, x0 = e.clientX, y0 = e.clientY;
  let phase = 'pending';
  const off = () => {
    clearTimeout(timer);
    window.removeEventListener('pointermove', mv, true);
    window.removeEventListener('pointerup', up, true);
    window.removeEventListener('pointercancel', cc, true);
  };
  const mv = (ev) => {
    if (ev.pointerId !== pid || phase !== 'pending') return;
    if (Math.hypot(ev.clientX - x0, ev.clientY - y0) >= TAP_MOVE_PX) { phase = 'gone'; off(); }
  };
  const up = (ev) => {
    if (ev.pointerId !== pid) return;
    const was = phase; phase = 'gone'; off();
    if (was === 'pending' && tap) tap(); else if (was === 'held' && release) release();
  };
  const cc = (ev) => {
    if (ev.pointerId !== pid) return;
    const was = phase; phase = 'gone'; off();
    if (was === 'held' && release) release();
  };
  const timer = setTimeout(() => { if (phase !== 'pending') return; phase = 'held'; window.removeEventListener('pointermove', mv, true); press(); }, TAP_MS);
  window.addEventListener('pointermove', mv, true);
  window.addEventListener('pointerup', up, true);
  window.addEventListener('pointercancel', cc, true);
  return () => { if (phase === 'held' && release) release(); phase = 'gone'; off(); };
}

// ---------------- 各型号：键名、外形、怎么进配对状态 ----------------

const KINDS = {
  xbox: {
    label: 'Xbox 게임패드', layout: 'xbox',
    names: { south: 'A', east: 'B', west: 'X', north: 'Y', lb: 'LB', rb: 'RB', lt: 'LT', rt: 'RT', select: '보기', start: '메뉴', home: 'Xbox', l3: '왼쪽 스틱 누르기', r3: '오른쪽 스틱 누르기' },
    how: ['Xbox 버튼을 짧게 눌러 전원을 켜세요(길게 누르면 전원이 꺼지니 길게 누르지 마세요).', '이어서 위쪽 USB-C 포트 옆의 작은 페어링 버튼을 Xbox 불빛이 ‘빠르게 깜빡일’ 때까지 누르세요. 천천히 깜빡이면 켜져 있지만 페어링 중은 아니에요.', 'Xbox 게임패드는 기기 하나만 기억해요. PC나 휴대폰과 페어링한 적이 있어 연결되지 않으면 먼저 그쪽에서 삭제하세요.'],
  },
  ps: {
    label: 'PS5 / PS4 게임패드', layout: 'ps',
    names: { south: '×', east: '○', west: '□', north: '△', lb: 'L1', rb: 'R1', lt: 'L2', rt: 'R2', select: 'Create', start: 'Options', home: 'PS', l3: 'L3', r3: 'R3' },
    how: ['Create 버튼과 PS 버튼을 라이트 바가 빠르게 깜빡일 때까지 함께 누르고 있으세요.', 'PS 게임패드는 덕에서 공식 테스트되지 않았어요. 페어링 후 아래에서 모든 버튼을 한 번씩 눌러 맞는지 확인하세요.'],
  },
  switch: {
    label: 'Switch Pro 계열(G50 Pro 포함)', layout: 'switch',
    names: { south: 'B', east: 'A', west: 'Y', north: 'X', lb: 'L', rb: 'R', lt: 'ZL', rt: 'ZR', select: '−', start: '+', home: 'Home', l3: '왼쪽 스틱 누르기', r3: '오른쪽 스틱 누르기' },
    how: ['G50 Pro: 먼저 뒷면 모드 스위치를 S(Switch 모드)로 옮기세요.', '위쪽 USB-C 포트 옆의 작은 Sync 버튼을 작은 불빛들이 왔다 갔다 할 때까지 누르고 있으세요.'],
  },
  generic: {
    label: '기타 게임패드', layout: 'xbox',
    names: { south: '하', east: '우', west: '좌', north: '상', lb: 'L1', rb: 'R1', lt: 'L2', rt: 'R2', select: 'Select', start: 'Start', home: 'Home', l3: 'L3', r3: 'R3' },
    how: ['설명서대로 페어링 상태로 만드세요(보통 불빛이 빠르게 깜빡여요).', '모드 스위치(Android / iOS / Switch / X-input)가 있으면 Switch나 X-input을 고르세요. Android 모드는 버튼을 잘못 인식할 때가 많아요.'],
  },
};
const kindOf = (k) => KINDS[k] || KINDS.generic;

// 按键作用：照鸭子上 fork 的 padd（审查三 附 1）。role 是位置：south = 右边四个键最下面那个。
// does = 实体手柄；web = 网页手柄图上按的跟实体不一样的地方（没写就是一样）；off = 网页图上这颗键灰着的原因
const ROLLER_NOTE = ' (롤러 모드에서는 다른 기능)';
const FUNCS = [
  { role: 'ls', group: 'main', name: () => '왼쪽 스틱', does: '걷기: 앞뒤, 좌우 이동 · 머리 모드: 머리 돌리기, 고개 들기/숙이기 · 몸 모드: 높낮이, 쪼그리기',
    web: '웹: 누른 지점을 중심으로 드래그해요(누른 위치로 바로 가지 않아요). 손을 떼면 가운데로 돌아와요' },
  { role: 'rs', group: 'main', name: () => '오른쪽 스틱', does: '걷기: 회전 · 머리 모드: 목 숙이기/젖히기, 고개 기울이기 · 몸 모드: 앞뒤좌우 기울이기' },
  { role: 'start', group: 'main', does: '토크 해제됨 / 앉음: 토크를 켜고 서기 자세로 바로 복귀 · 서서 유지 중: 걷기 시작(정책 켜기) · 걷는 중: 멈추고 서기 자세로 복귀(정책 끄기)',
    web: '웹: 현재 자세에 맞는 동작 하나를 해요(지금 누르면 무엇을 하는지 그림 아래에 표시돼요). 앉아 있으면 ‘일어서기’를 해요(sitstand로 일어나 더 부드러워요. 실제 게임패드는 서기 자세로 바로 복귀). 걷는 중이면 먼저 멈춘 뒤 서기 자세로 돌아가요(점진 전환 없음)' },
  { role: 'select', group: 'main', does: '짧게 누르기(뗄 때): 토크 해제 = 비상 정지. 덕이 축 늘어지니 붙잡아 주세요. Start를 다시 누르면 일어서요', danger: '2초 길게 누르기: 앉기, 토크 해제, 전원 끄기',
    web: '웹: 누르는 즉시 토크 해제(위쪽 ‘토크 해제’와 같은 경로, 언제든 누를 수 있어요). 웹에서는 전원을 끄지 않아요' },
  { role: 'dd', group: 'main', name: () => '십자 아래', does: '앉기 ↔ 일어서기', bind: 'dpad_down', web: '웹: 앉아 있는지에 따라 ‘앉기’ 또는 ‘일어서기’를 해요' },
  { role: 'south', group: 'skill', does: '고개 숙여 줍기(ground pick)', bind: 'a' },
  { role: 'west', group: 'skill', does: '앞구르기. 누르고 있으면 계속 굴러요', bind: 'x' },
  { role: 'lb', group: 'skill', does: '왼발 차기', bind: 'lb' },
  { role: 'rb', group: 'skill', does: '오른발 차기', bind: 'rb' },
  { role: 'rt', group: 'skill', does: '부리 벌리기 + 꽥 소리(서 있기만 하면 부리를 움직일 수 있어요. 걷지 않아도 돼요)' },
  { role: 'lt', group: 'skill', does: '부리 벌리기. 누르고 있는 동안 계속 ‘wheee’' },
  { role: 'north', group: 'mode', does: '머리 모드: 스틱이 머리를 조종하고 몸은 움직이지 않아요. 다시 누르면 걷기로 돌아가요', imu: true },
  { role: 'east', group: 'mode', does: '몸 모드: 스틱으로 선 채 몸을 기울이거나 쪼그려요. 다시 누르면 걷기로 돌아가요' },
  { role: 'dr', group: 'other', name: () => '십자 오른쪽', does: '모든 서보 재시작(과부하 보호가 작동했을 때): 먼저 전신 토크 해제 후 재시작하고, 그다음 Start를 눌러 일어서요',
    web: '웹: 같아요. 한 번 누르면 확인 없이 재시작해요(공식 방식). 덕이 먼저 축 늘어지니 붙잡아 주세요' },
  { role: 'du', group: 'other', name: () => '십자 위', does: '3초 길게 누르기: 걷기 / 롤러 전환(바퀴를 달았을 때만). 소리 한 번은 걷기, 두 번은 롤러. 서기 자세로 돌아간 뒤 전환해요',
    web: '웹: 여기서도 3초 길게 눌러야 해요. 3초 전에 떼면 전환하지 않아요. 롤러 모델이 없으면 메인 프로그램이 거부해요' },
  { role: 'dl', group: 'other', name: () => '십자 왼쪽', does: '걷기 모드에서는 기능 없음(롤러 모드: 2초 길게 눌러 A 버튼을 웅크리기 / 회전 중에서 전환)', off: `걷기 모드에서는 기능 없음${ROLLER_NOTE}` },
  { role: 'home', group: 'other', does: '덕에서는 기능 없음(게임패드 자체 전원 버튼)', off: '기능 없음' },
  { role: 'l3', group: 'other', does: '걷기 모드에서는 기능 없음(롤러 모드: 넘어졌을 때 롤러 일어서기 테스트)', off: `걷기 모드에서는 기능 없음${ROLLER_NOTE}` },
  { role: 'r3', group: 'other', does: '기능 없음', off: '기능 없음' },
];
const FUNC = Object.fromEntries(FUNCS.map((f) => [f.role, f]));
// 图上按位置的键 → 后端的名字
const ROLE_BIND = { south: 'a', west: 'x', lb: 'lb', rb: 'rb', dd: 'dpad_down' };
const ROLE_HELD = { lt: 'lt', rt: 'rt', west: 'x' };
const MODE_CN = { drive: '걷기', head: '머리 모드', body: '몸 모드' };
const DRIVE_CN = { walk: '걷기', roller: '롤러' };
const SKILL_CN = { ground_pick: '숙여 줍기', roulade: '앞구르기', kick_left: '왼발 차기', kick_right: '오른발 차기', sit_toggle: '앉기 ↔ 일어서기', roller_stand: '롤러 일어서기' };
// 官方默认的按键绑定（fork robotd-params lib.rs:175-215，后端 pad_drive.DEFAULT_BIND 同一份）；robotd 的 pad.bindings 改过的以它为准
const DEFAULT_BIND = { a: 'ground_pick', x: 'roulade', lb: 'kick_left', rb: 'kick_right', dpad_down: 'sit_toggle' };
const BIND_ROLE = { a: 'south', x: 'west', lb: 'lb', rb: 'rb', dpad_down: 'dd' };

const STEP_ICON = { ok: '✓', fail: '×', bad: '×', doing: '', todo: '', skip: '–', unk: '?' };
const fmtMs = (ms) => (ms == null ? '—' : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)}초`);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const cx = (...xs) => xs.filter(Boolean).join(' ');

// ---------------- 手柄示意图（自己画的） ----------------

// Start / Select 在图上拉开一点（审查三 V3：挨着的话点 Start 容易点成卸力），点击区比画出来的大（pd-hit）
const LAYOUT = {
  xbox: { ls: [120, 100], dpad: [158, 152], face: [282, 100], rs: [243, 152], select: [172, 98], start: [228, 98], home: [200, 70] },
  switch: { ls: [120, 100], dpad: [158, 152], face: [282, 100], rs: [243, 152], select: [170, 82], start: [230, 82], home: [214, 112] },
  ps: { ls: [158, 156], dpad: [118, 100], face: [282, 100], rs: [242, 156], select: [150, 64], start: [250, 64], home: [200, 118], touch: true },
};
// 图上每个键外侧的小字：[x, y, text-anchor]。三种外形分开排，避免字压到键或别的字（十字上「按住 3 秒·轮滑」不写：只有装轮子才用、又挤，按键表里有）；
// 手机宽度只留 Start / Select（CSS 隐藏其余），这两个也在这里定位。
const NOTES = {
  xbox: { select: [170, 119], start: [236, 119], x: [253, 85], dr: [185, 137, 'start'], dd: [158, 190] },
  switch: { select: [170, 64], start: [230, 64], x: [256, 85], dr: [185, 137, 'start'], dd: [158, 190] },
  ps: { select: [135, 68, 'end'], start: [250, 52], x: [250, 85], dr: [147, 104, 'start'], dd: [104, 134] },
};
const HIT_W = 34, HIT_H = 28;      // Start / Select 的点击区（图的坐标）
const BODY = 'M128 44C96 44 70 52 56 74C40 100 26 150 22 190C19 222 38 240 60 240C80 240 92 226 104 206C114 190 124 180 144 180L256 180C276 180 286 190 296 206C308 226 320 240 340 240C362 240 381 222 378 190C374 150 360 100 344 74C330 52 304 44 272 44C240 44 226 52 200 52C174 52 160 44 128 44Z';
// 手柄顶上每边两颗：前面一排是肩键（LB / RB，贴着外壳上沿），后面一排是扳机（LT / RT，更高、更靠外），中间留空隙
const SHOULDER = { l: { x: 80, w: 72 }, r: { x: 248, w: 72 } };            // y 26–50，下半截被外壳盖住
const TRIGGER = { l: { x: 62, w: 62 }, r: { x: 276, w: 62 } };             // y -10–18
const SH_Y = 26, SH_H = 24, TR_Y = -10, TR_H = 28;

// ctl：网页手柄控制器（useVpad 给的）。有它，图上的键就能按（跟实体手柄干一样的活）；没有就只是示意图。
// 镜像（实体手柄连着）时 live 是实体手柄的按键，图只跟着它显示；不镜像时 live 是网页上按着的。
function GamepadSvg({ kind, live, seen, ctl, keys }) {
  const k = kindOf(kind);
  const L = LAYOUT[k.layout] || LAYOUT.xbox;
  const b = live?.buttons || {};
  const ax = live?.axes || {};
  const on = (r) => !!b[r];
  const was = (r) => !!(seen && seen.includes(r));
  const N = NOTES[k.layout] || NOTES.xbox;
  // 能改绑的键：以后端 motion.keys 推来的 does 为准（A / X / LB / RB / 十字下）；没有就按官方默认
  const does = (role) => {
    const row = keys?.[ROLE_BIND[role]];
    if (row && typeof row.does === 'string' && row.does) return row.does;
    const skill = DEFAULT_BIND[ROLE_BIND[role]];
    return SKILL_CN[skill] || skill || '';
  };
  const noteAt = (text, [x, y, anchor = 'middle'], extra) => html`<text class=${cx('pd-key-note', extra)} x=${x} y=${y} text-anchor=${anchor} aria-hidden="true">${text}</text>`;
  // 能按的键：role=button + aria-label（键名 + 作用），按下 / 松开交给 ctl；不能按的加 pd-key-off，<title> 写原因（鼠标放上去就看到）
  const act = (r) => {
    if (!ctl) return { info: null, props: {} };
    const info = ctl.info(r);
    const f = FUNC[r];
    const name = f?.name ? f.name() : k.names[r] || r;
    const say = `${name}: ${info.ok ? info.does : info.why}`;
    return { info, say, props: {
      role: 'button', 'aria-label': say, 'aria-disabled': info.ok ? 'false' : 'true', 'data-role': r,
      onPointerDown: (e) => ctl.down(r, e), onPointerUp: (e) => ctl.up(r, e), onPointerCancel: (e) => ctl.up(r, e),
      onLostPointerCapture: (e) => ctl.up(r, e), onContextMenu: (e) => e.preventDefault(),
    } };
  };
  const tip = (a) => (a.info ? html`<title>${a.say}</title>` : null);
  // 镜像时图在显示实体手柄：不画成灰的（只是网页上按了不收，title 里写着）
  const offc = (a) => a.info && !a.info.ok && !ctl.mirror && 'pd-key-off';
  const cls = (r, a, extra) => cx('pd-key', on(r) && 'pd-on', was(r) && 'pd-seen', r === 'select' && 'pd-estop',
    a.info && 'pd-press', offc(a), extra);
  const scale = (e) => (e.currentTarget.ownerSVGElement || e.currentTarget).getBoundingClientRect().width / 400;
  const stick = (r, [x0, y0], x, y, press) => {
    const t = 12;
    const a = act(r);
    const side = r === 'ls' ? 'l' : 'r';
    // 图上的摇杆底座：鼠标从哪儿按都行；触屏只认中间圆帽上那块透明的 HTML（pd-ov，下面），底座上起手的是在滚页面（审查 O2）
    const sp = ctl ? { role: 'button', 'aria-label': a.say, 'data-role': r, onContextMenu: (e) => e.preventDefault(),
      onPointerDown: (e) => ctl.stickDown(side, e, scale(e) * STICK_TRAVEL, false), onPointerMove: (e) => ctl.stickMove(side, e),
      onPointerUp: (e) => ctl.stickUp(side, e), onPointerCancel: (e) => ctl.stickUp(side, e),
      onLostPointerCapture: (e) => ctl.stickUp(side, e) } : {};
    return html`<g class=${cx('pd-stick', on(press) && 'pd-on', was(r) && 'pd-seen', a.info && 'pd-press', offc(a))} ...${sp}>
      <circle class="pd-stick-base" cx=${x0} cy=${y0} r="27"></circle>
      <circle class="pd-stick-cap" cx=${x0 + clamp(x || 0, -1, 1) * t} cy=${y0 + clamp(y || 0, -1, 1) * t} r="17"></circle>
      <text x=${x0} y=${y0 + 44} class="pd-cap">${r === 'ls' ? 'L' : 'R'}</text>
      ${ctl ? html`<circle class="pd-hit" cx=${x0} cy=${y0} r="34"></circle>` : null}${tip(a)}
    </g>`;
  };
  const face = ([x0, y0]) => [['north', 0, -23], ['south', 0, 23], ['west', -23, 0], ['east', 23, 0]].map(([r, dx, dy]) => {
    const a = act(r);
    return html`<g class=${cls(r, a)} ...${a.props}>
      <circle cx=${x0 + dx} cy=${y0 + dy} r="11.5"></circle>
      <text x=${x0 + dx} y=${y0 + dy + 4}>${k.names[r]}</text>${tip(a)}</g>`;
  });
  const dkey = (r, x, y, w, h) => {
    const a = act(r);
    return html`<g class=${cls(r, a)} ...${a.props}><rect x=${x} y=${y} width=${w} height=${h} rx="3"></rect>${tip(a)}</g>`;
  };
  const dpad = ([x0, y0]) => html`<g>
    ${dkey('du', x0 - 7, y0 - 25, 14, 18)}${dkey('dd', x0 - 7, y0 + 7, 14, 18)}
    ${dkey('dl', x0 - 25, y0 - 7, 18, 14)}${dkey('dr', x0 + 7, y0 - 7, 18, 14)}
    <rect class="pd-dpad-mid" x=${x0 - 7} y=${y0 - 7} width="14" height="14"></rect></g>`;
  // 扳机：按多深就从下往上填多深；数字扳机（Switch 的 ZL / ZR）按下就是满的
  const trig = (r, side) => {
    const { x, w } = TRIGGER[side];
    const v = clamp(ax[r] ?? (on(r) ? 1 : 0), 0, 1);
    const pressed = on(r) || v > 0.5;
    const a = act(r);
    // 字：没按满时是黑字带白边（一半黑一半白的底上都看得清），按满了换白字
    return html`<g class=${cx('pd-key', 'pd-trig', pressed && 'pd-on', was(r) && 'pd-seen', v > 0.95 && 'pd-trig-hi', a.info && 'pd-press', offc(a))} ...${a.props}>
      <rect x=${x} y=${TR_Y} width=${w} height=${TR_H} rx="9"></rect>
      ${v > 0.02 ? html`<rect class="pd-fill" x=${x} y=${TR_Y + TR_H * (1 - v)} width=${w} height=${TR_H * v} rx=${v > 0.3 ? 9 : 3}></rect>` : null}
      <text x=${x + w / 2} y=${TR_Y + 18}>${k.names[r]}</text>${tip(a)}</g>`;
  };
  const shoulder = (r, side) => {
    const { x, w } = SHOULDER[side];
    const a = act(r);
    return html`<g class=${cls(r, a, 'pd-shoulder')} ...${a.props}>
      <rect x=${x} y=${SH_Y} width=${w} height=${SH_H} rx="10"></rect>
      <text x=${x + w / 2} y=${SH_Y + 12.5}>${k.names[r]}</text>${tip(a)}</g>`;
  };
  const small = (r, [x0, y0], text) => {
    const a = act(r);
    return html`<g class=${cls(r, a)} ...${a.props}><rect x=${x0 - 13} y=${y0 - 7} width="26" height="14" rx="7"></rect>
      <text x=${x0} y=${y0 + 3.5} class="pd-small">${text}</text>
      ${ctl ? html`<rect class="pd-hit" x=${x0 - HIT_W / 2} y=${y0 - HIT_H / 2} width=${HIT_W} height=${HIT_H} rx="8"></rect>` : null}${tip(a)}</g>`;
  };
  const home = () => {
    const a = act('home');
    return html`<g class=${cls('home', a)} ...${a.props}><circle cx=${L.home[0]} cy=${L.home[1]} r="10"></circle>${tip(a)}</g>`;
  };
  const mode = ctl?.mode && ctl.mode !== 'drive' ? MODE_CN[ctl.mode] : null;
  // 盖在图上的透明 HTML 块（审查 O2）：整张图在手机上能用来滚页面（touch-action: pan-y），只有两个摇杆的圆帽和 Select
  // 的点击区不让滚（touch-action: none）。SVG 子元素上的 touch-action 各浏览器认不认没核实，所以用 HTML 块接触摸。
  // 位置按图的坐标（viewBox 0 -16 400 266）换成百分比；鼠标点到这里也一样管用
  const pct = (x, y, w, h) => ({ left: `${(x / 400) * 100}%`, top: `${((y + 16) / 266) * 100}%`, width: `${(w / 400) * 100}%`, height: `${(h / 266) * 100}%` });
  const travel = (e) => (e.currentTarget.parentElement.getBoundingClientRect().width / 400) * STICK_TRAVEL;
  const ovStick = (r, [x0, y0]) => {
    const side = r === 'ls' ? 'l' : 'r';
    return html`<span class="pd-ov pd-ov-stick" data-ov=${r} aria-hidden="true" style=${pct(x0 - STICK_GRAB, y0 - STICK_GRAB, STICK_GRAB * 2, STICK_GRAB * 2)}
      onContextMenu=${(e) => e.preventDefault()}
      onPointerDown=${(e) => ctl.stickDown(side, e, travel(e), true)} onPointerMove=${(e) => ctl.stickMove(side, e)}
      onPointerUp=${(e) => ctl.stickUp(side, e)} onPointerCancel=${(e) => ctl.stickUp(side, e)}
      onLostPointerCapture=${(e) => ctl.stickUp(side, e)}></span>`;
  };
  const [sx, sy] = L.select;
  return html`<div class="pd-svgbox">
    <svg class=${cx('pd-svg', ctl && 'pd-svg-live')} viewBox="0 -16 400 266" role=${ctl ? 'group' : 'img'}
    aria-label=${ctl ? `${k.label}: 그림의 버튼을 실제 게임패드처럼 누를 수 있어요` : `${k.label} 그림, 누른 버튼은 검게 바뀌어요`} onContextMenu=${ctl ? (e) => e.preventDefault() : undefined}>
    ${trig('lt', 'l')}${trig('rt', 'r')}
    ${shoulder('lb', 'l')}${shoulder('rb', 'r')}
    <path class="pd-body" d=${BODY}></path>
    ${L.touch ? html`<rect class="pd-touch" x="168" y="54" width="64" height="40" rx="8"></rect>` : null}
    ${mode ? html`<g class="pd-modetag"><rect x="164" y="22" width="72" height="20" rx="10"></rect><text x="200" y="36">${mode}</text></g>` : null}
    ${stick('ls', L.ls, ax.lx, ax.ly, 'l3')}
    ${stick('rs', L.rs, ax.rx, ax.ry, 'r3')}
    ${dpad(L.dpad)}
    ${face(L.face)}
    ${small('select', L.select, k.names.select.length > 2 ? '' : k.names.select)}
    ${small('start', L.start, k.names.start.length > 2 ? '' : k.names.start)}
    ${home()}
    ${noteAt('부리 벌리기', [56, 7, 'end'])}
    ${noteAt('부리·꽥', [344, 7, 'start'])}
    ${noteAt(does('lb'), [74, 41, 'end'])}
    ${noteAt(does('rb'), [326, 41, 'start'])}
    ${noteAt('머리 모드', [282, 60])}
    ${noteAt('몸 모드', [321, 104, 'start'])}
    ${noteAt(does('south'), [321, 129, 'start'])}
    ${noteAt(does('west'), N.x)}
    ${noteAt(`서기 / 모델 제어`, N.start, 'pd-key-note-main')}
    ${noteAt('토크 해제(비상 정지)', N.select, 'pd-key-note-main pd-note-danger')}
    ${noteAt('서보 재시작', N.dr)}
    ${noteAt(does('dd'), N.dd)}
    </svg>
    ${ctl ? html`${ovStick('ls', L.ls)}${ovStick('rs', L.rs)}
      <span class="pd-ov pd-ov-select" data-ov="select" aria-hidden="true" style=${pct(sx - HIT_W / 2, sy - HIT_H / 2, HIT_W, HIT_H)}
        onContextMenu=${(e) => e.preventDefault()} onPointerDown=${(e) => ctl.down('select', e)}
        onPointerUp=${(e) => ctl.up('select', e)} onPointerCancel=${(e) => ctl.up('select', e)}></span>` : null}
  </div>`;
}

// ---------------- 按键表（按这款手柄印的字） ----------------

function KeyName({ f, k }) {
  const n = f.name ? f.name() : k.names[f.role];
  return html`<span class="pd-chip">${n}</span>`;
}

function Legend({ kind, live, bindings, imuHead }) {
  const k = kindOf(kind);
  const b = live?.buttons || {};
  const ax = live?.axes || {};
  const moved = (r) => (r === 'ls' ? Math.hypot(ax.lx || 0, ax.ly || 0) > 0.25 : r === 'rs' ? Math.hypot(ax.rx || 0, ax.ry || 0) > 0.25
    : r === 'lt' || r === 'rt' ? (ax[r] || 0) > 0.3 : false);
  const bound = (f) => {
    const x = f.bind && (bindings || []).find((y) => y.button === f.bind);
    if (!x || !x.overridden) return null;
    return x.skill ? `변경됨: ${SKILL_CN[x.skill] || x.skill}${x.error ? ` (${x.error})` : ''}` : '이 버튼은 꺼져 있어요';
  };
  // Y：鸭子上 robotd.toml 开了 [pad_imu_head_control]、手柄又有陀螺仪时，实体手柄的 Y 是「头跟着手柄的姿态走」（fork padd:1044-1093）。
  // 浏览器没有手柄的姿态：网页上的 Y 一直是「摇杆管头」（审查三 V18）
  const does = (f) => {
    if (f.imu && imuHead) return '실제 게임패드: 머리가 게임패드 자세를 따라가요(게임패드에 자이로가 있어야 해요). 스틱은 평소처럼 걷기. 다시 누르면 머리가 그 자리에 멈춰요';
    return bound(f) || f.does;
  };
  const web = (f) => (f.imu ? (imuHead ? '웹: 스틱이 머리를 조종해요(브라우저는 게임패드 자세를 읽을 수 없어요)' : imuHead == null ? '웹: 스틱이 머리를 조종해요(실제 게임패드의 ‘자이로 머리 조종’ 설정 여부를 읽지 못했어요)' : null)
    : f.off ? `웹: 비활성(${f.off})` : f.web);
  const row = (f) => html`<div class=${cx('pd-row', (b[f.role] || moved(f.role)) && 'pd-on')}>
    <${KeyName} f=${f} k=${k} />
    <span class="pd-does">${does(f)}${f.danger ? html`<br /><b class="pd-danger">${f.danger}</b>` : null}
      ${web(f) ? html`<small class="pd-web">${web(f)}</small>` : null}</span>
  </div>`;
  const group = (g) => FUNCS.filter((f) => f.group === g).map(row);
  return html`<div class="pd-legend">
    <div class="pd-legend-h">자주 쓰는 버튼</div>${group('main')}
    <div class="pd-legend-h">스킬</div>${group('skill')}
    <div class="pd-legend-h">스틱 조종 대상 전환</div>${group('mode')}
    <details class="pd-other"><summary>기타 버튼</summary>${group('other')}</details>
    ${k.layout === 'switch' ? html`<p class="pd-note">Switch 계열 게임패드는 A와 B 위치가 Xbox와 반대예요. 표는 위치 기준이에요. 오른쪽 네 버튼 중 ‘맨 아래’ 버튼이 ‘A’ 역할을 하며, 게임패드에는 ${k.names.south}(으)로 적혀 있어요. 덕에서 한 번 더 확인해야 해요.</p>` : null}
    ${live?.device?.keys_unverified ? html`<p class="pd-note">Xbox 게임패드의 X, Y 버튼 위치는 추정이며 아직 덕에서 확인하지 못했어요. X를 눌렀는데 그림에서 Y가 켜지면 알려 주세요.</p>` : null}
    ${live?.other?.length ? html`<p class="pd-note">표에 없는 버튼이 눌려 있어요: ${live.other.join(', ')} (padd가 인식하지 못할 수도 있어요. 대개 이 게임패드의 추가 버튼이에요)</p>` : null}
  </div>`;
}

// ---------------- 页头：型号 · 已连 · 急停有效 ----------------

function Summary({ pad }) {
  const s = pad?.status || {};
  const live = pad?.live || {};
  const act = s.active;
  const es = pad?.estop || {};
  const name = act ? act.name || '게임패드' : live.state === 'attached' ? live.device?.name || '게임패드' : null;
  const mark = es.state === 'ok' ? html`<span class="pd-ok">유효 ✓</span>`
    : es.state === 'unknown' ? html`<span class="pd-unk">확인 미완료 ?</span>` : html`<span class="pd-bad">무효 ×</span>`;
  // 写「手柄急停」，跟顶栏的「卸力」分开（审查 O7）；跟仪表带的手柄格、上手清单第 3、4 步用同一份 status / estop
  if (!s.known && live.state !== 'attached') return html`<span class="pd-sum">${s.error ? '게임패드 상태를 읽을 수 없어요' : '게임패드 상태 읽는 중…'}${' · 게임패드 비상 정지 '}${mark}</span>`;
  const tail = name ? ' · 연결됨' : (s.pads || []).length ? ` · 페어링된 ${(s.pads || []).length}개 모두 연결 안 됨` : '';
  return html`<span class="pd-sum"><b>${name || '게임패드 연결 안 됨'}</b>${tail}${' · 게임패드 비상 정지 '}${mark}</span>`;
}

function EStopChecks({ pad }) {
  const checks = pad?.estop?.checks || [];
  return html`<ul class="pd-checks">${checks.map((c) => {
    const s = c.ok === true ? 'ok' : c.ok === false ? 'bad' : 'unk';
    return html`<li class=${'pd-s-' + s}>
      <span class="pd-mark">${STEP_ICON[s]}</span>
      <span>${c.label}${c.why ? html`<small>${c.why}</small>` : null}</span></li>`;
  })}</ul>`;
}

// ---------------- 测急停：按着的时候扭矩是开的 + 松开之后回读扭矩关了，两样都有才算 ✓ ----------------

const TEST_STEPS = [
  ['torque', '덕을 받쳐 들고(또는 거치대에 올려 두고) 게임패드 Start를 눌러 일으켜 세우세요'],
  ['press', 'Select를 짧게 한 번 누르세요(2초 누르고 있으면 앉고 전원이 꺼지니 길게 누르지 마세요)'],
  ['readback', '메인 프로그램이 토크 꺼짐을 다시 읽을 때까지 기다리세요'],
];
const TEST_AT = { need_torque: 0, armed: 1, pressed: 1, released: 2 };              // 现在在哪一步
const FAIL_AT = { torque: 0, press: 1, early_off: 1, long: 1, pressed_off: 1, pressed_unknown: 1, readback: 2, relax: 2, studio: 2 };
function testStepState(t, i) {
  if (t.state === 'passed') return 'ok';
  if (t.state === 'failed') {
    const f = FAIL_AT[t.failed_at] ?? 2;
    return i < f ? 'ok' : i === f ? 'fail' : 'todo';
  }
  const at = TEST_AT[t.state];
  if (at === undefined) return 'todo';
  return i < at ? 'ok' : i === at ? 'doing' : 'todo';            // Select 还按着时第 2 步还在「进行中」（审查 18b）
}

function EStopTest({ pad, op }) {
  const t = pad?.estop_test || { state: 'idle' };
  const ok = pad?.estop?.ok;
  const running = !['idle', 'passed', 'failed'].includes(t.state);
  return html`<section class="board pd-card" id="pd-estop" tabIndex="-1">
    <h3>게임패드 비상 정지가 작동하나요?</h3>
    <${EStopChecks} pad=${pad} />
    <div class="pd-test">
      ${t.state === 'idle' ? html`<p class="pd-small-p">위 항목이 모두 ✓여도 ‘경로가 연결됐다’는 뜻일 뿐이에요. 실제로 Select를 눌러 서보 토크가 정말 해제되는 걸 봐야 테스트 완료예요.</p>` : null}
      ${t.state !== 'idle' ? html`<ol class="pd-steps">${TEST_STEPS.map(([key, text], i) => {
        const s = testStepState(t, i);
        return html`<li class=${'pd-s-' + s}><span class="pd-mark">${STEP_ICON[s] || ''}</span><span>${text}
          ${key === 'press' && t.state === 'pressed' ? html`<small>${t.held_s ?? 0}초째 누르는 중… 떼세요</small>` : null}</span></li>`;
      })}</ol>` : null}
      ${t.why && running ? html`<p class="pd-small-p">${t.why}</p>` : null}
      ${t.held_long && running ? html`<div class="banner warn" role="status"><b>Select를 너무 오래 누르고 있어요. 얼른 떼세요</b><span class="more">2초를 채우면 덕이 앉고 전원이 꺼지며, 이번 테스트도 무효가 돼요.</span></div>` : null}
      ${t.state === 'passed' ? html`<div class="pd-result pd-good">✓ 비상 정지 테스트 완료: Select를 뗀 뒤 토크 해제 확인까지 ${fmtMs(t.ms)}.<br />Start를 다시 눌러 일으켜 세우세요.</div>` : null}
      ${t.state === 'failed' ? html`<div class="pd-result pd-fail"><b>× 통과 못 함: ${t.why || '원인 불명'}</b>${t.fix ? html`<br />${t.fix}` : null}</div>` : null}
      <div class="pd-btns">
        ${running
          ? html`<button class="btn-light" onClick=${() => op({ op: 'estop_test', action: 'cancel' })}>테스트 중단</button>`
          : html`<button class="btn-dark" id="pd-estop-btn" disabled=${!ok} title=${ok ? '' : '위 항목이 모두 ✓여야 테스트할 수 있어요'} onClick=${() => op({ op: 'estop_test', action: 'start' })}>${t.state === 'idle' ? '비상 정지 테스트' : '다시 테스트'}</button>`}
      </div>
    </div>
  </section>`;
}

// ---------------- 配对向导 ----------------

function bars(rssi) {
  if (typeof rssi !== 'number') return html`<span class="pd-bars" title="이번 검색에서 신호가 보이지 않았어요(전에 페어링해서 덕에 기록된 기기)">—</span>`;
  const n = rssi >= -60 ? 3 : rssi >= -75 ? 2 : 1;
  return html`<span class="pd-bars" title=${`신호 ${rssi} dBm`}>${[1, 2, 3].map((i) => html`<i class=${i <= n ? 'pd-on' : ''} style=${{ height: `${4 + i * 3}px` }}></i>`)}</span>`;
}

function DeviceList({ devices, picked, busy, op }) {
  const [showAll, setShowAll] = useState(false);
  const pads = devices.filter((d) => d.pad);
  const others = devices.filter((d) => !d.pad);
  const row = (d) => html`<div class=${cx('pd-dev', picked === d.mac && 'pd-sel')} key=${d.mac}>
    ${bars(d.rssi)}
    <span class="pd-dev-name"><b>${d.name || '(아직 이름 없음)'}</b><small class="num">${d.mac}${d.kind_label ? ` · ${d.kind_label}` : ''}</small></span>
    <span class="pd-tags">
      ${d.pad ? html`<span class="pd-tag">게임패드</span>` : html`<span class="pd-tag pd-gray">${d.why_not || '게임패드 아님'}</span>`}
      ${d.paired ? html`<span class="pd-tag pd-gray">페어링됨</span>` : null}
      ${d.connected ? html`<span class="pd-tag pd-gray">연결됨</span>` : null}
    </span>
    <button class=${d.pad ? 'btn-dark' : 'btn-light'} disabled=${busy} title=${busy ? '검색 중이에요. 끝난 뒤 눌러 주세요' : ''} onClick=${() => op({ op: 'pair', mac: d.mac }, 180000)}>이걸로 페어링</button>
  </div>`;
  return html`<div class="pd-devs">
    ${pads.length ? pads.map(row) : html`<div class="pd-empty">아직 게임패드를 찾지 못했어요. 게임패드 불빛이 빠르게 깜빡이고 있나요?</div>`}
    ${others.length ? html`<button class="pd-link" onClick=${() => setShowAll(!showAll)}>${showAll ? '접기' : `게임패드가 아닌 것 같은 Bluetooth 기기 ${others.length}개 더 보기`}</button>` : null}
    ${showAll ? others.map(row) : null}
  </div>`;
}

function Wizard({ w, op, kind, setKind, onClose }) {
  const st = w?.state || 'idle';
  const busy = st === 'running';
  const k = kindOf(kind);
  const steps = w?.steps || [];
  const err = w?.error;
  const cfgBusy = w?.configd_busy_s;
  return html`<section class="board pd-card pd-wizard" id="pd-wizard" tabIndex="-1">
    <div class="pd-card-h"><h3>새 게임패드 페어링</h3>
      ${!busy ? html`<button class="pd-link" onClick=${onClose}>닫기</button>` : null}</div>
    ${cfgBusy ? html`<div class="banner warn" role="status"><b>configd의 이전 페어링이 아직 끝나지 않았어요</b><span class="more">중단할 수 없어요. 약 ${cfgBusy}초 더 걸리며, 끝나기 전에는 다시 페어링할 수 없어요.</span></div>` : null}
    ${st === 'idle' ? html`
      <div class="pd-kinds" role="radiogroup" aria-label="게임패드 종류">
        ${Object.entries(KINDS).map(([key, x]) => html`<button role="radio" aria-checked=${kind === key} class=${kind === key ? 'pd-on' : ''} onClick=${() => setKind(key)}>${x.label}</button>`)}
      </div>
      <ol class="pd-how">${k.how.map((s) => html`<li>${s}</li>`)}</ol>
      <div class="pd-btns">
        <button class="btn-dark" disabled=${!!cfgBusy} onClick=${() => op({ op: 'scan', seconds: 12 }, 30000)}>불빛이 빠르게 깜빡여요, 검색 시작</button>
        <button class="btn-light" disabled=${!!cfgBusy} title="공식 robotctl pad pair 방식: 목록 없이 페어링 상태인 기기를 자동으로 골라요" onClick=${() => op({ op: 'pair' }, 180000)}>바로 페어링(자동 선택)</button>
      </div>
      <p class="pd-small-p">검색은 약 12초 걸려요. 검색 중에는 덕의 Wi-Fi가 잠시 끊길 수 있어요(Bluetooth와 Wi-Fi가 같은 칩이에요). 덕이 걷는 중에는 검색할 수 없어요.</p>
      ${w.helper_available === false ? html`<p class="pd-small-p"><b>새 버전 헬퍼가 없어요</b>: 이 보드에서 새 게임패드를 페어링하려면 먼저 btd를 멈춰야 하는데 Studio로는 할 수 없어서 페어링이 안 될 수 있어요. 헬퍼를 다시 설치하거나 덕에서 <code>sudo robotctl pad pair</code>를 실행하세요.</p>`
        : w.helper_available === true ? html`<p class="pd-small-p">새 버전 헬퍼로 페어링해요: 공식 <code>robotctl pad pair</code>를 사용하며, 먼저 btd를 멈추고 Bluetooth를 다시 켜요.</p>`
        : html`<p class="pd-small-p">새 버전 헬퍼는 공식 <code>robotctl pad pair</code>를 사용해요(먼저 btd를 멈추고 Bluetooth를 다시 켜요). 이 보드에 헬퍼가 없으면 페어링이 안 될 수 있어요. 헬퍼를 다시 설치하거나 덕에서 <code>sudo robotctl pad pair</code>를 실행하세요.</p>`}
      ` : html`
      <ol class="pd-steps">${steps.map((s) => html`<li class=${'pd-s-' + s.state}>
        <span class="pd-mark">${STEP_ICON[s.state] || ''}</span>
        <span>${s.label}${s.note ? html`<small>${s.note}</small>` : null}</span></li>`)}</ol>
      ${w.phase === 'scan' || w.phase === 'pick' ? html`<${DeviceList} devices=${w.devices || []} picked=${w.picked} busy=${busy} op=${op} />` : null}
      ${err ? html`<div class="pd-err" role="alert">
        <b>${err.msg}</b>
        ${err.fix ? html`<div>해결 방법: ${err.fix}</div>` : null}
        ${err.raw ? html`<details><summary>원문</summary><code>${err.raw}</code></details>` : null}
      </div>` : null}
      ${w.phase === 'keys' && st !== 'done' ? html`<p class="pd-small-p">모든 버튼을 한 번씩 누르고 두 스틱을 한 바퀴씩 돌려 보세요. 위 게임패드 그림에서 누른 버튼은 옅은 테두리로 바뀌어요.</p>` : null}
      ${st === 'done' ? html`<div class="pd-result pd-good">✓ 페어링 완료: ${w.result_name || '게임패드'}. 덕을 재시작해도 자동으로 다시 연결돼요(게임패드만 켜면 돼요).</div>` : null}
      <div class="pd-btns">
        ${busy ? html`<button class="btn-light" onClick=${() => op({ op: 'cancel' })}>멈추기</button>` : null}
        ${w.phase === 'pick' && !busy ? html`<button class="btn-light" disabled=${!!cfgBusy} onClick=${() => op({ op: 'scan', seconds: 12 }, 30000)}>다시 검색</button>` : null}
        ${w.phase === 'keys' && st !== 'done' ? html`<button class="btn-dark" onClick=${() => op({ op: 'keys_done' })}>버튼 모두 정상, 완료</button>` : null}
        ${st === 'failed' ? html`<button class="btn-dark" disabled=${!!cfgBusy} onClick=${() => op(w.retry || { op: 'scan', seconds: 12 }, 180000)}>다시 시도</button>` : null}
        ${!busy ? html`<button class="btn-light" onClick=${() => op({ op: 'wizard_reset' })}>${st === 'done' ? '확인' : '처음부터'}</button>` : null}
      </div>
      ${w.via ? html`<p class="pd-small-p">페어링 방식: ${w.via}${w.elapsed_s != null ? ` · ${w.elapsed_s.toFixed(0)}초 걸림` : ''}</p>` : null}`}
  </section>`;
}

// ---------------- 配过的手柄 ----------------

function KnownPads({ pad, op }) {
  const pads = pad?.status?.pads || [];
  if (!pads.length) return null;
  const forget = (p) => {
    const lines = [`${p.name || p.mac} 기기를 삭제할까요?`, ''];
    if (p.connected) lines.push('지금 연결되어 있어요. 삭제하면 바로 연결이 끊기고 덕이 즉시 멈춰요(수정된 padd는 덕을 앉히기도 해요). 먼저 덕을 잘 붙잡아 주세요.', '');
    lines.push('덕 쪽에서만 삭제돼요. 게임패드는 여전히 덕을 기억하므로, 다시 페어링하려면 먼저 게임패드를 페어링 상태로 만들어야 해요.');
    if (window.confirm(lines.join('\n'))) op({ op: 'forget', mac: p.mac });
  };
  return html`<section class="board pd-card" id="pd-known" tabIndex="-1">
    <h3>덕에 저장된 게임패드</h3>
    ${pads.map((p) => html`<div class="pd-dev" key=${p.mac}>
      <span class=${cx('pd-dot', p.connected && 'pd-on')}></span>
      <span class="pd-dev-name"><b>${p.name || '(이름 없음)'}</b><small class="num">${p.mac}</small></span>
      <span class="pd-tags">
        <span class="pd-tag pd-gray">${p.connected ? '연결됨' : '연결 안 됨'}</span>
        ${p.trusted ? null : html`<span class="pd-tag pd-warn" title="지금은 쓸 수 있지만 덕을 재시작하면 자동으로 다시 연결되지 않아요">신뢰 안 됨</span>`}
      </span>
      ${p.trusted ? null : html`<button class="btn-light" onClick=${() => op({ op: 'pair', mac: p.mac }, 180000)}>복구</button>`}
      <button class="btn-light" onClick=${() => forget(p)}>삭제</button>
    </div>`)}
    <p class="pd-small-p">‘연결 안 됨’인 게임패드는 켜기만 하면 자동으로 연결돼요(다시 페어링할 필요 없음).</p>
  </section>`;
}

// ---------------- 网页手柄：图上的键、两处摇杆、键盘共用的一个控制器 ----------------

const TEXT_TYPES = ['text', 'password', 'search', 'email', 'number', 'tel', 'url'];
const typing = (el) => !!el && (el.isContentEditable || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT'
  || (el.tagName === 'INPUT' && TEXT_TYPES.includes((el.type || 'text').toLowerCase())));
// 键盘只管走路（头 / 身体模式不响应：头满杆默认 2.5 rad，按一下 W 头就打到底，审查三 V2）。方向键不要了：
// 没开关以后，人按方向键想滚页面，鸭子就会走
const KEYMAP = { KeyW: ['ly', -1], KeyS: ['ly', 1], KeyA: ['lx', -1], KeyD: ['lx', 1], KeyQ: ['rx', -1], KeyE: ['rx', 1] };
const ZERO = { lx: 0, ly: 0, rx: 0, ry: 0 };
const dz = (v) => (Math.abs(v) < DZ ? 0 : v);
const MIRROR_WHY = '실제 게임패드가 연결되어 있어요. 그림은 그 입력만 보여 주고 웹에서 누른 건 받지 않아요(Select로 토크 해제는 그대로 돼요)';

// 读数：跟后端 pad_drive.sticks_to_intent 同一套公式（后端为准，这里只是让人看见现在在发什么）
function readout(mode, f, lim, head) {
  const LX = dz(f.lx), LY = -dz(f.ly), RX = dz(f.rx), RY = -dz(f.ry);
  if (mode === 'head') return [['목', RY * head, 'rad'], ['고개 상하', -LY * head, 'rad'], ['머리 회전', -LX * head, 'rad'], ['고개 기울기', RX * head, 'rad']];
  if (mode === 'body') {
    return [['높이', LY * (LY >= 0 ? 1.0 : 2.5), 'cm'], ['앞뒤 기울기', clamp(RY * 0.2618, -0.26, 0.26), 'rad'],
      ['좌우 기울기', clamp(RX * 0.2618, -0.26, 0.26), 'rad']];
  }
  return [['앞뒤', LY * lim.v, 'm/s'], ['옆 이동', -LX * lim.v, 'm/s'], ['회전', -RX * lim.w, 'rad/s']];
}

// 网页手柄的状态都在这里：摇杆（按 pointerId 分开记，两个能同时拖）、键盘、按住的键（LT / RT / X）、模式（走路 / 头 / 身体）。
// 图上的键（GamepadSvg）、图上的两个摇杆、键盘都走它，谁动都一样。规矩（审查三）：
// - 摇杆相对：以按下的那一点为中心（V2），0.1 死区；按住才发（10 Hz），回到中间发一次 stop。
// - 键盘只在遥控区（手柄图）有焦点时管用，失焦松开（V2）。
// - 切页、窗口失焦、页面转后台、滚出手柄这一块、实体手柄连上、别人接管：全部松开（摇杆回 0、键松开、退出头 / 身体模式）。
//   离开手柄区（padActivity.active 由真变假）还发 drive {on:false}，回来发 drive {open}（总览重排审查 O1）。
// - 触屏防误触（审查 O2）：摇杆只认从图上圆帽附近的起手区按下；页面刚滚过 0.5 秒内的按下不认；图上的键按下 0.12 秒没动才算按下。
//   Select 例外：按下就卸力，什么时候都能按（三 V3）。
// - 模式以后端为准（V6）：后端替这个页面退出了模式（卸力、策略停了、超时……），页面跟着回到走路，按着的摇杆要松开重按。
export function useVpad({ pad, st, link }) {
  const v = pad?.virtual || {};
  const m = pad?.motion || {};
  const mirror = !!v.mirror;
  const d = v.driver;
  const locked = !!(d && !d.mine);
  const usable = !!pad?.motion && !mirror && !locked;
  const [axes, setAxes] = useState(ZERO);
  const [pressedView, setPressedView] = useState(() => new Set());
  const [heldView, setHeldView] = useState(() => new Set());
  const [mode, setModeView] = useState('drive');
  const [msg, setMsg] = useState(null);
  const [kbOn, setKbOn] = useState(false);
  const R = useRef(null);
  if (!R.current) {
    R.current = { sticks: { l: { pid: null, x: 0, y: 0 }, r: { pid: null, x: 0, y: 0 } }, kb: new Map(), held: new Set(),
      pressed: new Set(), mode: 'drive', modeAt: 0, lastNonZero: false, timer: null, keysTimer: null, alive: true };
  }
  const S = R.current;
  Object.assign(S, { usable, pad, st, mirror, locked, d });

  const say = (text, bad = true) => setMsg(text ? { text, bad, at: performance.now() } : null);
  const cmd = (args, t = 2000) => link.cmd('pad.op', args, t);
  const whyNot = () => (S.mirror ? MIRROR_WHY : S.locked ? `${S.d?.by || '다른 페이지'}에서 원격 조종 중이에요. 손을 뗄 때까지 기다리거나 아래 ‘제어 가져오기’를 누르세요`
    : '아직 덕 상태를 받지 못했어요');
  const press = (role) => { S.pressed.add(role); setPressedView(new Set(S.pressed)); };
  const unpress = (role) => { if (S.pressed.delete(role)) setPressedView(new Set(S.pressed)); };

  // ---- 摇杆 ----
  const frame = () => {
    const f = { lx: S.sticks.l.x, ly: S.sticks.l.y, rx: S.sticks.r.x, ry: S.sticks.r.y };
    if (S.mode === 'drive') for (const code of S.kb.keys()) { const [axis, val] = KEYMAP[code]; f[axis] = val; }
    // [duck-patch] autopilot (#/auto) feeds the same stick channel; only in walk mode and only while no hand is on the sticks
    if (S.auto && S.mode === 'drive' && isZero(f)) return { ...S.auto };
    return f;
  };
  const isZero = (f) => Math.max(Math.abs(f.lx), Math.abs(f.ly), Math.abs(f.rx), Math.abs(f.ry)) < DZ;
  const r3 = (x) => Math.round(x * 1000) / 1000 || 0;
  const send = async () => {
    const f = frame();
    if (isZero(f) || !S.usable) { kick(); return; }
    S.lastNonZero = true;
    const sentMode = S.mode;
    const r = await cmd({ op: 'sticks', mode: sentMode, lx: r3(f.lx), ly: r3(f.ly), rx: r3(f.rx), ry: r3(f.ry), seq: nextSeq() });
    if (!S.alive) return;
    if (!r.ok) { say(r.reason || r.error || '보내지 못했어요'); return; }
    const dd = r.data || {};
    if (dd.dropped && dd.mode && dd.mode !== S.mode && sentMode === S.mode && performance.now() - S.modeAt > MODE_GRACE_MS) adopt(dd.mode, dd.dropped);
    else if (dd.dropped && S.mode !== 'drive') say(dd.dropped, false);
  };
  // 有输入：马上发一帧，之后每 100 ms 一帧（拖动时不按 pointermove 的频率发）；回到中间那一下发一次 stop
  function kick() {
    const f = frame();
    setAxes(f);
    if (isZero(f) || !S.usable) {
      if (S.timer) { clearInterval(S.timer); S.timer = null; }
      if (S.lastNonZero) { S.lastNonZero = false; cmd({ op: 'stop', seq: nextSeq() }); }
      return;
    }
    if (!S.timer) { S.timer = setInterval(send, SEND_MS); send(); }
  }
  const voidSticks = () => {
    autoOff('모드가 바뀜');
    for (const side of ['l', 'r']) { const s = S.sticks[side]; if (s.pid != null) s.void = true; s.x = 0; s.y = 0; }
    S.kb.clear();
    kick();
  };
  const focusZone = (e) => {
    const z = e.currentTarget?.closest && e.currentTarget.closest('.pd-zone');
    if (z && document.activeElement !== z) z.focus({ preventScroll: true });
  };
  // [duck-patch] autopilot input. f = {lx, ly, rx, ry} (page stick units) or null. Returns false when it cannot drive.
  // Any "release all" (leave page, blur, hidden, Esc/Space, torque off, someone else takes over) clears it and calls onOff(why).
  const autoOff = (why) => { if (!S.auto) return; S.auto = null; const fn = S.onAutoOff; if (fn) fn(why); };
  const setAuto = (f, onOff) => {
    if (onOff !== undefined) S.onAutoOff = onOff;
    if (f && (!ACT.active || !S.usable || S.mode !== 'drive')) return false;
    S.auto = f ? { lx: +f.lx || 0, ly: +f.ly || 0, rx: +f.rx || 0, ry: +f.ry || 0 } : null;
    kick();
    return true;
  };
  const stickDown = (side, e, k, center = true) => {
    if (e.button > 0) return;
    autoOff('스틱을 직접 잡음');
    // 触屏：只认从中间圆帽起手的（底座上起手的多半是在滚页面），页面刚滚过的不认（审查 O2）。不 preventDefault：让它滚
    if (isTouch(e) && (!center || scrolledRecently())) return;
    if (!ACT.active) return;                      // 手柄这一块不在屏幕上（切走了、滚走了）：不收
    e.preventDefault(); focusZone(e);
    if (!S.usable) { say(whyNot(), false); return; }
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 有的浏览器没有 */ }
    S.sticks[side] = { pid: e.pointerId, ox: e.clientX, oy: e.clientY, k: Math.max(8, k), x: 0, y: 0, void: false };
  };
  const stickMove = (side, e) => {
    const s = S.sticks[side];
    if (s.pid !== e.pointerId || s.void) return;
    let x = (e.clientX - s.ox) / s.k, y = (e.clientY - s.oy) / s.k;
    const n = Math.hypot(x, y);
    if (n > 1) { x /= n; y /= n; }
    s.x = x; s.y = y;
    kick();
  };
  const stickUp = (side, e) => {
    if (S.sticks[side].pid !== e.pointerId) return;
    S.sticks[side] = { pid: null, x: 0, y: 0 };
    kick();
  };

  // ---- 按住的键：LT / RT / X（keys 通道，审查三 V4） ----
  const sendKeys = async (down = []) => {
    const r = await cmd({ op: 'keys', held: [...S.held], down, seq: nextSeq() });
    if (!S.alive) return;
    const drop = (k) => { S.held.delete(k); unpress(k === 'x' ? 'west' : k); };
    if (!r.ok) { down.forEach(drop); say(r.reason || r.error || '버튼 입력 실패'); }
    else if (r.data?.ended?.length) { r.data.ended.forEach(drop); say('백엔드가 누르던 버튼을 멈췄어요(토크 해제, 제어 넘어감 또는 일시 연결 끊김). 떼고 다시 누르세요', false); }
    setHeldView(new Set(S.held));
    if (!S.held.size && S.keysTimer) { clearInterval(S.keysTimer); S.keysTimer = null; }
  };
  const holdKey = (k) => {
    if (!ACT.active) return;
    S.held.add(k); setHeldView(new Set(S.held));
    sendKeys([k]);
    if (!S.keysTimer) S.keysTimer = setInterval(() => { if (S.held.size) sendKeys(); }, HOLD_MS);
  };
  const releaseKey = (k) => { if (!S.held.delete(k)) return; setHeldView(new Set(S.held)); sendKeys(); };

  // ---- 模式：Y / B ----
  function adopt(serverMode, why) {
    S.mode = serverMode; S.modeAt = performance.now(); setModeView(serverMode);
    voidSticks();
    if (why) say(why, false);
    // 跟着后端回到走路：回一句「走路」，后端就知道页面看到了，之后再按 Y / B 才进得去（审查 R3：没回之前来的「进模式」
    // 后端当成没看到退出的心跳，不收）
    if (serverMode === 'drive') cmd({ op: 'mode', mode: 'drive', seq: nextSeq() });
  }
  const setMode = async (next, why) => {
    if (next === S.mode) return;
    S.mode = next; S.modeAt = performance.now(); setModeView(next);
    voidSticks();                                   // 换模式：按着的摇杆作废，要松开重按（不然推着头的手一换模式就变成走路）
    const r = await cmd({ op: 'mode', mode: next, seq: nextSeq() });
    if (!S.alive) return;
    if (!r.ok) { say(r.reason || r.error || '전환하지 못했어요'); if (S.mode === next && next !== 'drive') adopt('drive'); return; }
    if (r.data?.dropped && r.data.mode && r.data.mode !== S.mode) { adopt(r.data.mode, r.data.dropped); return; }
    if (r.data?.note) say(r.data.note, false);
    else if (why) say(`걷기로 돌아감(${why})`, false);
  };
  // 心跳带 hb:true：后端只续「还在」，不会把它已经替页面退出的模式（卸力、策略停了、超时……）再打开；不一样就跟着后端回到走路（审查 R3）
  const beatMode = async () => {
    const r = await cmd({ op: 'mode', mode: S.mode, hb: true });
    if (S.alive && r.ok && r.data?.mode && r.data.mode !== S.mode && performance.now() - S.modeAt > MODE_GRACE_MS) adopt(r.data.mode, r.data.dropped);
  };

  // ---- 全部松开 ----
  function releaseAll(why, keep) {
    if (S.touchOff) { const f = S.touchOff; S.touchOff = null; f(); }     // 触屏上还没算按下的那一下：作废
    if (S.driveTimer) { clearTimeout(S.driveTimer); S.driveTimer = null; }  // 十字上还没按够 3 秒：不切
    S.kb.clear();
    autoOff(why || '모두 놓음');
    for (const side of ['l', 'r']) { const s = S.sticks[side]; if (s.pid != null) s.void = true; s.x = 0; s.y = 0; }
    if (S.held.size) { S.held.clear(); setHeldView(new Set()); sendKeys(); }
    S.pressed.clear(); if (keep) S.pressed.add(keep); setPressedView(new Set(S.pressed));
    if (S.mode !== 'drive') setMode('drive', why);   // 后端清掉头 / 身体（三 V1 第 2 条）
    kick();
  }

  // ---- 图上的键按下 / 松开 ----
  const estop = (fromCard) => {
    // 图上的 Select = 急停：按下就发（不等松手：触屏上手指一动浏览器发的是 pointercancel），跟顶上「卸力」同一条路（审查三 V3）。
    // 遥控卡顶上的「卸力」按钮（审查 O3）也走这里
    const p = link.cmd('relax', {}, 7000);
    if (fromCard === true) releaseAll('원격 조종 카드의 ‘토크 해제’를 누름');
    else releaseAll('그림의 Select(토크 해제)를 누름', 'select');
    p.then((r) => { if (S.alive) say(r.ok ? '✓ 토크 해제를 보냈어요. 덕이 축 늘어지니 붙잡아 주세요' : (r.reason || r.error || '토크 해제를 보내지 못했어요. 게임패드 −를 누르거나 전원을 끄세요'), !r.ok); });
  };
  const startKey = async () => {
    const s = S.pad?.motion?.start;
    if (!s) return;
    const tilt = S.st?.tilt_deg;
    if (s.op === 'stand' && typeof tilt === 'number' && tilt > 30
      && !window.confirm(`지금 누워 있어요(기울기 ${Math.round(tilt)}°). 일어설 때 다리에 갑자기 힘이 들어가요. 잘 받쳐 들었나요?`)) { unpress('start'); return; }
    const r = await cmd({ op: 'start', expect: s.op, src: 'svg' }, 10000);
    if (S.alive) say(r.ok ? `✓ Start → ${s.label}${r.data?.reason ? `: ${r.data.reason}` : ''}` : (r.reason || r.error || '실패했어요'), !r.ok);
  };
  // 十字右：照官方按一下就发（主程序先全身卸力），这边跟 Select 一样先全部松开
  const rebootKey = async () => {
    releaseAll('십자 오른쪽을 누름(서보 재시작: 메인 프로그램이 먼저 토크 해제)', 'dr');
    const r = await cmd({ op: 'reboot', src: 'svg' }, 7000);
    if (S.alive) say(r.ok ? '✓ 서보 재시작을 보냈어요. 덕이 먼저 축 늘어지니 붙잡아 주세요. 끝나면 Start를 눌러 일어서요' : (r.reason || r.error || '실패했어요'), !r.ok);
  };
  // 十字上：按住 3 秒才发；没到 3 秒松手（up）、或者全部松开（releaseAll）就不切
  const driveHold = () => {
    const target = S.pad?.motion?.drive_mode?.target;
    clearTimeout(S.driveTimer);
    say(`3초 누르고 있으면 ${DRIVE_CN[target] || '다른 모드'}로 전환…`, false);
    S.driveTimer = setTimeout(async () => {
      S.driveTimer = null;
      if (!S.pressed.has('du')) return;
      const r = await cmd({ op: 'drive_mode', expect: target, src: 'svg' }, 10000);
      if (!S.alive) return;
      if (!r.ok) { say(r.reason || r.error || '실패했어요'); return; }
      say(r.data?.reason ? `✓ ${r.data.reason}` : `✓ ${DRIVE_CN[target]}로 전환: ${target === 'roller' ? '두' : '한'} 번 소리를 내고 서기 자세로 돌아간 뒤 바뀌어요`, false);
    }, DRIVE_HOLD_MS);
  };
  const oneShot = async (role) => {
    const key = ROLE_BIND[role];
    const row = S.pad?.motion?.keys?.[key];
    const r = await cmd({ op: 'key', key, src: 'svg' }, 10000);
    if (!S.alive) return;
    if (!r.ok) { say(r.reason || r.error || '실패했어요'); if (key === 'x') { releaseKey('x'); unpress('west'); } } else say(`✓ ${row ? row.does : key}`, false);
  };
  const info = (role) => {
    if (role === 'select') return { ok: true, does: '토크 해제(비상 정지): 누르면 바로 해제돼요. 덕이 축 늘어지니 붙잡아 주세요' };
    const f = FUNC[role];
    if (f?.off) return { ok: false, why: f.off };
    const mm = S.pad?.motion || {};
    if (role === 'dr') {                          // 跟 Select 一样别人在遥控时也能按（救急：后端不看方向盘）
      const x = mm.reboot;
      if (!x || S.mirror) return { ok: false, why: whyNot() };
      return x.ok ? { ok: true, does: x.does } : { ok: false, why: x.why };
    }
    if (role === 'start') {
      const s = mm.start;
      if (!s || S.mirror) return { ok: false, why: whyNot() };
      if (S.locked && s.op !== 'walk_stop') return { ok: false, why: whyNot() };   // 「停下（站好）」谁都能按
      return s.ok ? { ok: true, does: `지금 누르면: ${s.label}` } : { ok: false, why: s.why };
    }
    if (!S.usable) return { ok: false, why: whyNot() };
    if (role === 'du') {
      const x = mm.drive_mode;
      if (!x) return { ok: false, why: '걷기인지 롤러인지 아직 받지 못했어요' };
      return x.ok ? { ok: true, does: x.does } : { ok: false, why: x.why };
    }
    if (role === 'north') return { ok: true, does: S.mode === 'head' ? '걷기로 돌아가기' : '머리 모드: 스틱이 머리를 조종(웹에는 게임패드 자세가 없어요)' };
    if (role === 'east') return { ok: true, does: S.mode === 'body' ? '걷기로 돌아가기' : '몸 모드: 스틱으로 몸 기울이기, 쪼그리기' };
    if (role === 'ls' || role === 'rs') {
      const t = { drive: ['걷기: 앞뒤, 옆 이동', '회전'], head: ['머리 회전, 고개 상하', '목 숙이기/젖히기, 고개 기울이기'], body: ['높낮이, 쪼그리기', '앞뒤좌우 기울이기'] }[S.mode];
      return { ok: true, does: `드래그: ${t[role === 'ls' ? 0 : 1]}` };
    }
    if (role === 'lt' || role === 'rt') {
      const t = mm.triggers || {};
      if (!t.ok) return { ok: false, why: t.why || '지금은 누를 수 없어요' };
      return { ok: true, does: (role === 'lt' ? '누르고 있기: 부리 벌리기, 계속 wheee' : '누르고 있기: 부리 벌리기. 누를 때 꽥 소리') + (t.note ? ` (${t.note})` : '') };
    }
    const bk = ROLE_BIND[role];
    if (bk) {
      const row = mm.keys?.[bk];
      if (!row) return { ok: false, why: '이 버튼에 무엇이 할당됐는지 아직 받지 못했어요' };
      return row.ok ? { ok: true, does: row.does + (role === 'west' ? ' (누르고 있으면 계속 굴러요)' : '') } : { ok: false, why: row.why };
    }
    return { ok: false, why: '기능 없음' };
  };
  const fire = (role) => {
    if (!ACT.active) return;                      // 手柄这一块不在屏幕上：不收（Select 不走这里）
    const x = info(role);
    if (!x.ok) { say(x.why, false); return; }
    press(role);
    if (role === 'start') { startKey(); return; }
    if (role === 'dr') { rebootKey(); return; }
    if (role === 'du') { driveHold(); return; }
    if (role === 'north' || role === 'east') { const want = role === 'north' ? 'head' : 'body'; setMode(S.mode === want ? 'drive' : want); return; }
    if (ROLE_HELD[role]) holdKey(ROLE_HELD[role]);
    if (ROLE_BIND[role]) oneShot(role);
  };
  const down = (role, e) => {
    if (e.button > 0) return;
    if (role === 'select') {
      // 图上的 Select = 急停：按下就卸力，什么时候都能按（三 V3）；它的点击区单独 touch-action:none（审查 O2）
      e.preventDefault();
      try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 有的浏览器没有 */ }
      estop(); return;
    }
    if (isTouch(e)) {
      // 触屏：按下 0.12 秒没动、没被浏览器取消才算按下；0.12 秒内松手 = 点一下（按下再松开）。页面刚滚过不认（审查 O2）
      if (scrolledRecently() || !ACT.active) return;
      if (S.touchOff) S.touchOff();
      S.touchOff = touchHold(e, { press: () => fire(role), release: () => up(role), tap: () => { fire(role); up(role); } });
      return;
    }
    e.preventDefault(); focusZone(e);
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 有的浏览器没有 */ }
    fire(role);
  };
  const up = (role) => {
    if (!S.pressed.has(role)) return;
    unpress(role);
    if (ROLE_HELD[role]) releaseKey(ROLE_HELD[role]);
    if (role === 'du' && S.driveTimer) { clearTimeout(S.driveTimer); S.driveTimer = null; say('3초를 채우지 않아 전환하지 않았어요(오작동 방지를 위해 공식적으로 3초 눌러야 해요)', false); }
  };

  // ---- 键盘：只在遥控区有焦点时（审查三 V2） ----
  const zoneProps = {
    tabIndex: 0,
    onKeyDown: (e) => {
      const km = KEYMAP[e.code];
      if (!km || typing(e.target) || e.ctrlKey || e.altKey || e.metaKey) return;
      // 用滚轮把遥控区滚出去以后焦点还留在里面：那时按着的键早就松开了（离开手柄区），按住重复来的按下也不收（审查 O1）
      if (!ACT.active) return;
      e.preventDefault();
      // 浏览器的自动重复只续「已经按着的」：任何「全部松开」（滚出手柄区、失焦、卸力……）之后都要真按一次，
      // 滚回来、切回窗口时手还按着 W，重复来的按下不能让鸭子接着走（代码审查 C3；摇杆也是松开重按）
      if (e.repeat && !S.kb.has(e.code)) return;
      autoOff('키보드로 직접 조종함');
      if (S.mode !== 'drive') { say('머리 / 몸 모드에서는 키보드가 작동하지 않아요. 스틱을 쓰세요(W를 한 번만 눌러도 머리가 끝까지 돌아가요)', false); return; }
      if (!S.usable) { say(whyNot(), false); return; }
      const had = S.kb.has(e.code);
      S.kb.set(e.code, performance.now());
      if (!had) kick();
    },
    onKeyUp: (e) => { if (S.kb.delete(e.code)) kick(); },
    onFocus: () => setKbOn(true),
    onBlur: (e) => {
      const to = e.relatedTarget;
      if (to && to.closest && to.closest('.pd-zone')) return;        // 在两个遥控区之间换：不算失焦
      setKbOn(false);
      if (S.kb.size) { S.kb.clear(); kick(); }
    },
  };

  useEffect(() => {
    S.alive = true;
    // 进手柄区（这一块到了屏幕上）：只解开「离开了」，不拿方向盘（审查三 V5）。等连接建好再发；发之前再看一眼还在不在
    const open = () => link.whenOpen().then(() => { if (S.alive && ACT.active) cmd({ op: 'drive', open: true, seq: nextSeq() }, 3000); });
    // 离开手柄区（切页、滚走、转后台）：全部松开，后端记「离开了」，晚到的帧都丢（审查 O1）
    const leave = (why) => {
      releaseAll(why);
      link.cmd('pad.op', { op: 'drive', on: false, seq: nextSeq(), why }, 3000);
    };
    const offAct = padActivity.subscribe(({ active, changed }, why) => {
      if (!changed) return;
      if (active) open(); else leave(why);
    });
    if (ACT.active) open();
    // 断线重连以后是新的连接，后端默认它「不在手柄区」（审查 O1）：还在就再 open 一次
    const offLink = link.on((m) => { if (m.t === '_status' && m.status === 'open' && ACT.active) open(); });
    const blur = () => releaseAll('창 포커스를 잃음');
    const vis = () => { if (document.visibilityState !== 'visible') releaseAll('페이지가 백그라운드로 전환됨'); };
    // 空格是顶上的卸力（app.js 在捕获阶段截住）、Esc：顺手全部松开
    const keyCap = (e) => { if (e.code === 'Space' || e.code === 'Escape') releaseAll(e.code === 'Space' ? '스페이스 누름(토크 해제)' : 'Esc 누름'); };
    // 卡键：Mac 上按住 Cmd 时先松开的 W 收不到松开；弹框期间也可能丢。按住时浏览器会一直重复发按下，1 秒没收到就当松开
    const stale = setInterval(() => {
      const now = performance.now();
      let changed = false;
      for (const [c, at] of S.kb) if (now - at > KEY_STALE_MS) { S.kb.delete(c); changed = true; }
      if (changed) kick();
    }, 200);
    const beat = setInterval(() => { if (S.mode !== 'drive' && document.visibilityState === 'visible') beatMode(); }, MODE_HB_MS);
    window.addEventListener('blur', blur);
    document.addEventListener('visibilitychange', vis);
    window.addEventListener('keydown', keyCap, true);
    return () => {
      releaseAll('게임패드 영역이 언마운트됨');
      S.alive = false;
      offAct(); offLink();
      clearInterval(stale); clearInterval(beat); clearInterval(S.timer); clearInterval(S.keysTimer);
      S.timer = S.keysTimer = null;
      window.removeEventListener('blur', blur);
      document.removeEventListener('visibilitychange', vis);
      window.removeEventListener('keydown', keyCap, true);
      link.cmd('pad.op', { op: 'drive', on: false, seq: nextSeq() }, 3000);   // 离开：后端记「离开了」，晚到的帧都丢
    };
  }, []);
  // 实体手柄连上、别人拿走了方向盘、读不到状态：全部松开
  useEffect(() => { if (!usable) releaseAll(mirror ? '실제 게임패드가 연결됨' : locked ? '다른 페이지에서 원격 조종 중' : '상태를 읽을 수 없음'); }, [usable]);
  // 模式以后端为准：后端替这个页面退出了（卸力、策略停了、心跳超时……），页面跟着回到走路
  useEffect(() => {
    const sm = v.mode;
    if (!sm || sm === S.mode || performance.now() - S.modeAt < MODE_GRACE_MS) return;
    adopt(sm, v.mode_exit ? `${MODE_CN[S.mode]} 종료: ${v.mode_exit.why}` : null);
  });
  useEffect(() => {
    if (!msg) return undefined;
    const t = setTimeout(() => setMsg(null), msg.bad ? 8000 : 4000);
    return () => clearTimeout(t);
  }, [msg]);

  const liveWeb = { buttons: Object.fromEntries([...pressedView].map((r) => [r, true])),
    axes: { ...axes, lt: heldView.has('lt') ? 1 : 0, rt: heldView.has('rt') ? 1 : 0 } };
  return { mode, axes, msg, kbOn, mirror, locked, usable, liveWeb, zoneProps, info, down, up, stickDown, stickMove, stickUp, say, setAuto,
    estop: () => estop(true) };
}

// 按住才做的按钮：按下发 action_start，按着每 0.15 秒 action_hold，松手 / 移开 / 失焦 / 页面转后台 / 滚出手柄这一块
// 都发 action_stop。触屏上按下 0.12 秒没动、没被浏览器取消（开始滚页面）才算按下，页面刚滚过不认（审查 O2：
// 「左右各踢一脚」第一步就是 robot.do，手指从这里起手往下刷页面，以前一碰就踢）；0.12 秒内就松手什么都不做（按住才做）
function HoldButton({ item, link, onErr, lit, locked, quiet }) {
  const [held, setHeld] = useState(false);
  const timer = useRef(null);
  const alive = useRef(false);
  const pend = useRef(null);
  const seq = useRef(0);
  const stop = useCallback(() => {
    if (pend.current) { const f = pend.current; pend.current = null; f(); }
    if (!alive.current) return;
    alive.current = false; setHeld(false);
    clearInterval(timer.current); timer.current = null;
    link.cmd('pad.op', { op: 'action_stop' }, 3000);
  }, []);
  const down = (e) => {
    if (e.button > 0) return;
    if (isTouch(e)) {
      if (scrolledRecently() || !ACT.active || !item.ok || locked) return;
      if (pend.current) pend.current();
      pend.current = touchHold(e, { press: () => { pend.current = null; start(); }, release: stop });
      return;
    }
    start(e);
  };
  // 每次按下一个序号（press）：回执回来之前又松开、又按下了，第一次的回执就作废——不然会多设一个定时器、一直发
  // action_hold 到页面关掉，后端「0.45 秒没续就停」的保险对这个页面就失效了（代码审查 C7）。后端也按这个序号认续命
  const start = async (e) => {
    if (e) { e.preventDefault(); try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 有的浏览器没有 */ } }
    if (alive.current || !item.ok || locked || !ACT.active) return;
    const my = ++seq.current;
    alive.current = true; setHeld(true);
    const r = await link.cmd('pad.op', { op: 'action_start', id: item.id, press: my }, 4000);
    if (my !== seq.current) return;                       // 等回执的时候又按了一次：交给新的那次，这里什么都不做
    if (!r.ok) { onErr(r.reason || r.error || '실패했어요'); alive.current = false; setHeld(false); return; }
    if (!alive.current) { link.cmd('pad.op', { op: 'action_stop' }, 3000); return; }      // 回执到之前就松手了
    clearInterval(timer.current);
    const iv = setInterval(async () => {
      if (my !== seq.current || !alive.current) { clearInterval(iv); return; }
      const h = await link.cmd('pad.op', { op: 'action_hold', press: my }, 2000);
      if (my === seq.current && alive.current && h.ok && h.data && h.data.running === null) {
        alive.current = false; setHeld(false); clearInterval(iv);
      }
    }, HOLD_MS);
    timer.current = iv;
  };
  useEffect(() => {
    const vis = () => { if (document.visibilityState !== 'visible') stop(); };
    // 滚出手柄这一块、切到别的页：马上停（总览一直挂着，不会卸载；藏起来也不会释放指针捕获：审查 O1）
    const offAct = padActivity.subscribe(({ active, changed }) => { if (changed && !active) stop(); });
    window.addEventListener('blur', stop);
    document.addEventListener('visibilitychange', vis);
    return () => { offAct(); window.removeEventListener('blur', stop); document.removeEventListener('visibilitychange', vis); stop(); };
  }, []);
  return html`<button class=${cx('pd-act', 'pd-hold', held && 'pd-held', lit && 'pd-lit')} disabled=${!item.ok || locked}
    title=${item.ok ? `누르고 있는 동안만 동작, 떼면 멈춰요: ${item.text}` : item.why}
    onPointerDown=${down} onPointerUp=${stop} onPointerCancel=${stop} onLostPointerCapture=${stop}
    onKeyDown=${(e) => { if (e.key === 'Enter' && !e.repeat) start(); }} onKeyUp=${(e) => { if (e.key === 'Enter') stop(); }}
    onContextMenu=${(e) => e.preventDefault()}>
    <b>${item.name}</b><small>${item.ok || quiet ? item.text : item.why}</small></button>`;
}

// 图下面一行：Start 现在会做什么、摇杆管什么、刚按的结果；再加一行完整说明
function VpadBar({ vp, pad }) {
  const m = pad?.motion || {};
  const v = pad?.virtual || {};
  const lim = v.limits || {};
  const s = m.start;
  if (vp.mirror) return html`<p class="pd-small-p pd-vbar">${MIRROR_WHY}.</p>`;
  return html`<div class="pd-vbar">
    <span>Start 지금 동작: <b>${s ? (s.ok ? s.label : '누를 수 없음') : '—'}</b>${s && !s.ok ? html`<small> (${s.why})</small>` : null}</span>
    <span>스틱 조종: <b>${MODE_CN[vp.mode]}</b>${vp.mode !== 'drive' && pad?.motion && !m.driving ? html`<small> (정책이 실행 중이 아니라 스틱으로 움직이지 않아요)</small>` : null}</span>
    <span class="pd-kbhint">${vp.kbOn ? '키보드 연결됨' : '그림을 클릭하면 키보드 연결'}</span>
    ${vp.msg ? html`<span class=${cx('pd-vmsg', vp.msg.bad && 'pd-bad-t')} role=${vp.msg.bad ? 'alert' : 'status'}>${vp.msg.text}</span>` : null}
  </div>
  <p class="pd-small-p pd-vbar-hint">키보드: 게임패드 그림을 클릭한 뒤 W / S 앞뒤, A / D 옆 이동, Q / E 회전(머리 / 몸 모드에서는 키보드 작동 안 함). 스페이스 = 토크 해제(비상 정지, 페이지 전체에서 작동) · Esc = 모두 놓기(멈추지만 토크 해제는 안 함). 스틱 최대 ${(lim.v ?? 0.3).toFixed(2)} m/s, ${(lim.w ?? 1.5).toFixed(1)} rad/s(${lim.src || '공식 기본값'}), 머리 최대 ${(v.inputs?.head ?? 2.5).toFixed(1)} rad(${v.inputs?.src || '공식 기본값'}). 덕이 아직 ‘걸을 준비’가 안 됐으면 스틱이 작동하지 않아요. 먼저 ‘일어서기’, 그다음 ‘걷기 시작’을 누르세요(또는 그림의 Start).</p>`;
}

function Remote({ st, pad, link, vp }) {
  const [err, setErr] = useState(null);
  const gu = useGetup({ st, pad, link });   // [duck-patch] 넘어졌을 때 일어나기
  const [busyUntil, setBusyUntil] = useState(0);
  const [busyPose, setBusyPose] = useState(null);
  const v = pad?.virtual || {};
  const m = pad?.motion || {};
  const live = pad?.live || {};
  const d = v.driver;
  const locked = !!(d && !d.mine);
  const mirror = !!v.mirror;
  const lb = live.buttons || {};
  const lax = live.axes || {};
  const binds = Object.fromEntries((pad?.bindings || []).map((b) => [b.button, b.skill]));
  const bindOf = (btn) => (btn in binds ? binds[btn] : DEFAULT_BIND[btn]);
  const physSkill = (name) => mirror && Object.entries(BIND_ROLE).some(([btn, role]) => bindOf(btn) === name && lb[role]);
  const now = performance.now();
  const busy = now < busyUntil && m.posture === busyPose;
  useEffect(() => { if (busyUntil) { const t = setTimeout(() => setBusyUntil(0), Math.max(0, busyUntil - performance.now())); return () => clearTimeout(t); } return undefined; }, [busyUntil]);

  const op = async (args, timeout = 8000) => {
    setErr(null);
    const r = await link.cmd('pad.op', args, timeout);
    if (!r.ok) setErr(r.reason || r.error || '실패했어요');
    return r;
  };
  const takeOver = async () => {
    if (!window.confirm(`지금 ${d?.by || '다른 페이지'}에서 원격 조종 중이에요. 제어를 가져오면 그쪽의 스틱과 동작은 바로 작동하지 않아요. 제어를 가져올까요?`)) return;
    await op({ op: 'drive', on: true, force: true, seq: nextSeq() });
  };

  const press = async (b) => {
    if (b.op === 'stand' && typeof st?.tilt_deg === 'number' && st.tilt_deg > 30
      && !window.confirm(`지금 누워 있어요(기울기 ${Math.round(st.tilt_deg)}°). 일어설 때 다리에 갑자기 힘이 들어가요. 잘 받쳐 들었나요?`)) return;
    setBusyUntil(performance.now() + BUSY_MS); setBusyPose(m.posture);
    const r = await op({ op: b.op }, 10000);
    if (!r.ok) setBusyUntil(0);
  };
  const B = m.buttons || {};
  const mainBtn = (b, extra) => {
    if (!b) return null;
    const lit = mirror && ((b.op === 'stand' || b.op === 'walk' || b.op === 'walk_stop') ? lb.start : b.op === 'sit' ? (bindOf('dpad_down') === 'sit_toggle' && lb.dd) : false);
    // 「停下（站好）」谁都能点、不排队（审查二 I1）；别的按钮在别人推摇杆时、上一个还没回话时先灰
    const off = !b.ok || (b.op !== 'walk_stop' && (locked || busy));
    return html`<button class=${cx('pd-big', extra, lit && 'pd-lit')} disabled=${off} onClick=${() => press(b)}
      title=${b.ok ? (b.call ? `메인 프로그램에 전송: ${b.call}` : '') : b.why}>
      <b>${b.label}</b><small>${busy ? '응답 기다리는 중…' : b.ok ? (b.note || (b.op === 'walk_stop' ? '멈추고 서 있기(앉지 않음)' : '')) : b.why}</small></button>`;
  };
  const last = m.last;
  const la = m.last_action;
  // 一组按钮都因为同一个原因不能按：原因只写一次，不在每个按钮上重复
  const common = (items) => {
    const xs = items || [];
    return xs.length && xs.every((x) => !x.ok && x.why === xs[0].why) ? xs[0].why : null;
  };
  const skWhy = common(m.skills), actWhy = common(m.actions), comboWhy = common(m.combos);
  const why = (text) => (text ? html`<p class="pd-small-p pd-why">${text}</p>` : null);
  return html`<section class="board pd-card pd-remote" id="pd-remote" tabIndex="-1">
    <div class="pd-card-h">
      <h3>원격 조종</h3>
      <span class="pd-pose">현재: <b>${m.posture_cn || '—'}</b></span>
      <span class="sv-spacer"></span>
      ${d ? html`<span class=${cx('pd-tag', !d.mine && 'pd-warn')}>${d.mine ? '이 페이지에서 원격 조종 중' : `${d.by || '다른 페이지'}에서 원격 조종 중`}</span>` : null}
      ${locked ? html`<button class="btn-light" onClick=${takeOver}>제어 가져오기</button>` : null}
      ${/* 顶栏的卸力吸顶了，这里再放一个同一条路的（审查 O3：手机上推着图上的摇杆时手边就有）；永远能按 */ ''}
      <button class="estop pd-relax" title="서보 15개의 토크를 모두 해제해요(위쪽 ‘토크 해제’와 같은 경로). 덕이 축 늘어지니 붙잡아 주세요."
        onClick=${(e) => { e.currentTarget.blur(); vp.estop(); }}>토크 해제</button>
    </div>
    <p class="pd-small-p pd-leave-note">이 영역 밖으로 스크롤하거나 다른 페이지로 가면 누르던 스틱과 동작이 바로 해제돼요.</p>
    ${err ? html`<div class="banner bad" role="alert"><b>${err}</b><a href="#" onClick=${(e) => { e.preventDefault(); setErr(null); }}>확인</a></div>` : null}
    ${locked ? html`<div class="banner warn" role="status"><b>${d.by || '다른 페이지'}에서 스틱 / 동작 사용 중</b><span class="more">충돌을 막기 위해 한 번에 한 페이지만 조종할 수 있어요. 그쪽이 손을 떼고 6초가 지나면 여기서 쓸 수 있어요. 급하면 ‘제어 가져오기’를 누르세요. ‘멈추기 (서기)’와 그림의 Select(토크 해제)는 언제든 누를 수 있어요.</span></div>` : null}
    ${v.pad_unknown ? html`<div class="banner warn" role="status"><b>실제 게임패드 연결 여부를 알 수 없어요</b><span class="more">${v.pad_unknown}. 게임패드가 실제로 연결되어 있다면 그림의 스틱 입력은 그 입력에 가려져요.</span></div>` : null}
    ${mirror ? html`<div class="banner warn" role="status"><b>실제 게임패드 연결됨: 위 게임패드 그림은 그 입력을 따라 표시만 하고 명령은 보내지 않아요</b><span class="more">그래서 게임패드와 충돌하지 않아요. 일어서기, 걷기 시작, 앉기, 스킬, 소리 내기는 평소처럼 누를 수 있고, 그림의 Select로 토크 해제도 그대로 돼요.</span></div>` : null}

    <div class="pd-sec">
      <div class="pd-sec-h">서기 · 걷기 · 앉기</div>
      ${m.posture === 'servo_session' || st?.posture === 'servo_session' ? html`<p class="pd-small-p pd-why">서보 조정 중: 메인 프로그램이 멈춰 있어 서기·걷기를 쓸 수 없어요(위쪽 ‘제어 돌려주기’를 눌러야 돌아와요).</p>` : null}
      <div class="pd-bigs">${mainBtn(B.stand)}${mainBtn(B.walk, B.walk?.op === 'walk_stop' ? 'pd-stopbtn' : '')}${mainBtn(B.sit)}</div>
      ${/* [duck-patch] 넘어졌을 때 일어나기 */ ''}
      <div class="pd-bigs"><button class="pd-big" style="background:#2f6fde;color:#fff" disabled=${!!gu.status || locked || mirror || !gu.lying}
        title="누워 있을 때 걷기 모델을 다시 켜서 스스로 일어나게 해요" onClick=${gu.run}>
        <b>🙃 일어나기</b><small style="color:#fffc">${gu.status || (gu.lying ? '넘어졌을 때 눌러요' : '넘어졌을 때만 눌러요')}</small></button></div>
      ${gu.result ? html`<p class=${cx('pd-small-p', !gu.result.ok && 'pd-bad-t')}>${gu.result.ok ? '✓' : '×'} ${gu.result.text}</p>` : null}
      ${last ? html`<p class=${cx('pd-small-p', !last.ok && 'pd-bad-t')}>${last.ok ? '✓' : '×'} ${last.what}${last.by ? ` (${last.by})` : ''}: ${last.ok ? (last.reason || '메인 프로그램이 받았어요') : last.reason}</p>` : null}
    </div>

    <${AudioInteraction} pad=${pad} link=${link} activity=${padActivity} />
    <${MotionStudio} pad=${pad} link=${link} activity=${padActivity} />

    <div class="pd-sec">
      <div class="pd-sec-h">스킬<small>누를 때마다 한 번(공식 동작)</small></div>
      ${why(skWhy)}
      <div class="pd-acts">
        ${(m.skills || []).map((s) => html`<button class=${cx('pd-act', physSkill(s.name) && 'pd-lit')} disabled=${!s.ok || locked}
          title=${s.ok ? `robot.do ${s.name}` : s.why} onClick=${() => op({ op: 'skill', name: s.name })}>
          <b>${s.label}</b><small>${s.ok || skWhy ? '' : s.why}</small></button>`)}
        ${!(m.skills || []).length ? html`<p class="pd-small-p">${m.skills_why || '이 덕에는 스킬이 설정되지 않았어요'}</p>` : null}
      </div>
      <div class="pd-sec-h">소리 내기</div>
      <div class="pd-acts pd-sounds">
        ${(m.sounds || []).map((s) => html`<button class=${cx('pd-act', 'pd-chipbtn', mirror && s.tag === 'chirp' && (lax.rt || 0) > 0.3 && 'pd-lit')} disabled=${!s.ok}
          title=${s.ok ? `robot.sound ${s.tag}` : s.why} onClick=${() => op({ op: 'sound', tag: s.tag })}>${s.label}</button>`)}
      </div>
      <div class="pd-sec-h">동작<small>누르고 있는 동안만 동작, 떼면 멈춰요</small></div>
      ${why(actWhy)}
      <div class="pd-acts">
        ${(m.actions || []).map((a) => html`<${HoldButton} key=${a.id} item=${a} link=${link} onErr=${setErr} locked=${locked} quiet=${!!actWhy}
          lit=${mirror && a.id === 'mouth' && Math.max(lax.lt || 0, lax.rt || 0) > 0.1} />`)}
      </div>
      <div class="pd-sec-h">조합 동작<small>여러 동작을 이어서 해요. 누르고 있는 동안만 동작하며, 떼거나 토크 해제하거나 ‘정지’를 누르면 바로 멈춰요</small></div>
      ${comboWhy && comboWhy !== actWhy ? why(comboWhy) : null}
      <div class="pd-acts">
        ${(m.combos || []).map((a) => html`<${HoldButton} key=${a.id} item=${a} link=${link} onErr=${setErr} locked=${locked} quiet=${!!comboWhy} />`)}
      </div>
      ${m.running ? html`<p class="pd-small-p">‘${m.running.name}’ 진행 중: ${m.running.step + 1} / ${m.running.steps} 단계${m.running.by ? ` (${m.running.by})` : ''}</p>`
        : la ? html`<p class=${cx('pd-small-p', !la.ok && 'pd-bad-t')}>‘${la.name}’ ${la.result}</p>` : null}
      <p class="pd-small-p">조합 동작 직접 만들기: 다음 버전에 편집 화면이 추가돼요(만든 동작은 덕의 state 폴더에 저장돼요).</p>
    </div>
    <p class="pd-small-p">안전: 누르고 있을 때만 움직여요. 손을 떼거나, 게임패드 영역 밖으로 스크롤하거나, 다른 페이지로 가거나, 창 포커스를 잃거나, 페이지가 백그라운드로 가면 바로 멈춰요(머리와 몸도 원위치). 웹 연결이 끊겨도 덕이 0.5초 동안 명령을 못 받으면 스스로 멈춰요. 한 번에 한 페이지만 원격 조종할 수 있어요. 휴대폰에서 게임패드 그림의 빈 곳이나 버튼에서 시작해 아래로 쓸어내리면 페이지만 스크롤되고 덕은 움직이지 않아요.</p>
  </section>`;
}

// ---------------- 手柄区的 3D 鸭子（用户 10-18：「摇杆的左边应该是 3D 视图、右边是摇杆控制，这样控制着也能看见鸭子的状态」） ----------------
// 宽屏左侧是 3D 与摄像头上下两张卡，空间够时整体吸在仪表带下面；窄屏按顺序放在遥控上面。
// 跟总览舞台一样：实时关节、不缩放、单指滚页面两指转（duck3d 的 pageScroll，touch-action 也写在 CSS 里），不在视口就不画（duck3d 的 IO）；
// 模型几何体是 duck3d 模块里共用的缓存，不会加载两次。数据旧了去色（class，不用 style 字符串：代码审查 C6）。
// 下面一行小字：姿势 · 电量 · 现在的前后 / 平移 / 转弯（跟遥控卡的读数同一套公式、同一份摇杆状态）
function PadDuck({ st, pad, vp, live }) {
  const canvasRef = useRef(null);
  const duckRef = useRef(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    const d = new Duck3D(canvasRef.current, { view: 'front34', centerX: 0.5, centerY: 0.5, fill: 0.86, pageScroll: true });
    duckRef.current = d;
    d.load('model/').catch((e) => setErr(`3D 모델을 불러오지 못했어요: ${e.message}`));
    return () => d.dispose();
  }, []);
  useEffect(() => {
    if (!duckRef.current || !st) return;
    duckRef.current.setJoints(st.joints);
    duckRef.current.setGravity(st.gravity);
  }, [st]);
  const v = pad?.virtual || {};
  const ax = pad?.live?.axes || {};
  const mirror = vp.mirror;
  const f = mirror ? { lx: ax.lx || 0, ly: ax.ly || 0, rx: ax.rx || 0, ry: ax.ry || 0 } : vp.axes;
  const rows = readout(mirror ? 'drive' : vp.mode, f, v.limits || { v: 0.3, w: 1.5 }, v.inputs?.head ?? 2.5);
  const pct = st?.battery?.pct;
  const old = !live || st?.joints_age_ms == null || st.joints_age_ms > 1000;
  return html`<section class="board pd-card pd-3d" aria-label="덕의 현재 자세">
    <div class="pd-3d-stage"><canvas ref=${canvasRef} class=${old ? 'stage-stale' : ''}></canvas>
      ${err ? html`<span class="sv-loading">${err}</span>` : null}</div>
    <p class="pd-small-p pd-3d-line num">${pad?.motion?.posture_cn || '—'} · 배터리 ${typeof pct === 'number' ? `${Math.round(pct)}%` : '—'}
      ${rows.map(([n, val, u]) => ` · ${n} ${(Math.round(val * 100) / 100 || 0).toFixed(2)} ${u}`).join('')}${old ? ' · 데이터 오래됨' : ''}</p>
  </section>`;
}

// ---------------- 手柄区块（在总览里，往下一刷就是） ----------------

const TOPBAR_PX = 56;       // 吸顶的顶栏（styles.css .topbar）：看「在不在屏幕上」时扣掉它（审查 O1、O3）
const TABBAR_PX = 83;       // 手机底栏（styles.css .tabbar）

// 总览重排（方案 §1.2、审查 O11）：顺序是 页头 → 手柄图（按键表默认折起）+ 遥控 → 配对向导 / 测急停 / 配过的手柄。
// 不再有单独的手柄页：#/pad 是总览上的锚点（app.js 打开就滚到这里，id="pad-block"）。
// 这一块一直挂着，「在不在」看 padActivity（路由 + 页面可见 + 这一块在视口里）：watch、drive open / off、全部松开都挂在它上面
export function PadPage({ st, pad, link, api, previewActive = false, live: duckLive = true }) {
  const [msg, setMsg] = useState(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [kind, setKind] = useState('xbox');
  const [visualFits, setVisualFits] = useState(true);
  const rootRef = useRef(null);
  const s = pad?.status || {};
  const live = pad?.live || {};
  const w = pad?.wizard || { state: 'idle' };
  const showWizard = wizardOpen || w.state !== 'idle';
  // 认出来的型号优先；还没连手柄时按向导里选的型号画（默认 Xbox）
  const activeKind = live.device?.kind || s.active?.kind || kind;
  const vp = useVpad({ pad, st, link });
  // 图上显示什么：实体手柄连着（镜像）或者在配对的按键测试 → 实体手柄的；否则 → 网页上按着的
  const shown = vp.mirror || live.state === 'attached' ? live : vp.liveWeb;

  // 顶部提示换行时也按实际高度判断；放不下就随页面滚，不能把摄像头固定在屏幕外。
  useEffect(() => {
    const left = rootRef.current?.querySelector('.pd-left');
    if (!left) return;
    let frame = null;
    const measure = () => {
      frame = null;
      const height = left.getBoundingClientRect().height;
      const top = parseFloat(getComputedStyle(left).top);
      if (height > 0 && Number.isFinite(top)) setVisualFits(height + top + 16 <= innerHeight);
    };
    const schedule = () => { if (frame == null) frame = requestAnimationFrame(measure); };
    const observer = new ResizeObserver(schedule);
    for (const el of [left, document.querySelector('.band'), document.querySelector('.sticky-bar')]) {
      if (el) observer.observe(el);
    }
    window.addEventListener('resize', schedule);
    schedule();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); window.removeEventListener('resize', schedule); };
  }, []);

  const op = useCallback(async (args, timeout = 15000) => {
    const r = await link.cmd('pad.op', args, timeout);
    if (!r.ok) setMsg(r.reason || r.error || '실패했어요'); else setMsg(null);
    return r;
  }, []);

  // 这一块在不在视口里（扣掉吸顶的顶栏、手机底栏）。藏起来（切到别的页）时 IO 也报「不相交」，但晚一帧：
  // 路由那边 app.js 在 hashchange 里同步先算过了（padActivity.setRoute）
  // 看的是原来那几块：页头、手柄图、遥控、下面的配对 / 测急停卡——3D 卡不算（只看着鸭子不算在手柄区：用户 10-18 第三条）
  useEffect(() => {
    let io = null;
    const mq = window.matchMedia('(max-width: 700px)');
    const seen = new Map();
    const build = () => {
      if (io) io.disconnect();
      seen.clear();
      io = new IntersectionObserver((es) => {
        for (const e of es) seen.set(e.target, e.isIntersecting);
        padActivity.setInView([...seen.values()].some(Boolean));
      }, { rootMargin: `-${TOPBAR_PX}px 0px -${mq.matches ? TABBAR_PX : 0}px 0px`, threshold: 0 });
      const root = rootRef.current;
      if (root) for (const el of root.querySelectorAll(':scope > .pd-head, .pd-live, #pd-remote, :scope > .pd-more')) io.observe(el);
    };
    build();
    if (mq.addEventListener) mq.addEventListener('change', build);
    return () => {
      if (io) io.disconnect();
      if (mq.removeEventListener) mq.removeEventListener('change', build);
      padActivity.setInView(false);
    };
  }, []);

  // 告诉后端「有人在看手柄这一块」：后端这时才订阅 padd 旁路（订阅了 padd 才打开手柄设备，平时不花钱）。
  // 要连续在屏幕上 0.3 秒才开（一划而过别开旁路：审查 O1）；断线重连后马上补一次
  useEffect(() => {
    let since = ACT.active ? performance.now() : null;
    let t0 = null;
    const tick = () => {
      if (ACT.active && since != null && performance.now() - since >= WATCH_SETTLE_MS) link.cmd('pad.op', { op: 'watch' }, 3000);
    };
    const arm = () => { clearTimeout(t0); t0 = setTimeout(tick, WATCH_SETTLE_MS + 20); };
    const offAct = padActivity.subscribe(({ active, changed }) => {
      if (!changed) return;
      if (active) { since = performance.now(); arm(); } else { since = null; clearTimeout(t0); }
    });
    if (since != null) arm();
    const iv = setInterval(tick, WATCH_MS);
    const offLink = link.on((m) => { if (m.t === '_status' && m.status === 'open') arm(); });
    return () => { offAct(); offLink(); clearInterval(iv); clearTimeout(t0); };
  }, []);

  // 上手清单的「去做」（审查 O17）：打开配对向导、滚到测急停并让「测一次急停」拿到焦点、滚到配过的手柄 / 遥控
  useEffect(() => {
    const fn = (what) => {
      if (what === 'wizard') setWizardOpen(true);
      // 等向导画出来（两帧）再滚
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const el = document.getElementById({ wizard: 'pd-wizard', estop: 'pd-estop', known: 'pd-known', remote: 'pd-remote' }[what]);
        if (!el) return;
        el.scrollIntoView({ block: 'center' });
        const btn = what === 'estop' ? document.getElementById('pd-estop-btn') : null;
        try { (btn && !btn.disabled ? btn : el).focus({ preventScroll: true }); } catch { /* 老浏览器 */ }
      }));
    };
    GO.add(fn);
    return () => GO.delete(fn);
  }, []);
  useEffect(() => { if (w.state === 'idle' && !wizardOpen) setMsg(null); }, [w.state]);

  const connected = !!s.active || live.state === 'attached';
  const tapTag = { attached: '실시간', waiting: '게임패드 대기 중', absent: '버튼 입력 안 보임', denied: '버튼 읽기 권한 없음', error: '버튼을 읽을 수 없음', connecting: '연결 중', off: '' }[live.state] || '';
  return html`<section class="pd-page" id="pad-block" ref=${rootRef} aria-label="게임패드">
    <header class="pd-head">
      <h2>게임패드</h2>
      <${Summary} pad=${pad} />
      <span class="sv-spacer"></span>
      ${!showWizard ? html`<button class="btn-dark" onClick=${() => setWizardOpen(true)}>${connected ? '게임패드 하나 더 페어링' : '게임패드 페어링'}</button>` : null}
    </header>
    ${msg ? html`<div class="banner bad" role="alert"><b>${msg}</b><a href="#" onClick=${(e) => { e.preventDefault(); setMsg(null); }}>확인</a></div>` : null}
    ${s.error && live.state !== 'attached' ? html`<div class="banner warn" role="status"><b>configd의 게임패드 상태를 읽을 수 없어요</b><span class="more">${s.error}</span></div>` : null}
    ${s.netpad ? html`<div class="banner warn" role="status"><b>UDP 게임패드(netpad) 켜짐</b><span class="more">이때 padd는 PC에서 보내는 UDP 게임패드만 읽어서 Bluetooth 게임패드는 작동하지 않고 비상 정지도 Bluetooth 게임패드로 되지 않아요. Bluetooth 게임패드를 쓰려면 먼저 설정에서 [netpad]를 끄세요.</span></div>` : null}
    ${s.known && s.driver && s.driver !== 'active' ? html`<div class="banner bad" role="alert"><b>padd 실행 안 됨(${s.driver})</b><span class="more">게임패드가 연결되어 있어도 작동하지 않아요. padd는 메인 프로그램 robotd가 실행 중일 때만 시작돼요.</span></div>` : null}
    ${st?.posture === 'servo_session' ? html`<div class="banner warn" role="status"><b>서보 조정 중</b><span class="more">메인 프로그램이 멈춰 있어 게임패드, 원격 조종, 서기·걷기를 쓸 수 없어요. 서보 페이지를 떠나도 서보는 그대로 유지되며, 위쪽 ‘제어 돌려주기’를 눌러야 돌려줘요.</span></div>` : null}
    <div class="pd-main">
      <section class="board pd-card pd-live">
        <div class="pd-card-h"><h3>${live.device?.name || s.active?.name || `${kindOf(activeKind).label}${vp.mirror ? '' : ' (웹 게임패드)'}`}</h3>
          <span class="pd-livetag">${tapTag}${live.last_ms != null && live.state === 'attached' ? ` · ${fmtMs(live.last_ms)} 전 입력` : ''}</span></div>
        <div class=${cx('pd-zone', 'pd-svgzone', vp.kbOn && 'pd-kb')} ...${vp.zoneProps} aria-label="웹 게임패드(클릭 후 키보드 W/S/A/D/Q/E 사용)">
          <${GamepadSvg} kind=${activeKind} live=${shown} seen=${w.phase === 'keys' ? w.seen : null} ctl=${vp} keys=${pad?.motion?.keys} />
        </div>
        <${VpadBar} vp=${vp} pad=${pad} />
        ${['error', 'absent', 'denied'].includes(live.state) ? html`<p class="pd-small-p">${live.why || '버튼을 읽을 수 없음'}</p>` : null}
        ${!connected && live.state !== 'attached' ? html`<p class="pd-small-p">아직 실제 게임패드가 연결되지 않았어요. 위 그림이 웹 게임패드이며, 그림의 버튼을 실제 게임패드처럼 누를 수 있어요(버튼 기능은 덕의 padd 기준). 그림은 ${kindOf(activeKind).label} 모양이에요.</p>` : null}
        <details class="pd-legend-box">
          <summary>버튼 표: 각 버튼의 기능</summary>
          <${Legend} kind=${activeKind} live=${shown} bindings=${pad?.bindings} imuHead=${pad?.virtual?.pad_imu_head} />
        </details>
      </section>
      <div class=${cx('pd-left', !visualFits && 'pd-left-overflow')}><${PadDuck} st=${st} pad=${pad} vp=${vp} live=${duckLive} />
        <${InlineCamera} api=${api} active=${previewActive} /></div>
      <${Remote} st=${st} pad=${pad} link=${link} vp=${vp} />
    </div>
    <div class="pd-more">
      ${showWizard ? html`<${Wizard} w=${w} op=${op} kind=${kind} setKind=${setKind} onClose=${() => { setWizardOpen(false); op({ op: 'wizard_reset' }); }} />` : null}
      <${EStopTest} pad=${pad} op=${op} />
      <${KnownPads} pad=${pad} op=${op} />
    </div>
  </section>`;
}
