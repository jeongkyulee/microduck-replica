// 总览的「连 WiFi」卡片、设置里的 WiFi 一栏（任务 10b）。
// 鸭子开着热点时，手机连热点、打开 Studio，选家里的 WiFi、填密码；Studio 先关热点，再让 configd net.connect。
// 热点开关、net.* 都在后端（studio/net.py）；这里只管选网、确认、把「断开以后还能看」的话留在屏幕上。
// 换网以后的地址按设备写（openLines），「更多」页还有一块能复制的「这只鸭子的地址」（DuckAddresses）。
// 连接发出去、页面跟鸭子断了以后自己去找鸭子的新地址（任务 17，用户 10-21：「连 WiFi 弄了三下」）：每 2 秒用 new Image()
// 加载 duck-xxxx / duck-xxxx.local 上的 probe.svg（跨域加载图片不要 CORS），哪个先加载成功就跳过去；最多找 3 分钟。
// 探测逻辑（findUrls / probeImage / startFind）不碰页面，tests/wifi_find.mjs 在 Node 里用假时钟跑它。
import { html, useState, useEffect } from './vendor/preact-htm.module.js';
import { ConfirmBox } from './confirm.js';

const CSS = `
.wifi-card { padding: 16px 20px; display: flex; flex-direction: column; gap: 12px; }
.wifi-card h2 { margin: 0; font-size: 17px; font-weight: 600; }
.wifi-settings { padding: 16px 20px; display: flex; flex-direction: column; gap: 12px; }
.wifi-settings h2 { margin: 0; font-size: 15px; font-weight: 600; }
.wifi-lead { margin: 0; font-size: 13px; line-height: 1.6; color: var(--text-2); }
.wifi-last-try { padding: 9px 12px; border-radius: 10px; background: #FFF1F1; box-shadow: inset 0 0 0 1px rgba(215, 0, 21, .18);
  color: var(--danger); font-size: 14px; line-height: 1.55; }
.wifi-list { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.wifi-net, .wifi-manual { border-radius: 12px; background: #F7F7FA; min-width: 0; overflow: hidden; }
.wifi-net.on { background: #EEF5FF; box-shadow: inset 0 0 0 1px rgba(0, 113, 227, .22); }
.wifi-net-head, .wifi-manual-head { width: 100%; min-height: 48px; padding: 8px 12px; border: 0; background: transparent;
  display: flex; align-items: center; gap: 10px; text-align: left; font-size: 16px; color: var(--text); }
.wifi-manual-head { color: var(--text-2); font-size: 14px; }
.wifi-name { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.3; }
.wifi-name b { font-weight: 600; }
.wifi-sub { display: block; margin-top: 2px; font-size: 12px; color: var(--text-2); font-weight: 400; }
.wifi-badge { flex: none; font-size: 11px; padding: 1px 7px; border-radius: 999px; background: #E3F6EA; color: #1E7B3A; }
.wifi-lock { flex: none; font-size: 13px; opacity: .75; }
.wifi-bars { flex: none; width: 22px; height: 16px; display: inline-flex; align-items: flex-end; gap: 2px; }
.wifi-bars i { flex: 1; border-radius: 1px; background: #D5D5DB; height: 4px; }
.wifi-bars i:nth-child(2) { height: 7px; }
.wifi-bars i:nth-child(3) { height: 11px; }
.wifi-bars i:nth-child(4) { height: 15px; }
.wifi-bars i.on { background: var(--blue); }
.wifi-row-body { padding: 0 12px 12px; display: flex; flex-direction: column; gap: 8px; }
.wifi-psk-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.wifi-psk, .wifi-manual-name, .wifi-manual-psk { width: 100%; min-width: 0; height: 44px; padding: 0 12px;
  border: 1px solid #D2D2D7; border-radius: 10px; background: #FFF; color: var(--text); font: inherit; font-size: 16px; }
.wifi-show { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; color: var(--text-2); }
.wifi-btn { min-height: 40px; padding: 0 16px; border: 0; border-radius: 999px; background: #E5E5EA;
  color: var(--text); font: inherit; font-size: 14px; }
.wifi-btn.primary { background: var(--blue); color: #FFF; font-weight: 600; }
.wifi-btn:disabled { opacity: .45; }
.wifi-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.wifi-note { font-size: 13px; color: var(--text-2); line-height: 1.5; }
.wifi-msg { font-size: 13px; line-height: 1.5; color: var(--danger); }
.wifi-switching { padding: 12px 14px; border-radius: 12px; background: #FFF7EC; box-shadow: inset 0 0 0 1px #F5DDBF;
  font-size: 14px; line-height: 1.6; }
.wifi-switching b { display: block; margin-bottom: 4px; font-size: 15px; }
.wifi-switching p { margin: 2px 0 0; }
.wifi-now { display: flex; flex-direction: column; gap: 4px; font-size: 14px; line-height: 1.55; }
.wifi-now .big { font-size: 16px; font-weight: 600; }
.wifi-saved-row { display: flex; align-items: center; gap: 10px; min-height: 40px; padding: 4px 0; border-top: 1px solid var(--line); }
.wifi-saved-row .wifi-name { font-size: 15px; }
.wifi-flow { margin-top: 4px; padding-top: 12px; border-top: 1px solid var(--line); display: flex; flex-direction: column; gap: 10px; }
.wifi-open { margin: 4px 0 0; padding-left: 18px; font-size: 13px; line-height: 1.6; color: var(--text-2); }
.wifi-open li { overflow-wrap: anywhere; }
.wifi-finding .wifi-find-urls { font-size: 14px; color: var(--text); }
.wifi-finding .wifi-find-urls a { font-weight: 600; }
.duck-addr-row { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 4px 0; border-top: 1px solid var(--line); }
.duck-addr-row .wifi-name { font-size: 15px; }
.duck-addr-row .wifi-name a { overflow-wrap: anywhere; }
@media (max-width: 700px) {
  .wifi-card, .wifi-settings { padding: 14px 14px; }
  .wifi-net-head { min-height: 52px; padding: 10px 12px; }
  .wifi-btn { min-height: 44px; }
  .wifi-psk, .wifi-manual-name, .wifi-manual-psk { height: 46px; }
}
`;
if (typeof document !== 'undefined' && !document.getElementById('wifi-css')) {   // Node 里跑探测逻辑的测试时没有 document
  const s = document.createElement('style');
  s.id = 'wifi-css';
  s.textContent = CSS;
  document.head.appendChild(s);
}

