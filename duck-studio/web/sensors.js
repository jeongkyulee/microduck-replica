import { html, useState, useEffect, useRef } from './vendor/preact-htm.module.js';
import { CameraLink } from './camera-link.js';

if (typeof document !== 'undefined' && !document.getElementById('sensors-css')) {
  const sheet = document.createElement('link');
  sheet.id = 'sensors-css'; sheet.rel = 'stylesheet';
  sheet.href = new URL('./sensors.css', import.meta.url).href;
  document.head.appendChild(sheet);
}

const emptyTof = (state, reason, extra = {}) => ({ ...extra, state, reason, zones: [], valid_count: null, nearest_mm: null, farthest_mm: null });
const finite = n => typeof n === 'number' && Number.isFinite(n);

export function tofSnapshot(data) {
  if (!data || !['ready', 'waiting', 'unavailable', 'error'].includes(data.state)) return emptyTof('error', 'ToF에서 받은 데이터가 올바르지 않아요.');
  const info = { sensor: typeof data.sensor === 'string' ? data.sensor : null, simulated: data.simulated === true,
    hz: finite(data.hz) ? data.hz : null, seq: data.seq, age_ms: data.age_ms };
  if (data.state !== 'ready') return emptyTof(data.state, data.reason || '', info);
  if (data.rows !== 8 || data.cols !== 8 || !Array.isArray(data.distance_mm) || data.distance_mm.length !== 64 ||
    !Array.isArray(data.status) || data.status.length !== 64 || !data.distance_mm.every(finite) ||
    !data.status.every(n => Number.isInteger(n) && n >= 0 && n <= 255) || !finite(data.age_ms) || data.age_ms < 0) {
    return emptyTof('error', 'ToF 프레임 형식이 올바르지 않아요. 다음 8 × 8 측정값을 기다리는 중이에요.', info);
  }
  if (data.age_ms >= 3000) return emptyTof('stale', '측정값이 오래됐어요. 새 ToF 프레임을 기다리는 중이에요.', info);
  const zones = data.status.map((status, i) => {
    const raw_mm = data.distance_mm[i];
    const kind = status === 255 ? 'no_target' : (status === 5 || status === 9) && raw_mm > 0 ? 'range' : 'unusable';
    return { kind, mm: kind === 'range' ? raw_mm : null, status, raw_mm };
  });
  const values = zones.filter(z => z.kind === 'range').map(z => z.mm);
  return { ...info, state: 'ready', reason: '', zones, valid_count: values.length,
    nearest_mm: values.length ? Math.min(...values) : null, farthest_mm: values.length ? Math.max(...values) : null };
}

export function cameraSource(config, producer) {
  const configured = config?.source === 'test' ? '설정: 테스트 화면' : config?.source === 'camera' ? '설정: 카메라' : '설정된 소스 알 수 없음';
  const simulated = producer?.simulated === true || producer?.simulated === 'true';
  return { label: simulated ? `${configured} · 런타임은 시뮬레이션 장치` : configured, verified: false,
    note: config?.source === 'test' ? '현재 설정은 테스트 패턴을 사용해요. 영상이 재생되어도 실제 카메라가 연결됐다는 뜻은 아니에요.'
      : simulated ? '런타임이 시뮬레이션 장치라고 명시하고 있어요.'
        : '소스 정보는 읽기 전용 설정을 따른 것이에요. 실제 카메라가 정상인지는 실제 화면을 보고 확인하세요.' };
}

