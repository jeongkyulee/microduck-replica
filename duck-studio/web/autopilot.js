// [duck-patch] ToF autopilot brain: go straight, turn away in front of an obstacle.
// Pure logic (no DOM, no network) so it can be tested on its own. auto.js feeds it ToF frames and sends the result
// through the web remote (useVpad.setAuto), which keeps every Studio safety rule (deadman 0.5 s, one driver, release on leave).

const VALID = (st) => st === 5 || st === 9;
const MAX_MM = 4000;

export const AUTO_DEFAULTS = {
  speed: 0.15,     // m/s forward when the way is clear
  turn: 0.8,       // rad/s while turning away
  stop: 350,       // mm: closer than this in front -> stop and turn
  slow: 800,       // mm: closer than this in front -> slow down
  clear: 600,      // mm: a turn ends when the front is at least this far
  side: 'auto',    // which way to turn: auto (more room) | left | right
  steer: true,     // gently steer away from the closer side while going straight
  corridor: 120,   // mm: half the width of the path the duck walks through (body half-width + margin)
  maxTurnS: 10,    // give up (stop) after turning this long without finding a way
  maxHeadRad: 0.35 // pause while the head is turned more than this (the sensor is on the head)
};

function rowsOf(name) {
  return name === 'all' ? [0, 8] : name === 'upper' ? [1, 4] : name === 'lower' ? [4, 7] : [3, 5];
}

function orient(i, rot, mirror) {
  let r = Math.floor(i / 8), c = i % 8;
  for (let k = 0; k < ((rot / 90) & 3); k++) [r, c] = [c, 7 - r];
  if (mirror) c = 7 - c;
  return [r, c];
}

// One ToF frame -> what the duck sees. path = nearest forward distance of anything inside the duck's walking corridor
// (|sideways offset| < corridor), worked out from each column's angle in the field of view. Columns run left (0) to right (7) after the lidar page's orientation fix.
// A zone with status 255 means "no target" (nothing within range) and counts as open space; any other non-valid status
// is "unsure". Too many unsure zones in the rows we look at -> the caller pauses instead of guessing.
export function perceive(frame, view, corridor = AUTO_DEFAULTS.corridor) {
  const [r0, r1] = rowsOf(view.rows);
  const col = new Array(8).fill(null);
  let open = 0, unsure = 0, total = 0;
  if (!frame || !Array.isArray(frame.distance_mm) || frame.distance_mm.length !== 64) return null;
  for (let i = 0; i < 64; i++) {
    const [r, c] = orient(i, view.rot || 0, !!view.mirror);
    if (r < r0 || r >= r1) continue;
    total++;
    const st = frame.status[i], mm = frame.distance_mm[i];
    if (VALID(st) && mm > 0 && mm <= MAX_MM) { if (col[c] === null || mm < col[c]) col[c] = mm; }
    else if (st === 255) open++;
    else unsure++;
  }
  const fov = ((view.fov || 45) * Math.PI) / 180;
  let path = Infinity;
  col.forEach((mm, c) => {
    if (mm === null) return;
    const a = ((3.5 - c) / 8) * fov;
    // a column covers fov/8; use its edge nearest the centre line so a box at the column's edge is not missed
    const inner = Math.max(0, Math.abs(a) - fov / 16);
    if (mm * Math.sin(inner) < corridor) path = Math.min(path, mm * Math.cos(inner));
  });
  const near = (a, b) => { let m = Infinity; for (let c = a; c <= b; c++) if (col[c] !== null && col[c] < m) m = col[c]; return m; };
  return { col, path, left: near(0, 2), front: near(2, 5), right: near(5, 7), unsure, total, shaky: total > 0 && unsure > total / 2 };
}

const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

// One control step. mem is the autopilot's memory between steps ({mode, dir, since}); returns {vx, vyaw, mem, why}.
// vx in m/s (forward +), vyaw in rad/s (left / counter-clockwise +).
export function decide(seen, mem, p, now) {
  const m = mem && mem.mode ? mem : { mode: 'go', dir: 0, since: now };
  if (!seen) return { vx: 0, vyaw: 0, mem: m, why: 'ToF 값이 없어요' };
  if (seen.shaky) return { vx: 0, vyaw: 0, mem: m, why: 'ToF 값이 불안정해요(가까운 물체나 햇빛?)' };
  const roomL = Math.min(seen.left, 2000), roomR = Math.min(seen.right, 2000);

  if (m.mode === 'turn') {
    const t = (now - m.since) / 1000;
    if (seen.path >= Math.max(p.clear, p.stop + 100) && t > 0.4) return decide(seen, { mode: 'go', dir: 0, since: now }, p, now);
    if (t > p.maxTurnS) return { vx: 0, vyaw: 0, mem: { mode: 'stuck', dir: 0, since: now }, why: `${p.maxTurnS}초 동안 돌아도 길이 없어요` };
    return { vx: 0, vyaw: m.dir * p.turn, mem: m, why: m.dir > 0 ? '장애물: 왼쪽으로 도는 중' : '장애물: 오른쪽으로 도는 중' };
  }
  if (m.mode === 'stuck') return { vx: 0, vyaw: 0, mem: m, why: '길을 못 찾아 멈췄어요' };

  // go
  if (seen.path < p.stop) {
    const dir = p.side === 'left' ? 1 : p.side === 'right' ? -1 : (roomL >= roomR ? 1 : -1);
    return decide(seen, { mode: 'turn', dir, since: now }, p, now);
  }
  const k = p.slow > p.stop ? clamp((seen.path - p.stop) / (p.slow - p.stop), 0, 1) : 1;
  const vx = p.speed * (0.35 + 0.65 * k);
  let vyaw = 0;
  if (p.steer && (roomL < 1500 || roomR < 1500)) vyaw = 0.4 * p.turn * clamp((roomL - roomR) / 1000, -1, 1);
  return { vx, vyaw, mem: m, why: k < 1 ? `앞에 물체 ${Math.round(seen.path)} mm: 천천히` : '직진' };
}

// m/s, rad/s -> page stick units (same formula as pad_drive.sticks_to_intent, inverted). Below the 0.1 dead zone counts as 0.
export function toSticks(vx, vyaw, lim) {
  const v = lim && lim.v > 0 ? lim.v : 0.3, w = lim && lim.w > 0 ? lim.w : 1.5;
  const ly = clamp(-vx / v, -1, 1), rx = clamp(-vyaw / w, -1, 1);
  return { lx: 0, ly: Math.abs(ly) < 0.1 && vx !== 0 ? -0.1 * Math.sign(vx) : ly, rx: Math.abs(rx) < 0.1 ? 0 : rx, ry: 0 };
}