const SEC = { open: '개방', wep: 'WEP', wpa_psk: 'WPA2', wpa3_sae: 'WPA3', enterprise: '엔터프라이즈 인증' };
const secLabel = (sec) => SEC[sec] || (sec ? '암호화' : '');
const pskFormatOk = (v) => v === '' || (v.length >= 8 && v.length <= 63) || /^[0-9a-fA-F]{64}$/.test(v);
const pskOk = (v) => v !== '' && pskFormatOk(v);

function Bars({ signal }) {
  const n = typeof signal === 'number' ? (signal >= 75 ? 4 : signal >= 50 ? 3 : signal >= 25 ? 2 : 1) : 0;
  return html`<span class="wifi-bars" title=${typeof signal === 'number' ? '신호 ' + signal : '신호 알 수 없음'}
    aria-label=${typeof signal === 'number' ? '신호 ' + signal : '신호 알 수 없음'}>
    ${[1, 2, 3, 4].map((i) => html`<i class=${i <= n ? 'on' : ''}></i>`)}</span>`;
}

function minutesSince(at) {
  if (typeof at !== 'number') return null;
  return Math.max(1, Math.round((Date.now() / 1000 - at) / 60));
}

// 换了网以后怎么打开 Studio，按设备写（10-20 真机：开着 Clash 系统代理的 Windows 打不开 duck-xxxx.local——走了代理、502；
// 不带点的 duck-xxxx Windows 用 LLMNR 问得到，代理按 <local> 绕过；IP 哪儿都能开）
export function openLines(net) {
  const host = net.hostname || 'duck-xxxx';
  return [
    `Windows PC: ${net.url_host || `http://${host}:8000/`} (프록시를 켜 둬도 열려요)`,
    `iPhone, Mac: ${net.url_local || `http://${host}.local:8000/`}`,
    `Android 폰이거나 위 주소가 모두 안 열릴 때: 공유기의 기기 목록에서 ${host}를 찾아 그 IP로 여세요`,
    'PC에서 Clash TUN 모드를 켠 채로 안 열리면: Clash에서 로컬 네트워크(192.168.0.0/16)를 직접 연결(DIRECT)로 설정하세요',
  ];
}