export function createTofReader({ request, onValue, intervalMs = 500, staleMs = 3000,
  now = () => performance.now(), setTimeout = globalThis.setTimeout, clearTimeout = globalThis.clearTimeout }) {
  let generation = 0, timer = null, staleTimer = null, controller = null, active = false;
  const stop = () => { active = false; generation++; clearTimeout(timer); clearTimeout(staleTimer); controller?.abort(); controller = null; };
  const read = async current => {
    if (!active || current !== generation) return;
    const requestStartedAt = now();
    controller = new AbortController();
    try {
      const result = await request(controller.signal);
      if (!active || current !== generation) return;
      if (!result?.ok) throw Error(typeof result?.error === 'string' ? result.error : 'ToF를 읽지 못했어요.');
      const data = result.data;
      const serverAge = data?.age_ms;
      const received = finite(serverAge) && serverAge >= 0
        ? { ...data, age_ms: serverAge + Math.max(0, now() - requestStartedAt) } : data;
      const value = tofSnapshot(received);
      clearTimeout(staleTimer);
      onValue({ ...value, receivedAt: now(), updatedAt: Date.now() });
      if (value.state === 'ready') staleTimer = setTimeout(() => {
        if (active && current === generation) onValue(emptyTof('stale', '측정값이 오래됐어요. 새 ToF 프레임을 기다리고 있어요.'));
      }, Math.max(0, staleMs - value.age_ms));
    } catch (error) {
      if (active && current === generation) {
        clearTimeout(staleTimer);
        onValue(emptyTof('error', error?.name === 'AbortError' ? 'ToF 읽기 시간이 초과됐어요. 서비스 연결을 확인하세요.' : error.message || 'ToF 연결이 끊겼어요.'));
      }
    } finally {
      if (active && current === generation) { controller = null; timer = setTimeout(() => read(current), intervalMs); }
    }
  };
  return { start() { stop(); active = true; onValue(emptyTof('loading', 'ToF 읽는 중…')); read(generation); }, stop };
}