// ---------------- 连 WiFi 以后找鸭子的新地址（任务 17） ----------------
export const FIND_EVERY_MS = 2000;           // 每 2 秒探一轮
export const FIND_GIVEUP_MS = 3 * 60 * 1000; // 最多找 3 分钟
export const FIND_PROBE_MS = 6000;           // 一次探测最多等这么久（连不上的地址可能挂几十秒才报错）
export const FIND_SILENT_MS = 5000;          // 这么久没收到 Studio 的任何消息也算断了（WebSocket 有时不马上报断）

/** 要找的地址：http://<hostname>:<端口>/ 和 http://<hostname>.local:<端口>/（net.json 的 hostname，端口跟 --listen 一致）。 */
export function findUrls(net) {
  const host = (net && net.hostname) || 'duck-xxxx';
  const urls = [(net && net.url_host) || `http://${host}:8000/`, (net && net.url_local) || `http://${host}.local:8000/`];
  return urls.filter((u, i) => urls.indexOf(u) === i);
}

/** 用一张小图探一个地址：加载成功回 true，出错 / 超时回 false。跨域加载图片不要 CORS；?t= 防缓存。 */
export function probeImage(url, timeoutMs = FIND_PROBE_MS) {
  return new Promise((resolve) => {
    const img = new Image();
    let done = false;
    const end = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      img.onload = null; img.onerror = null;
      resolve(ok);
    };
    const timer = setTimeout(() => end(false), timeoutMs);
    img.onload = () => end(true);
    img.onerror = () => end(false);
    img.src = `${url}probe.svg?t=${Date.now()}`;
  });
}

/** 每 every 毫秒把 urls 各探一次（上一次还没回话的那个先不探），哪个先成功就 onFound(那个地址)、停下；
 *  giveUp 毫秒还没找到就 onGiveUp()、停下。回 {stop}：页面重新连上原来的地址（热点回来了）时调它，停下以后什么都不再回调。 */
export function startFind({ urls, onFound, onGiveUp, probe = probeImage, every = FIND_EVERY_MS, giveUp = FIND_GIVEUP_MS,
  now = () => Date.now(), timers = { setTimeout: (f, ms) => setTimeout(f, ms), clearTimeout: (t) => clearTimeout(t) } }) {
  const t0 = now();
  const inFlight = new Set();
  let stopped = false;
  let timer = null;
  const stop = () => {
    stopped = true;
    if (timer != null) timers.clearTimeout(timer);
    timer = null;
  };
  const tick = () => {
    timer = null;
    if (stopped) return;
    if (now() - t0 >= giveUp) { stop(); if (onGiveUp) onGiveUp(); return; }
    for (const url of urls) {
      if (inFlight.has(url)) continue;
      inFlight.add(url);
      Promise.resolve().then(() => probe(url)).then((ok) => {
        inFlight.delete(url);
        if (ok === true && !stopped) { stop(); if (onFound) onFound(url); }
      }, () => { inFlight.delete(url); });
    }
    timer = timers.setTimeout(tick, every);
  };
  tick();
  return { stop, get stopped() { return stopped; } };
}

// 确认框里的几行：热点卡片和设置里的「换一个 WiFi」只在第一句不同
function confirmLines(net, ssid, variant) {
  const back = variant === 'switch'
    ? '연결에 실패하면: 이 페이지 연결이 끊겨요. 핫스팟이 곧 다시 켜지니 휴대폰을 덕의 핫스팟에 다시 연결하면 이유를 볼 수 있어요.'
    : `연결에 실패하면: 핫스팟이 곧 다시 켜지니 휴대폰을 ${net.hotspot && net.hotspot.ssid ? net.hotspot.ssid : '덕의 자체 핫스팟'}에 다시 연결하면 이유를 볼 수 있어요.`;
  const first = variant === 'switch'
    ? `덕이 지금 Wi-Fi 연결을 끊고 ‘${ssid}’에 연결해요. 이 페이지 연결이 끊겨요.`
    : `덕이 핫스팟을 끄고 ‘${ssid}’에 연결해요. 휴대폰 연결이 끊겨요.`;
  return [first, '연결되면 휴대폰(또는 PC)을 집 Wi-Fi에 다시 연결하고 기기에 맞는 주소로 여세요:', ...openLines(net).map((l) => `· ${l}`), back];
}

// 复制一个地址。鸭子的局域网地址是 http，不算安全上下文，navigator.clipboard 用不了：退回老办法（选中一个看不见的输入框再 copy）
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* 退回下面 */ }
  try {
    const t = document.createElement('textarea');
    t.value = text;
    t.setAttribute('readonly', '');
    t.style.position = 'fixed';
    t.style.opacity = '0';
    document.body.appendChild(t);
    t.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(t);
    return ok;
  } catch { return false; }
}

function LastTry({ net }) {
  const lt = net.last_try;
  if (!lt || lt.ok !== false) return null;
  const why = lt.reason_text || '연결 실패';
  const ssid = net.hotspot && net.hotspot.ssid ? net.hotspot.ssid : '덕 핫스팟';
  return html`<div class="wifi-last-try" role="alert">지난번 ‘${lt.ssid || '이 Wi-Fi'}’ 연결에 실패했어요: ${why}
    ${net.mode === 'hotspot' ? html`<div>핫스팟이 곧 다시 켜지니 휴대폰을 ${ssid}에 다시 연결하면 이유를 볼 수 있어요.</div>` : null}</div>`;
}

function Switching({ net, ssid, variant }) {
  return html`<div class="wifi-switching" role="status">
    <b>전환 중… 휴대폰 연결이 곧 끊겨요</b>
    ${confirmLines(net, ssid || '이 Wi-Fi', variant).map((line) => html`<p>${line}</p>`)}
  </div>`;
}

// 「断了」= 跟 Studio 的连接不在，或者 5 秒没收到任何消息（Main 每 250 ms 重画一次，WifiFlow 跟着重算）
const linkGone = (link) => link.status !== 'open' || (link.lastAt > 0 && performance.now() - link.lastAt > FIND_SILENT_MS);

// 页面跟鸭子断了以后：在找鸭子的新地址（每 2 秒探一次，找到就跳过去）；3 分钟没找到就换回原来那段说明
function Finding({ net, find, variant }) {
  const ssid = find.ssid || '이 Wi-Fi';
  if (find.phase === 'timeout') {
    return html`<div class="wifi-switching wifi-finding" role="status" data-phase="timeout">
      <b>3분 동안 덕을 찾지 못했어요: 직접 열어 주세요</b>
      ${confirmLines(net, ssid, variant).slice(1).map((line) => html`<p>${line}</p>`)}
    </div>`;
  }
  return html`<div class="wifi-switching wifi-finding" role="status" data-phase="finding">
    <b>덕이 ‘${ssid}’에 연결하는 중…</b>
    <p>이 기기를 ‘${ssid}’에 다시 연결해 주세요(유선 랜을 쓰는 PC는 그대로 두세요). 덕을 찾으면 자동으로 열려요.</p>
    <ul class="wifi-open wifi-find-urls">${find.urls.map((u) => html`<li><a href=${u}>${u}</a>${/\.local[:/]/.test(u) ? ' (iPhone, Mac)' : ' (Windows PC)'}</li>`)}</ul>
    <p>찾지 못하면: 공유기의 기기 목록에서 ${net.hostname || 'duck-xxxx'}의 IP를 찾으세요.</p>
  </div>`;
}