function useVisible() {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden');
  useEffect(() => {
    const change = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  return visible;
}

const uncheckedBand = (reason = '눌러서 자세히 보기') => ({ state: 'unknown', word: '미확인', small: reason });
const checkingBand = () => ({ state: 'checking', word: '확인 중', small: '상태만 읽음' });

export function cameraBandStatus(data) {
  if (data?.service_state === 'offline') return { state: 'offline', word: '연결 안 됨', small: '영상 서비스 응답 없음' };
  if (data?.service_state !== 'online') return uncheckedBand();
  if (data.source === 'test') return { state: 'test', word: '테스트 화면', small: '영상 서비스 온라인' };
  return { state: 'online', word: '서비스 온라인', small: data.source === 'camera' ? '눌러서 화면 확인' : '화면 소스 확인 필요' };
}

export function tofBandStatus(data) {
  const view = tofSnapshot(data);
  if (view.state === 'ready') return view.simulated ? { state: 'simulated', word: '시뮬레이션 데이터', small: '눌러서 거리 맵 보기' }
    : { state: 'online', word: '온라인', small: '눌러서 거리 맵 보기' };
  if (view.state === 'unavailable') return { state: 'offline', word: '연결 안 됨', small: '센서 또는 서비스 사용 불가' };
  if (view.state === 'waiting') return { state: 'waiting', word: '데이터 대기 중', small: '서비스 응답함' };
  if (view.state === 'stale') return uncheckedBand('마지막 측정값이 오래됨');
  return { state: 'error', word: '읽기 실패', small: '눌러서 자세히 보기' };
}

/** Low-frequency presence checks only. No video pipeline or service-start requests. */
export function createSensorBandReader({ request, onValue, intervalMs = 10000, staleMs = 20000,
  now = () => performance.now(), setTimeout = globalThis.setTimeout, clearTimeout = globalThis.clearTimeout }) {
  let generation = 0, active = false, timer = null;
  const controllers = new Set(), expiry = new Map();
  let values = { camera: checkingBand(), tof: checkingBand() };
  const emit = (kind, value) => { values = { ...values, [kind]: value }; onValue(values); };
  const stop = () => {
    active = false; generation++; clearTimeout(timer);
    for (const timeout of expiry.values()) clearTimeout(timeout);
    expiry.clear(); for (const controller of controllers) controller.abort(); controllers.clear();
  };
  const readOne = async (kind, current) => {
    const controller = new AbortController(), started = now(); controllers.add(controller);
    let value;
    try {
      const result = await request(kind, controller.signal);
      if (!active || current !== generation) return;
      if (!result?.ok) throw Error('읽기 실패');
      const elapsed = Math.max(0, now() - started), data = result.data;
      value = kind === 'camera' ? (elapsed >= staleMs ? uncheckedBand('확인 결과가 오래됨') : cameraBandStatus(data))
        : tofBandStatus(finite(data?.age_ms) && data.age_ms >= 0 ? { ...data, age_ms: data.age_ms + elapsed } : data);
    } catch {
      if (!active || current !== generation) return;
      value = { state: 'error', word: '읽기 실패', small: '눌러서 자세히 보기' };
    } finally { controllers.delete(controller); }
    if (!active || current !== generation) return;
    clearTimeout(expiry.get(kind)); emit(kind, value);
    expiry.set(kind, setTimeout(() => {
      if (active && current === generation) emit(kind, uncheckedBand('상태가 오래됨, 확인 대기 중'));
    }, staleMs));
  };
  const read = async current => {
    await Promise.allSettled(['camera', 'tof'].map(kind => readOne(kind, current)));
    if (active && current === generation) timer = setTimeout(() => read(current), intervalMs);
  };
  return { start() {
    stop(); active = true; values = { camera: checkingBand(), tof: checkingBand() }; onValue(values); read(generation);
  }, stop };
}

export function SensorBandCells({ api, active }) {
  const visible = useVisible();
  const [values, setValues] = useState({ camera: checkingBand(), tof: checkingBand() });
  useEffect(() => {
    if (!active || !visible) { setValues({ camera: uncheckedBand(), tof: uncheckedBand() }); return; }
    const reader = createSensorBandReader({ request: (kind, signal) => api(`/api/${kind}`, undefined, 3500, signal), onValue: setValues });
    reader.start(); return () => reader.stop();
  }, [api, active, visible]);
  return ['camera', 'tof'].map(kind => html`<a key=${kind} href=${`#/${kind}`} class=${`band-sensor band-${kind}`} data-state=${values[kind].state}>
    <span class="label">${kind === 'camera' ? '카메라' : 'ToF'}</span>
    <span class="word">${values[kind].word}</span><span class="small">${values[kind].small}</span>
  </a>`);
}

const CAMERA_STATES = { loading: '연결 정보 읽는 중…', connecting: '카메라에 연결하는 중…', signaling: '시그널링 연결됨, 영상 소스 대기 중…',
  negotiating: '영상 연결 협상 중…', receiving: '영상 트랙 수신됨, 첫 프레임 대기 중…', playing: '재생 중', stopped: '미리보기 중지됨', hidden: '미리보기 일시 중지됨', error: '미리보기 실패',
  test: '테스트 소스는 재생 안 함', offline: '연결 안 됨', unknown: '소스 확인 필요' };

export function inlineCameraPolicy(info) {
  if (info?.service_state === 'offline') return { play: false, state: 'offline', message: '카메라 화면을 지금은 볼 수 없어요. 연결되면 여기에 미리보기가 표시돼요.' };
  if (info?.source === 'test') return { play: false, state: 'test', message: '현재 테스트 화면으로 설정되어 있어요. 실제 카메라 화면이 연결되면 여기에 표시돼요.' };
  if (info?.source !== 'camera' || info?.service_state !== 'online') return { play: false, state: 'unknown', message: '카메라 화면 소스가 아직 확인되지 않았어요. 카메라 페이지에서 확인해 보세요.' };
  return { play: true };
}

function useCameraSession({ api, video, active = true, inline = false }) {
  const camera = useRef(null);
  const [config, setConfig] = useState(null), [connection, setConnection] = useState({ state: 'loading' });
  const [wanted, setWanted] = useState(true), [attempt, setAttempt] = useState(0);
  const visible = useVisible();
  useEffect(() => {
    if (!active || !visible || !wanted) {
      camera.current?.stop(!active || !visible ? 'hidden' : 'stopped');
      setConnection({ state: !active || !visible ? 'hidden' : 'stopped' });
      return;
    }
    const abort = new AbortController(); let disposed = false, retry = null;
    const transport = new CameraLink({ video: video.current, onState: setConnection });
    camera.current = transport;
    setConnection({ state: 'loading' });
    setConfig(null);
    const read = async () => {
      let info;
      try {
        const result = await api('/api/camera', undefined, 3500, abort.signal);
        info = result?.ok ? result.data : { source: 'unknown', error: result?.error || '연결 정보를 읽지 못했어요' };
      } catch (error) { info = { source: 'unknown', error: error.name === 'AbortError' ? '연결 정보 읽기 시간 초과' : '연결 정보를 읽지 못했어요' }; }
      if (disposed) return;
      setConfig(info);
      if (inline) {
        const policy = inlineCameraPolicy(info);
        if (!policy.play) {
          setConnection({ state: policy.state, message: policy.message });
          retry = setTimeout(read, 10000);
          return;
        }
      }
      transport.start(info?.signaling_port ?? 8443);
    };
    read();
    return () => { disposed = true; clearTimeout(retry); abort.abort(); transport.stop(); if (camera.current === transport) camera.current = null; };
  }, [api, active, visible, wanted, attempt, inline]);
  return { config, connection, wanted, reconnect: () => { setWanted(true); setAttempt(n => n + 1); },
    stop: () => { camera.current?.stop(); setWanted(false); } };
}

function CameraScreen({ connection, video, compact = false }) {
  const screen = useRef(null), [ratio, setRatio] = useState(16 / 9);
  useEffect(() => {
    const measure = () => {
      const rect = screen.current?.getBoundingClientRect();
      if (rect?.width > 0 && rect?.height > 0) setRatio(old => Math.abs(old - rect.width / rect.height) < 0.001 ? old : rect.width / rect.height);
    };
    const observer = new ResizeObserver(measure);
    observer.observe(screen.current); measure();
    return () => observer.disconnect();
  }, []);
  const rotate = connection.metadata?.rotate || 0;
  const width = connection.width || connection.metadata?.width || 640;
  const height = connection.height || connection.metadata?.height || 480;
  const sideways = rotate === 90 || rotate === 270;
  return html`<div ref=${screen} class="camera-screen" data-playing=${connection.state === 'playing'}
    style=${compact ? null : { aspectRatio: sideways ? `${height} / ${width}` : `${width} / ${height}`,
      maxWidth: `min(100%, ${72 * (sideways ? height / width : width / height)}vh)` }}>
    <video class=${compact ? 'inline-camera-video' : 'camera-video'} ref=${video} muted playsInline autoPlay aria-label="덕 카메라 화면"
      style=${{ width: sideways ? `${100 / ratio}%` : '100%', height: sideways ? `${100 * ratio}%` : '100%', transform: `translate(-50%, -50%) rotate(${rotate}deg)` }}></video>
    ${connection.state !== 'playing' ? html`<div class="camera-placeholder">${connection.error || connection.message || CAMERA_STATES[connection.state] || '화면 대기 중'}</div>` : null}
  </div>`;
}

export function InlineCamera({ api, active = false }) {
  const card = useRef(null), video = useRef(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(entries => setInView(entries.some(entry => entry.isIntersecting)), { threshold: 0 });
    observer.observe(card.current);
    return () => observer.disconnect();
  }, []);
  const { config, connection, reconnect } = useCameraSession({ api, video, active: active && inView, inline: true });
  const source = cameraSource(config, connection.producer);
  return html`<section ref=${card} class="board pd-card inline-camera" aria-labelledby="inline-camera-title">
    <div class="inline-camera-head"><h3 id="inline-camera-title">카메라</h3>
      <span class="sensor-pill inline-camera-status" role="status" data-state=${connection.state}>${CAMERA_STATES[connection.state] || '화면 대기 중'}</span>
      <button class="btn-light inline-camera-retry" type="button" onClick=${reconnect} disabled=${['loading', 'connecting', 'signaling', 'negotiating', 'receiving'].includes(connection.state)}>다시 확인</button>
    </div>
    <${CameraScreen} connection=${connection} video=${video} compact />
    <div class="inline-camera-meta"><span class="inline-camera-source">${config ? source.label : '덕 앞쪽 화면'}</span><a href="#/camera">카메라 페이지 열기 ›</a></div>
  </section>`;
}

export function CameraPage({ api }) {
  const video = useRef(null);
  const { config, connection, wanted, reconnect, stop } = useCameraSession({ api, video });
  const source = cameraSource(config, connection.producer);
  return html`<section class="sensor-page camera-page" aria-labelledby="camera-title">
    <header class="sensor-heading"><div><h1 id="camera-title">카메라</h1><p>덕의 현재 영상 화면을 확인해요.</p></div>
      <span class="sensor-pill camera-status" role="status" data-state=${connection.state}>${CAMERA_STATES[connection.state] || connection.state}</span></header>
    <div class="board sensor-board camera-source"><strong>${source.label}</strong><p>${source.note}</p>
      ${config?.error ? html`<p class="sensor-note">${config.error}. 그래도 영상 서비스 연결을 시도해요.</p>` : null}</div>
    <div class="sensor-actions">
      <button type="button" class="camera-start sensor-primary" onClick=${reconnect} disabled=${wanted && connection.state !== 'error' && connection.state !== 'stopped'}>미리보기 시작</button>
      <button type="button" class="camera-stop" onClick=${stop} disabled=${!wanted}>미리보기 중지</button>
      <button type="button" class="camera-reconnect" onClick=${reconnect}>다시 연결</button>
    </div>
    <${CameraScreen} connection=${connection} video=${video} />
    <div class="board sensor-board sensor-metrics"><div><span>실제 화면</span><b class="camera-size">${connection.state === 'playing' ? `${connection.width} × ${connection.height}` : '—'}</b></div>
      <div><span>수신 상태</span><b class="camera-received">${connection.state === 'playing' ? `화면 업데이트 중${connection.frames != null ? ` · ${connection.frames}프레임` : ''}` : '유효한 화면 대기 중'}</b></div></div>
    ${connection.error ? html`<p class="sensor-error" role="alert">${connection.error}</p>` : null}
  </section>`;
}

const TOF_STATES = { loading: '연결 중', ready: '측정값 업데이트됨', waiting: '첫 프레임 대기 중', unavailable: '센서 사용 불가', error: '읽기 실패', stale: '측정값이 오래됨', hidden: '페이지가 숨겨져 읽기 일시 중지됨' };
const zoneLabel = (zone, index) => `${Math.floor(index / 8) + 1}행 ${index % 8 + 1}열: ${zone.kind === 'range' ? `${zone.mm} mm` : zone.kind === 'no_target' ? '대상 없음' : '무효'}; 원시 거리 ${zone.raw_mm} mm, 상태 ${zone.status}`;
export function TofPage({ api }) {
  const [value, setValue] = useState(emptyTof('loading', 'ToF 읽는 중…'));
  const [attempt, setAttempt] = useState(0), [selected, setSelected] = useState(null);
  const visible = useVisible();
  useEffect(() => {
    if (!visible) { setValue(emptyTof('hidden', '이 페이지로 돌아오면 자동으로 다시 읽어요.')); return; }
    const reader = createTofReader({ request: signal => api('/api/tof', undefined, 3500, signal), onValue: setValue });
    reader.start(); return () => reader.stop();
  }, [api, visible, attempt]);
  const ready = value.state === 'ready';
  const zones = ready ? value.zones : Array(64).fill(null);
  const selection = ready && selected != null ? value.zones[selected] : null;
  const range = Math.max(1, (value.farthest_mm || 0) - (value.nearest_mm || 0));
  return html`<section class="sensor-page tof-page" aria-labelledby="tof-title">
    <header class="sensor-heading"><div><h1 id="tof-title">ToF 거리</h1><p>8 × 8 구역별 거리이며 단위는 mm예요. 센서의 원래 행·열 순서대로 표시하며, 카메라 화면과는 맞춰져 있지 않아요.</p></div>
      <span class="sensor-pill tof-status" role="status" data-state=${value.state}>${TOF_STATES[value.state]}</span></header>
    <div class="board sensor-board tof-summary"><div><strong class="tof-sensor">${value.sensor || '센서 모델 확인 필요'}</strong>
      ${value.simulated ? html`<span class="sensor-pill tof-simulated">시뮬레이션 데이터</span>` : null}</div>
      <p class="tof-reason" role=${value.state === 'error' ? 'alert' : 'status'}>${value.reason || (ready ? '색은 이 프레임의 유효 거리 분포에 따라 표시해요. 가까울수록 진하고 멀수록 연해요.' : '센서 측정값을 기다리는 중이에요.')}</p></div>
    <div class="tof-content"><div class="board sensor-board tof-visual">
      <div class="tof-grid" aria-label="ToF 8 × 8 거리 구역" aria-busy=${!ready}>${zones.map((zone, i) => html`<button type="button" key=${i}
        class=${`tof-zone ${zone?.kind || 'empty'}`} data-zone=${i} data-kind=${zone?.kind || 'empty'} disabled=${!zone}
        title=${zone ? zoneLabel(zone, i) : '아직 유효한 측정값이 없어요'} aria-label=${zone ? zoneLabel(zone, i) : `${Math.floor(i / 8) + 1}행 ${i % 8 + 1}열: 측정값 없음`}
        aria-pressed=${selected === i && !!zone} onClick=${() => setSelected(i)}
        style=${zone?.kind === 'range' ? { backgroundColor: `hsl(205 70% ${42 + (zone.mm - value.nearest_mm) / range * 38}%)`, color: (zone.mm - value.nearest_mm) / range < .4 ? '#FFF' : '#081E31' } : null}>${zone?.kind === 'range' ? Math.round(zone.mm) : zone?.kind === 'no_target' ? '—' : zone ? '×' : '·'}</button>`)}</div>
      <div class="tof-legend"><span><i class="range"></i>유효 거리</span><span><i class="no_target"></i>대상 없음 —</span><span><i class="unusable"></i>무효 ×</span></div>
      <p class="tof-zone-detail" aria-live="polite">${selection ? zoneLabel(selection, selected) : '구역을 선택하면 mm 값과 원시 상태를 볼 수 있어요.'}</p>
    </div><div class="board sensor-board sensor-metrics tof-metrics">
      <div><span>유효 구역</span><b class="tof-valid">${ready ? `${value.valid_count} / 64` : '—'}</b></div>
      <div><span>가장 가까운 유효 거리</span><b class="tof-nearest">${ready && value.nearest_mm != null ? `${value.nearest_mm} mm` : '—'}</b></div>
      <div><span>가장 먼 유효 거리</span><b class="tof-farthest">${ready && value.farthest_mm != null ? `${value.farthest_mm} mm` : '—'}</b></div>
      <div><span>업데이트 시각</span><b class="tof-updated">${ready ? new Date(value.updatedAt).toLocaleTimeString() : '—'}</b></div>
      <div><span>센서 주파수</span><b>${ready && value.hz != null ? `${value.hz} Hz` : '—'}</b></div>
    </div></div>
    <div class="sensor-actions"><button type="button" class="tof-refresh" onClick=${() => setAttempt(n => n + 1)}>다시 읽기</button></div>
  </section>`;
}