export function WifiFlow({ net, link, variant = 'card' }) {
  const [scan, setScan] = useState({ networks: [], loading: true, error: null, cached: false, scan_at: null });
  const [sel, setSel] = useState(null);
  const [psk, setPsk] = useState('');
  const [show, setShow] = useState(false);
  const [manual, setManual] = useState(false);
  const [manualName, setManualName] = useState('');
  const [manualPsk, setManualPsk] = useState('');
  const [manualShow, setManualShow] = useState(false);
  const [confirm, setConfirm] = useState(null);        // {ssid, psk}
  const [trying, setTrying] = useState(null);
  const [switching, setSwitching] = useState(false);
  const [startedAt, setStartedAt] = useState(0);
  const [msg, setMsg] = useState(null);
  // 连接发出去以后要找的鸭子新地址：{ssid, urls, phase}。phase：wait（还连着）→ finding（断了，在探）→ timeout（3 分钟没找到）
  const [find, setFind] = useState(null);
  const [linkUp, setLinkUp] = useState(link.status === 'open');
  useEffect(() => link.on((m) => { if (m.t === '_status') setLinkUp(m.status === 'open'); }), []);
  const gone = !linkUp || linkGone(link);

  const rescan = async () => {
    setScan((s) => ({ ...s, loading: true, error: null }));
    const r = await link.cmd('net.op', { op: 'scan' }, 25000);
    if (!r.ok) {
      setScan({ networks: [], loading: false, error: r.reason || r.error || 'Wi-Fi 목록을 읽을 수 없어요', cached: false, scan_at: null });
      return;
    }
    const d = r.data || {};
    setScan({ networks: Array.isArray(d.networks) ? d.networks : [], loading: false, error: null,
      cached: !!d.cached, scan_at: d.scan_at || null });
  };
  useEffect(() => {
    let alive = true;
    (async () => {
      await link.whenOpen();
      if (alive) await rescan();
    })();
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!switching && !find) return;
    const lt = net.last_try;
    // 连着的时候这一次有了结果（或者早就不忙了）：不用再找
    if ((lt && typeof lt.at === 'number' && startedAt && lt.at * 1000 >= startedAt - 2000)
      || (!net.busy && startedAt && Date.now() - startedAt > 12000)) { setSwitching(false); setFind(null); }
  }, [net.busy, net.last_try ? net.last_try.at : null]);

  // 断了：开始找鸭子。断过又连上了原来的地址（热点回来了，说明没连上）：停止探测、退回「等结果」，
  // 上面那个 effect 一收到这一次的 last_try 就收起，失败原因照旧由 LastTry 显示（只是手机睡了几秒、其实没断，也不会把找鸭子弄丢）
  useEffect(() => {
    if (!find) return;
    if (gone && find.phase === 'wait') setFind({ ...find, phase: 'finding' });
    else if (!gone && find.phase !== 'wait') setFind({ ...find, phase: 'wait' });
  }, [gone, find]);
  useEffect(() => {
    if (!find || find.phase !== 'finding') return undefined;
    const f = startFind({
      urls: find.urls,
      onFound: (url) => { if (linkGone(link)) location.href = url; },     // 原来的地址刚好又连上了：不跳，交给上面停下
      onGiveUp: () => setFind((x) => (x ? { ...x, phase: 'timeout' } : x)),
    });
    return () => f.stop();
  }, [find ? find.phase : null]);

  // 确认框在卡片最下面：手机上点了「连接」看不到它，弹出时滚过去
  useEffect(() => {
    if (!confirm) return;
    const e = document.querySelector('.wifi-confirm-wrap');
    if (e && e.scrollIntoView) e.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [confirm]);

  const pick = (n) => {
    if (sel === n.ssid) { setSel(null); setPsk(''); return; }
    setSel(n.ssid); setPsk(''); setShow(false); setMsg(null);
  };
  const ask = (ssid, pass, locked = false) => {
    if (!ssid) { setMsg('먼저 Wi-Fi 이름을 입력하세요'); return; }
    if (locked && !pass) { setMsg('암호화된 Wi-Fi예요. 비밀번호를 입력하세요'); return; }
    if (!pskFormatOk(pass)) { setMsg('Wi-Fi 비밀번호는 8–63자 또는 16진수 64자리여야 해요'); return; }
    setMsg(null);
    setConfirm({ ssid, psk: pass });
  };
  const start = async () => {
    if (!confirm) return;
    const { ssid, psk: pass } = confirm;
    setConfirm(null); setTrying(ssid); setStartedAt(Date.now()); setSwitching(true); setMsg(null);
    const wasOpen = link.status === 'open';
    setFind({ ssid, urls: findUrls(net), phase: 'wait' });
    const r = await link.cmd('net.op', { op: 'connect', ssid, psk: pass }, 20000);
    // Studio 明说不行、本来就没连着、或者连着却没回话：没发出去。回执路上连接断了：多半已经开始切换，接着找鸭子
    if (!r.ok && (r.reason || !wasOpen || link.status === 'open')) {
      setSwitching(false); setFind(null); setMsg(r.reason || r.error || '보내지 못했어요');
    }
  };

  const nets = scan.networks || [];
  const ago = scan.cached ? minutesSince(scan.scan_at) : null;
  const busy = switching || net.busy === 'connecting' || (!!find && find.phase !== 'wait');
  return html`<div class="wifi-flow">
    ${find && find.phase !== 'wait' ? html`<${Finding} net=${net} find=${find} variant=${variant} />`
      : busy ? html`<${Switching} net=${net} ssid=${trying || (net.last_try && net.last_try.ssid)} variant=${variant} />` : null}
    ${scan.error ? html`<div class="wifi-msg">${scan.error}</div>` : null}
    <div class="wifi-list">
      ${nets.map((n) => {
        const on = sel === n.ssid;
        const open = n.security === 'open';
        const needs = !open;
        const can = open || pskOk(psk);
        return html`<div class=${'wifi-net' + (on ? ' on' : '')} data-ssid=${n.ssid}>
          <button class="wifi-net-head" type="button" aria-expanded=${on ? 'true' : 'false'} onClick=${() => pick(n)}>
            <${Bars} signal=${n.signal} />
            <span class="wifi-name"><b>${n.ssid}</b><span class="wifi-sub">${secLabel(n.security)}${n.saved ? ' · 저장됨' : ''}</span></span>
            ${n.saved ? html`<span class="wifi-badge">저장됨</span>` : null}
            ${open ? null : html`<span class="wifi-lock" title="${secLabel(n.security)}">🔒</span>`}
          </button>
          ${on ? html`<div class="wifi-row-body">
            ${needs ? html`<div class="wifi-psk-row">
              <input class="wifi-psk" type=${show ? 'text' : 'password'} value=${psk} autocomplete="new-password"
                placeholder="집 Wi-Fi 비밀번호" onInput=${(e) => setPsk(e.target.value)} />
              <label class="wifi-show"><input type="checkbox" checked=${show} onChange=${(e) => setShow(e.target.checked)} /> 비밀번호 표시</label>
            </div>${n.saved ? html`<div class="wifi-note">저장됨. 덕은 연결할 때마다 비밀번호가 필요해요(공식 Wi-Fi 설정 프로그램의 규칙).</div>` : null}`
              : html`<div class="wifi-note">개방 네트워크라 비밀번호가 필요 없어요.</div>`}
            <div class="wifi-actions"><button class="wifi-btn primary wifi-connect" type="button" disabled=${!can || busy}
              onClick=${() => ask(n.ssid, needs ? psk : '', needs)}>연결</button></div>
          </div>` : null}
        </div>`;
      })}
    </div>
    <div class="wifi-manual">
      <button class="wifi-manual-head" type="button" aria-expanded=${manual ? 'true' : 'false'} onClick=${() => setManual(!manual)}>
        ${manual ? '접기' : '다른 네트워크(이름 직접 입력)'}
      </button>
      ${manual ? html`<div class="wifi-row-body">
        <input class="wifi-manual-name" value=${manualName} placeholder="Wi-Fi 이름" onInput=${(e) => setManualName(e.target.value)} />
        <input class="wifi-manual-psk" type=${manualShow ? 'text' : 'password'} value=${manualPsk}
          placeholder="비밀번호(개방 네트워크는 비워 두세요)" autocomplete="new-password" onInput=${(e) => setManualPsk(e.target.value)} />
        <label class="wifi-show"><input type="checkbox" checked=${manualShow} onChange=${(e) => setManualShow(e.target.checked)} /> 비밀번호 표시</label>
        <div class="wifi-actions"><button class="wifi-btn primary wifi-manual-connect" type="button" disabled=${busy || !manualName}
          onClick=${() => ask(manualName, manualPsk)}>연결</button></div>
      </div>` : null}
    </div>
    <div class="wifi-actions">
      <button class="wifi-btn wifi-rescan" type="button" disabled=${scan.loading || busy} onClick=${rescan}>
        ${scan.loading ? '스캔 중…' : '다시 스캔'}</button>
      ${ago ? html`<span class="wifi-note">${ago}분 전에 스캔한 결과예요</span>` : null}
    </div>
    ${msg ? html`<div class="wifi-msg">${msg}</div>` : null}
    ${confirm ? html`<div class="wifi-confirm-wrap"><${ConfirmBox} cls="wifi-confirm" lines=${confirmLines(net, confirm.ssid, variant)}
      confirmLabel=${'연결 끊고 ‘' + confirm.ssid + '’에 연결'} onCancel=${() => setConfirm(null)} onConfirm=${start} /></div>` : null}
  </div>`;
}

export function WifiCard({ net, link, secure }) {
  if (!net || !net.known || net.mode !== 'hotspot') return null;
  return html`<section class="board wifi-card" aria-label="Wi-Fi 연결">
    <h2>Wi-Fi 연결</h2>
    <p class="wifi-lead">지금은 덕의 자체 핫스팟(${net.hotspot && net.hotspot.ssid ? net.hotspot.ssid : 'Microduck'})이에요.
      집 Wi-Fi를 고르고 비밀번호를 입력하면 덕이 연결해요. 연결되면 휴대폰(또는 PC)을 집 Wi-Fi에 다시 연결하고 기기에 맞는 주소로 여세요:</p>
    <ul class="wifi-open">${openLines(net).map((l) => html`<li>${l}</li>`)}</ul>
    <${LastTry} net=${net} />
    <${WifiFlow} net=${net} link=${link} />
    ${secure === false ? html`<div class="wifi-note" role="note">핫스팟 비밀번호는 누구나 알 수 있어서 근처 사람도 접속해 덕을 조종할 수 있어요. 밖에서 시연하기 전에 ‘더보기’에서 로그인 비밀번호를 설정하세요</div>` : null}
  </section>`;
}

export function WifiSettings({ net, link }) {
  const [flow, setFlow] = useState(false);
  const [scan, setScan] = useState(null);
  const [forget, setForget] = useState(null);
  const [msg, setMsg] = useState(null);
  const load = async () => {
    const r = await link.cmd('net.op', { op: 'scan' }, 25000);
    setScan(r.ok ? (r.data || { networks: [] }) : { networks: [], error: r.reason || r.error });
  };
  useEffect(() => {
    if (!net || !net.known) return undefined;
    let alive = true;
    (async () => { await link.whenOpen(); if (alive) await load(); })();
    return () => { alive = false; };
  }, [net && net.known]);
  if (!net || !net.known) return null;
  const saved = (scan && scan.networks ? scan.networks : []).filter((n) => n.saved);
  const doForget = async (ssid) => {
    setForget(null); setMsg(null);
    const r = await link.cmd('net.op', { op: 'forget', ssid }, 15000);
    if (!r.ok) { setMsg(r.reason || r.error || '삭제하지 못했어요'); return; }
    setMsg(r.data && r.data.removed === false ? `덕에 원래 ‘${ssid}’이(가) 저장돼 있지 않았어요` : `‘${ssid}’을(를) 삭제했어요`);
    load();
  };
  const current = net.mode === 'hotspot' ? '덕의 자체 핫스팟' : (net.ssid || 'Wi-Fi 연결 안 됨');
  return html`<div class="board wifi-settings" aria-label="Wi-Fi 설정">
    <h2>WiFi</h2>
    <${LastTry} net=${net} />
    <div class="wifi-now">
      <div class="big">현재: ${current}</div>
      ${net.mode === 'hotspot' ? html`<div>핫스팟 ${net.hotspot && net.hotspot.ssid ? net.hotspot.ssid : '—'} · 비밀번호 ${net.hotspot && net.hotspot.psk ? net.hotspot.psk : '—'}</div>`
        : net.mode === 'wifi' ? html`<div class="wifi-actions"><${Bars} signal=${net.signal} /><span>신호 ${net.signal ?? '—'}</span><span>IP ${net.ip4 || '—'}</span></div>`
          : html`<div>지금 Wi-Fi에 연결돼 있지 않아요.</div>`}
      <div class="wifi-note">Studio를 여는 주소는 위의 ‘이 덕의 주소’를 보세요(기기에 맞게 골라 복사할 수 있어요).</div>
    </div>
    <div class="wifi-actions"><button class="wifi-btn primary" type="button" onClick=${() => setFlow(!flow)}>
      ${flow ? '접기' : '다른 Wi-Fi로 변경'}</button></div>
    ${flow ? html`<div class="wifi-flow"><${WifiFlow} net=${net} link=${link} variant="switch" /></div>` : null}
    <div>
      <div class="wifi-note">저장된 네트워크</div>
      ${scan && scan.error ? html`<div class="wifi-msg">${scan.error}</div>` : null}
      ${saved.length ? saved.map((n) => html`<div class="wifi-saved-row">
        <span class="wifi-name">${n.ssid}</span>
        ${n.ssid === net.ssid ? html`<span class="wifi-badge">사용 중</span>` : null}
        <button class="wifi-btn wifi-forget" type="button" data-ssid=${n.ssid}
          onClick=${() => n.ssid === net.ssid ? setForget(n.ssid) : doForget(n.ssid)}>삭제</button>
      </div>`) : html`<div class="wifi-note">${scan ? '저장된 Wi-Fi가 아직 없어요.' : '불러오는 중…'}</div>`}
    </div>
    ${msg ? html`<div class="wifi-note">${msg}</div>` : null}
    ${forget ? html`<div class="wifi-confirm-wrap"><${ConfirmBox} cls="wifi-confirm"
      lines=${[`‘${forget}’을(를) 삭제하면 덕의 연결이 끊겨요. 연결할 다른 Wi-Fi가 없으면 1분 후 핫스팟을 켜요.`]}
      confirmLabel="삭제" onCancel=${() => setForget(null)} onConfirm=${() => doForget(forget)} /></div>` : null}
  </div>`;
}

// 「更多」页的「这只鸭子的地址」（10-20 真机验收：开着 Clash 的电脑打不开 .local）：后端 net.urls 列出现在能用的
// IP（configd net.status 的 ip4；热点模式是 10.42.0.1）、duck-xxxx、duck-xxxx.local，每个一个复制按钮
export function DuckAddresses({ net }) {
  const [copied, setCopied] = useState(null);       // {url, ok}
  useEffect(() => {
    if (!copied) return undefined;
    const t = setTimeout(() => setCopied(null), 1500);
    return () => clearTimeout(t);
  }, [copied]);
  if (!net || !net.known) return null;
  const urls = net.urls || [];
  const copy = async (url) => setCopied({ url, ok: await copyText(url) });
  return html`<div class="board wifi-settings duck-addr" aria-label="이 덕의 주소">
    <h2>이 덕의 주소</h2>
    <p class="wifi-lead">${net.mode === 'hotspot' ? '지금은 덕의 자체 핫스팟이에요: 핫스팟에 연결된 휴대폰은 IP 주소를 쓰세요.'
      : '덕과 같은 Wi-Fi에 있다면 기기에 맞는 주소를 고르세요.'}</p>
    ${urls.map((u) => html`<div class="duck-addr-row" data-kind=${u.kind}>
      <span class="wifi-name"><a href=${u.url}>${u.url}</a><span class="wifi-sub">${u.note}</span></span>
      <button class="wifi-btn duck-addr-copy" type="button" onClick=${() => copy(u.url)}>
        ${copied && copied.url === u.url ? (copied.ok ? '복사됨' : '복사할 수 없어요. 주소를 길게 눌러 복사하세요') : '복사'}</button>
    </div>`)}
    ${urls.some((u) => u.kind === 'ip') ? null
      : html`<div class="wifi-note">지금은 IP를 알 수 없어요(Wi-Fi 미연결 또는 Wi-Fi 설정 프로그램을 읽을 수 없음): 공유기의 기기 목록에서 ${net.hostname || 'duck-xxxx'}를 찾으세요.</div>`}
    <div class="wifi-note">Android 폰에서 이름 주소가 안 열리면 IP를 쓰세요. PC에서 Clash TUN 모드를 켠 채로 안 열리면 Clash에서 로컬 네트워크(192.168.0.0/16)를 직접 연결(DIRECT)로 설정하세요.</div>
  </div>`;
}
