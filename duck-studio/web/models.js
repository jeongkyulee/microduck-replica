// 模型库只在服务端确认成功后更新；安装、选用和正在执行是三个不同状态。
import { html, useState, useEffect, useLayoutEffect, useRef } from './vendor/preact-htm.module.js';
import { ConfirmBox } from './confirm.js';

if (typeof document !== 'undefined' && !document.getElementById('models-css')) {
  const sheet = document.createElement('link');
  sheet.id = 'models-css';
  sheet.rel = 'stylesheet';
  sheet.href = new URL('./models.css', import.meta.url).href;
  document.head.appendChild(sheet);
}

const BUTTONS = [
  { button: 'a', label: 'A' }, { button: 'x', label: 'X' },
  { button: 'lb', label: 'LB' }, { button: 'rb', label: 'RB' },
  { button: 'dpad_down', label: '십자 아래' },
];
const SKILL_SLOTS = ['sitstand', 'ground_pick', 'kick_left', 'kick_right', 'roulade'];
const CAPTURE_ROLES = { south: 'a', west: 'x', lb: 'lb', rb: 'rb', dd: 'dpad_down' };
const taskLabel = (item) => item?.task_label || ({ walk: '걷기 / 유지', sitstand: '앉기 / 일어서기',
  ground_pick: '숙여 줍기', kick_left: '왼발 차기', kick_right: '오른발 차기', roulade: '앞구르기',
  stand: '단독 서기' }[item?.suggested_slot || item?.task]) || item?.task || '용도 확인 필요';
const keyLabel = (button) => BUTTONS.find(b => b.button === button)?.label || button;
const itemName = (view, id) => view?.items?.find(item => item.id === id)?.name || '';
const slotName = (view, slot) => view?.slots?.find(s => s.slot === slot)?.label || slot;
const actionLabel = (view, slot) => {
  const s = view?.slots?.find(s => s.slot === slot);
  const name = itemName(view, s?.model_id);
  return name ? `${s.label} · ${name}` : s?.label || slot || '할당 안 됨';
};

export function modelState(item) {
  const states = item.installed ? ['설치됨'] : ['파일 사용 불가'];
  if (item.slots?.length) states.push('현재 선택됨');
  if (item.running === true) states.push('실행 중');
  return states;
}

export function modelSlots(view, item) {
  // 只提供服务端确认兼容的用途，不把所有用途暴露给任意模型。
  const allowed = item.allowed_slots || (item.suggested_slot ? [item.suggested_slot] : []);
  return (view?.slots || []).filter(slot => allowed.includes(slot.slot));
}

export function bindingChoice(view, button, slot) {
  if (!BUTTONS.some(b => b.button === button) || !SKILL_SLOTS.includes(slot)) {
    return { valid: false, reason: '이 용도는 동작 버튼에 할당할 수 없어요. 걷기는 기존의 서기·걷기 조작을 쓰세요.' };
  }
  const target = view?.slots?.find(s => s.slot === slot);
  if (!target?.model_id || target.error) return { valid: false, reason: '먼저 이 동작에 사용할 수 있는 모델을 선택하세요.' };
  const current = view?.bindings?.find(b => b.button === button);
  const occupied = Boolean(current?.slot || current?.skill);
  const already = current?.slot === slot;
  const currentLabel = current?.slot ? actionLabel(view, current.slot) : current?.skill || '할당 안 됨';
  return { valid: true, already, conflict: occupied && !already,
    currentLabel, targetLabel: actionLabel(view, slot) };
}

export function operationAvailability(view) {
  const c = view?.capabilities || {};
  return { import: c.import === true, select: c.select === true,
    rename: c.rename === true, delete: c.delete === true,
    reason: c.reason || view?.error || '모델 관리 상태를 아직 읽지 못했어요. 새로고침한 뒤 다시 시도하세요.' };
}

export function captureKey(previous, live) {
  if (!previous || live?.state !== 'attached' || (live.last_ms != null && live.last_ms > 1500)) return null;
  const pressed = Object.keys(CAPTURE_ROLES).filter(role => live.buttons?.[role]);
  if (pressed.length !== 1 || previous[pressed[0]]) return null;
  return CAPTURE_ROLES[pressed[0]];
}

export function createModelReader(api) {
  let revision = 0;
  return {
    invalidate() { revision += 1; },
    async read() {
      const started = revision;
      try {
        const response = await api('/api/models');
        return started === revision ? response : null;
      } catch (error) {
        if (started === revision) throw error;
        return null;
      }
    },
  };
}

export function captureAllowed(view) {
  const rows = view?.bindings || [];
  const safeSkills = new Set(['', 'ground_pick', 'sit_toggle', 'kick_left', 'kick_right', 'roulade']);
  // 旁路监听不拦截 padd 的原动作；stand_test 可在卸力时直接上力起身。
  return rows.length === BUTTONS.length && BUTTONS.every(({ button }) => {
    const matches = rows.filter(row => row.button === button);
    return matches.length === 1 && !matches[0].error && safeSkills.has(matches[0].skill);
  });
}

function ModelItem({ item, view, cap, busy, onOp, onConfirm, onBind }) {
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(item.name || '');
  const allowed = modelSlots(view, item);
  const [chosen, setChosen] = useState(allowed[0]?.slot || '');
  useEffect(() => { if (!renaming) setName(item.name || ''); }, [item.name, renaming]);
  const selectedSlot = allowed.find(s => s.slot === chosen) || allowed[0];
  const selected = (item.slots || []).map(slot => slotName(view, slot));
  const bound = (item.buttons || []).map(b => keyLabel(typeof b === 'string' ? b : b.button));
  const bindable = (item.slots || []).filter(slot => SKILL_SLOTS.includes(slot));
  const current = selectedSlot?.model_id === item.id;
  const removeReason = item.reason || (item.slots?.length ? '아직 사용 중이에요. 먼저 모델을 바꾸거나 내장 모델로 되돌린 뒤 삭제하세요.' : '지금은 삭제할 수 없어요.');
  return html`<article class="models-item" data-model-id=${item.id} data-model-name=${item.name} aria-label=${`모델 ${item.name}`}>
    <div class="models-item-head">
      <div class="models-item-title"><h3 data-model-title>${item.name}</h3><span class="models-source">${item.source === 'builtin' ? '기본 내장' : '직접 가져옴'}</span></div>
      <div class="models-tags">${modelState(item).map(state => html`<span class=${`models-tag ${state === '실행 중' ? 'running' : state === '현재 선택됨' ? 'selected' : ''}`}>${state}</span>`)}</div>
    </div>
    <p class="models-purpose">용도: ${taskLabel(item)}</p>
    ${selected.length ? html`<p class="models-note">현재 용도: ${selected.join(', ')}${bound.length ? ` · 게임패드 버튼: ${bound.join(', ')}` : ''}</p>` : null}
    ${renaming ? html`<form class="models-rename" onSubmit=${async e => {
      e.preventDefault();
      if (await onOp({ op: 'rename', id: item.id, name: name.trim() }, '이름을 저장했어요')) setRenaming(false);
    }}>
      <label>표시 이름<input type="text" value=${name} maxLength="80" aria-label=${`모델 이름 ${item.name}`} onInput=${e => setName(e.target.value)} disabled=${busy} /></label>
      <button class="models-btn primary" type="submit" disabled=${busy || !cap.rename || !name.trim()}>이름 저장</button>
      <button class="models-btn" type="button" disabled=${busy} onClick=${() => setRenaming(false)}>이름 변경 취소</button>
    </form>` : null}
    <div class="models-item-actions">
      ${allowed.length > 1 ? html`<label class="models-slot-choice">사용할 용도<select value=${selectedSlot?.slot} aria-label=${`용도 ${item.name}`} onChange=${e => setChosen(e.target.value)} disabled=${busy || !cap.select}>
        ${allowed.map(s => html`<option value=${s.slot}>${s.label}</option>`)}
      </select></label>` : null}
      <button class=${`models-btn ${current ? '' : 'primary'}`} type="button" data-model-action="select" aria-label=${`${item.name} 사용`}
        disabled=${busy || !cap.select || !item.installed || !selectedSlot || current}
        title=${!cap.select ? cap.reason : current ? '이 용도에는 이미 이 모델이 선택돼 있어요' : !selectedSlot ? '호환되는 용도가 없어요' : `${selectedSlot.label} 용도로 사용`}
        onClick=${() => onOp({ op: 'select', id: item.id, slot: selectedSlot.slot }, `‘${item.name}’ 모델을 선택했어요. 동작이 자동으로 시작되지는 않아요`)}>${current ? '선택됨' : '이 모델 사용'}</button>
      <button class="models-btn" type="button" aria-label=${`${item.name} 이름 변경`} disabled=${busy || !cap.rename} onClick=${() => setRenaming(!renaming)}>이름 변경</button>
      ${bindable.length ? html`<button class="models-btn" type="button" data-model-action="bind" aria-label=${`${item.name} 버튼 설정`} disabled=${busy || !cap.select}
        onClick=${() => onBind(bindable[0])}>버튼 설정</button>` : null}
      ${item.source !== 'builtin' ? html`<button class="models-btn danger" type="button" data-model-action="delete" aria-label=${`${item.name} 삭제`}
        disabled=${busy || !cap.delete || !item.can_delete} title=${!item.can_delete ? removeReason : !cap.delete ? cap.reason : undefined}
        onClick=${() => onConfirm({ title: `‘${item.name}’ 모델을 삭제할까요?`, lines: ['삭제한 뒤 다시 쓰려면 모델 패키지를 다시 가져와야 해요.'],
          label: '삭제 확인', args: { op: 'delete', id: item.id }, success: '모델을 삭제했어요' })}>삭제</button>` : null}
    </div>
    ${item.source !== 'builtin' && !item.can_delete ? html`<p class="models-note">삭제할 수 없음: ${removeReason}</p>` : null}
    ${!item.installed && item.reason ? html`<p class="models-error">${item.reason}</p>` : null}
    <details class="models-details"><summary>모델 상세 정보</summary><dl>
      <dt>용도</dt><dd>${taskLabel(item)}</dd>
      <dt>파일 지문</dt><dd>${item.sha12 || item.sha256 || '제공되지 않음'}</dd>
      ${item.path ? html`<dt>파일 위치</dt><dd>${item.path}</dd>` : null}
      ${item.rounds != null ? html`<dt>학습 반복 수</dt><dd>${item.rounds}</dd>` : null}
      ${item.commit ? html`<dt>학습 버전</dt><dd>${item.commit}</dd>` : null}
      <dt>ID</dt><dd>${item.id}</dd>
    </dl></details>
  </article>`;
}

function BindingRow({ binding, view, busy, cap, preset, onBind, onOp }) {
  const candidates = (view.slots || []).filter(s => SKILL_SLOTS.includes(s.slot) && s.model_id && !s.error);
  const [slot, setSlot] = useState(binding?.slot || '');
  const button = binding.button;
  useEffect(() => { setSlot(binding.slot || ''); }, [binding.slot]);
  useEffect(() => { if (preset?.slot) setSlot(preset.slot); }, [preset?.tick]);
  const choice = bindingChoice(view, button, slot);
  const current = binding.slot ? actionLabel(view, binding.slot) : binding.skill || '할당 안 됨';
  return html`<div class="models-binding" data-button=${button}>
    <div class="models-binding-current"><kbd>${keyLabel(button)}</kbd><span>${current}</span></div>
    <div class="models-binding-controls">
      <select value=${slot} aria-label=${`${keyLabel(button)} 할당 동작`} disabled=${busy || !cap.select} onChange=${e => setSlot(e.target.value)}>
        <option value="">동작 선택…</option>${candidates.map(s => html`<option value=${s.slot}>${actionLabel(view, s.slot)}</option>`)}
      </select>
      <button class="models-btn" type="button" data-model-action="bind" aria-label=${`${keyLabel(button)} 버튼 설정`} disabled=${busy || !cap.select || !choice.valid || choice.already}
        onClick=${() => onBind(button, slot)}>${choice.already ? '할당됨' : '할당'}</button>
      <button class="models-btn" type="button" aria-label=${`${keyLabel(button)} 할당 해제`} disabled=${busy || !cap.select || !(binding.slot || binding.skill)}
        onClick=${() => onOp({ op: 'unbind', button }, `${keyLabel(button)} 할당을 해제했어요`)}>할당 해제</button>
    </div>
  </div>`;
}

export function ModelsPage({ api, csrf, link, live }) {
  const [view, setView] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState('');
  const [message, setMessage] = useState(null);
  const [file, setFile] = useState(null);
  const [name, setName] = useState('');
  const [upload, setUpload] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [preset, setPreset] = useState(null);
  const [capture, setCapture] = useState(null);
  const [captureNote, setCaptureNote] = useState('');
  const [seconds, setSeconds] = useState(20);
  const [stableBindings, setStableBindings] = useState('');
  const mounted = useRef(true);
  const working = useRef(false);
  const refreshing = useRef(false);
  const fileInput = useRef(null);
  const request = useRef(null);
  const reader = useRef(null);
  if (!reader.current) reader.current = createModelReader(api);
  const confirmArea = useRef(null);
  const bindingsArea = useRef(null);

  const load = async (quiet = false) => {
    if (refreshing.current || working.current) return;
    refreshing.current = true;
    if (!quiet) setLoading(true);
    try {
      const r = await reader.current.read();
      if (!r) return;
      if (!r.ok || !r.data) throw new Error(r.error || (r.status === 401 ? '로그인이 만료됐어요. 다시 로그인하세요.' : '모델 관리 상태를 읽을 수 없어요.'));
      if (mounted.current) { setView(r.data); setLoadError(''); }
    } catch (e) {
      if (mounted.current) setLoadError(e.name === 'AbortError' ? '모델 목록을 읽는 데 시간이 초과됐어요. 새로고침한 뒤 다시 시도하세요.' : e.message || '연결에 실패했어요. 새로고침한 뒤 다시 시도하세요.');
    } finally {
      refreshing.current = false;
      if (mounted.current) setLoading(false);
    }
  };
  useEffect(() => {
    mounted.current = true;
    load();
    const timer = setInterval(() => { if (document.visibilityState !== 'hidden') load(true); }, 5000);
    return () => { mounted.current = false; clearInterval(timer); request.current?.abort(); };
  }, []);
  useEffect(() => {
    if (confirm) { confirmArea.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
  }, [confirm]);

  const captureFingerprint = JSON.stringify((view?.bindings || []).map(({ button, skill, error }) => [button, skill, error]));
  const safeCapture = captureAllowed(view);
  useEffect(() => {
    if (!safeCapture) { setStableBindings(''); return undefined; }
    // padd 每秒重读一次绑定，给已写入但尚未应用的旧特殊动作留出更新时间。
    const timer = setTimeout(() => setStableBindings(captureFingerprint), 2000);
    return () => clearTimeout(timer);
  }, [captureFingerprint, safeCapture]);
  const rawCap = { ...operationAvailability(view), capture: safeCapture && stableBindings === captureFingerprint };
  const cap = loadError ? { ...rawCap, import: false, select: false, rename: false, delete: false, reason: loadError } : rawCap;
  const busy = Boolean(pending) || Boolean(capture);
  const onOp = async (args, success) => {
    if (working.current) return false;
    setCapture(null);
    reader.current.invalidate();
    working.current = true;
    setPending('저장하고 확인하는 중…');
    setMessage(null);
    try {
      const r = await api('/api/models/op', args, 60000);
      if (!r.ok || !r.data) throw new Error(r.error || '작업이 완료되지 않았어요. 새로고침해서 현재 상태를 확인하세요.');
      if (mounted.current) { setView(r.data); setLoadError(''); setMessage({ kind: 'ok', text: success }); }
      return true;
    } catch (e) {
      if (mounted.current) setMessage({ kind: 'bad', text: e.name === 'AbortError' ? '작업 결과 확인 시간이 초과됐어요. 새로고침해서 현재 상태를 확인하세요.' : e.message || '연결에 실패했어요. 새로고침해서 현재 상태를 확인하세요.' });
      return false;
    } finally {
      working.current = false;
      if (mounted.current) { setPending(''); setConfirm(null); }
    }
  };

  const doImport = async (e) => {
    e.preventDefault();
    if (working.current || !cap.import || !file) return;
    setMessage(null);
    if (!/\.(zip|tar\.gz|tgz)$/i.test(file.name)) {
      setMessage({ kind: 'bad', text: 'ZIP 또는 tar.gz 모델 패키지를 선택하세요. ONNX 파일만으로는 배포 설명이 없으니 먼저 패키지로 묶어 주세요.' });
      return;
    }
    working.current = true;
    reader.current.invalidate();
    setPending('모델 패키지 업로드 중…');
    setUpload(0);
    try {
      const response = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        request.current = xhr;
        const query = new URLSearchParams({ filename: file.name });
        if (name.trim()) query.set('name', name.trim());
        xhr.open('POST', `/api/models/import?${query}`);
        xhr.withCredentials = true;
        xhr.setRequestHeader('Content-Type', 'application/octet-stream');
        xhr.setRequestHeader('X-CSRF', csrf || '');
        xhr.timeout = 180000;
        xhr.upload.onprogress = event => {
          if (!mounted.current) return;
          const percent = event.lengthComputable ? Math.round(event.loaded / event.total * 100) : null;
          setUpload(percent);
          setPending(percent === 100 ? '업로드 완료, 검증하고 설치하는 중…' : '모델 패키지 업로드 중…');
        };
        xhr.upload.onload = () => { if (mounted.current) { setUpload(100); setPending('업로드 완료, 검증하고 설치하는 중…'); } };
        xhr.onload = () => {
          try { resolve({ status: xhr.status, ...JSON.parse(xhr.responseText) }); }
          catch { reject(new Error('서버가 올바른 결과를 돌려주지 않았어요. 새로고침해서 설치됐는지 확인하세요.')); }
        };
        xhr.onerror = () => reject(new Error('업로드 연결이 끊겼어요. 새로고침해서 설치됐는지 확인한 뒤 다시 시도하세요.'));
        xhr.ontimeout = () => reject(new Error('업로드 또는 검증 시간이 초과됐어요. 새로고침해서 설치됐는지 확인한 뒤 다시 시도하세요.'));
        xhr.onabort = () => reject(new Error('업로드를 취소했어요.'));
        xhr.send(file);
      });
      if (!response.ok || !response.data) throw new Error(response.error || '모델이 설치되지 않았어요. 다시 시도하세요.');
      if (mounted.current) {
        setView(response.data); setLoadError(''); setFile(null); setName('');
        if (fileInput.current) fileInput.current.value = '';
        setMessage({ kind: 'ok', text: '모델을 설치했어요. ‘이 모델 사용’을 눌러야 현재 선택이 바뀌고, 가져오기만으로는 동작이 자동으로 시작되지 않아요.' });
      }
    } catch (err) {
      if (mounted.current) setMessage({ kind: 'bad', text: err.message || '모델이 설치되지 않았어요.' });
    } finally {
      working.current = false; request.current = null;
      if (mounted.current) { setPending(''); setUpload(null); }
    }
  };

  const bind = (button, slot) => {
    const choice = bindingChoice(view, button, slot);
    if (!choice.valid) { setMessage({ kind: 'bad', text: choice.reason }); return; }
    if (choice.already) return;
    if (choice.conflict) {
      setConfirm({ title: `${keyLabel(button)}에 이미 동작이 할당돼 있어요`,
        lines: [`현재: ${choice.currentLabel}`, `변경: ${choice.targetLabel}`, '바꾸면 원래 동작은 이 버튼으로 실행되지 않아요.'],
        label: '할당 바꾸기', args: { op: 'bind', button, slot, replace: true }, success: `${keyLabel(button)} 할당을 변경했어요` });
    } else onOp({ op: 'bind', button, slot }, `${keyLabel(button)} → ‘${choice.targetLabel}’ 할당 완료`);
  };
  const jumpBind = slot => {
    if (!cap.select || !live || !link) {
      setMessage({ kind: 'bad', text: cap.reason || '먼저 덕을 연결하고 토크 해제됐는지 확인하세요.' });
      return;
    }
    setPreset({ slot, tick: Date.now() });
    bindingsArea.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
    if (!cap.capture) {
      setMessage({ kind: 'warn', text: safeCapture ? '게임패드 설정을 확인하는 중이에요. 잠시 후 ‘버튼 설정’을 다시 누르거나 아래 드롭다운을 바로 쓰세요.' : '특수 동작이 할당돼 있거나 버튼 설정이 완전하지 않아요. 아래 드롭다운으로 버튼을 할당하세요.' });
      bindingsArea.current?.querySelector('select')?.focus({ preventScroll: true });
      return;
    }
    setCapture({ slot, started: Date.now() });
    setCaptureNote('게임패드 입력을 기다리는 중… 먼저 모든 버튼에서 손을 뗀 뒤 동작 버튼 하나를 누르세요.');
    setSeconds(20);
    bindingsArea.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
  };
  // 捕获提示可见时监听就必须就绪，避免首个按键落在绘制与普通 effect 之间。
  useLayoutEffect(() => {
    if (!capture || !link) return undefined;
    let previous = null;
    let released = false;
    let done = false;
    const cancel = text => {
      if (done) return;
      done = true;
      setCapture(null);
      if (text) setMessage({ kind: 'bad', text });
    };
    const visible = () => { if (document.visibilityState !== 'visible') cancel('버튼 캡처를 취소했어요: 페이지가 백그라운드로 전환됐어요.'); };
    const watch = () => {
      if (!done && document.visibilityState === 'visible' && link.status === 'open') link.cmd('pad.op', { op: 'watch' }, 3000);
    };
    // 只借用快照频率与旁路订阅；不接管遥控，也不发送任何动作键或运动命令。
    link.setPadCapture(true);
    watch();
    const off = link.on(message => {
      if (done) return;
      if (message.t === '_status' && message.status !== 'open') { cancel('버튼 캡처를 취소했어요: 덕과의 연결이 끊겼어요.'); return; }
      if (message.t === 'state' && (message.estop?.state !== 'confirmed' || message.robotd_ok === false)) {
        cancel('버튼 캡처를 취소했어요: 먼저 덕이 토크 해제됐는지 확인하세요.'); return;
      }
      if (message.t !== 'pad') return;
      const input = message.live;
      if (input?.state !== 'attached') {
        previous = null; released = false;
        setCaptureNote('실제 게임패드를 아직 읽지 못했어요. 게임패드를 연결한 뒤 버튼을 누르거나, 취소하고 아래 드롭다운을 쓰세요.');
        return;
      }
      const buttons = input.buttons || {};
      if (!released) {
        previous = { ...buttons };
        released = !Object.values(buttons).some(Boolean);
        setCaptureNote(released ? '이제 A, X, LB, RB 또는 십자 아래를 누르고, 잠깐 있다가 떼세요.' : '먼저 게임패드의 모든 버튼에서 손을 떼세요.');
        return;
      }
      const key = captureKey(previous, input);
      previous = { ...buttons };
      if (key) {
        done = true;
        setCapture(null);
        link.setPadCapture(false);
        bind(key, capture.slot);
      }
    });
    const timer = setInterval(() => {
      const left = Math.max(0, 20 - Math.floor((Date.now() - capture.started) / 1000));
      setSeconds(left);
      if (!left) cancel('버튼 입력 대기 시간이 초과됐어요. ‘버튼 설정’을 다시 누르거나 아래 드롭다운을 쓰세요.');
    }, 250);
    const watchTimer = setInterval(watch, 2000);
    document.addEventListener('visibilitychange', visible);
    return () => { done = true; off(); clearInterval(timer); clearInterval(watchTimer); document.removeEventListener('visibilitychange', visible); link.setPadCapture(false); };
  }, [capture?.started]);
  useEffect(() => {
    if (capture && (!cap.select || !cap.capture || !live)) {
      setCapture(null);
      setMessage({ kind: 'bad', text: '버튼 캡처를 취소했어요: 연결을 유지하고 덕이 토크 해제됐는지 확인하세요.' });
    }
  }, [cap.select, cap.capture, live]);
  const items = view?.items || [];
  const groups = [['imported', '직접 가져옴'], ['builtin', '기본 내장']];

  return html`<section class="models-page" aria-label="모델 관리" aria-busy=${busy || loading} data-capture-ready=${cap.capture ? 'true' : 'false'}>
    <header class="models-heading"><div><h1>모델 관리</h1><p>학습한 모델을 덕에 설치하고, 용도와 게임패드 버튼을 선택하세요.</p></div>
      <button class="models-btn" type="button" aria-label="모델 목록 새로고침" disabled=${busy || loading} onClick=${() => load()}>${loading ? '읽는 중…' : '새로고침'}</button>
    </header>
    ${loadError || view?.error ? html`<div class="models-notice bad" role="alert">${loadError || view.error}</div>` : null}
    ${view && !cap.select && cap.reason !== (loadError || view.error) ? html`<div class="models-notice warn" role="status">${cap.reason}</div>` : null}
    ${message ? html`<div class=${`models-notice ${message.kind}`} role=${message.kind === 'bad' ? 'alert' : 'status'}>${message.text}</div>` : null}
    ${busy ? html`<div class="models-notice progress" role="status">${pending}${upload != null && upload < 100 ? ` ${upload}%` : ''}
      ${upload != null ? html`<progress max="100" value=${upload} aria-label="모델 업로드 진행률"></progress>` : null}</div>` : null}
    <div ref=${confirmArea}>${confirm ? html`<${ConfirmBox} lines=${[confirm.title, ...confirm.lines]} confirmLabel=${confirm.label} cancelLabel="취소"
      busy=${busy} onCancel=${() => setConfirm(null)} onConfirm=${() => onOp(confirm.args, confirm.success)} cls="models-confirm" />` : null}</div>

    <section class="board models-panel" aria-label="모델 가져오기">
      <h2>모델 가져오기</h2><p class="models-note">컴퓨터에 있는 ZIP 또는 tar.gz 모델 패키지를 선택하세요. 설치해도 내장 모델은 그대로 남아 언제든 되돌릴 수 있어요.</p>
      <form class="models-import" onSubmit=${doImport}>
        <label class="models-file-field">모델 패키지<input ref=${fileInput} type="file" accept=".zip,.tar.gz,.tgz" aria-label="모델 패키지 가져오기" disabled=${busy || !cap.import}
          onChange=${e => { setFile(e.target.files[0] || null); setMessage(null); }} /></label>
        <label>표시 이름 (선택 사항)<input type="text" value=${name} maxLength="80" placeholder="비워 두면 패키지 안의 이름 사용" aria-label="모델 이름" disabled=${busy || !cap.import}
          onInput=${e => setName(e.target.value)} /></label>
        <button class="models-btn primary" type="submit" aria-label="모델 가져오기" disabled=${busy || !cap.import || !file}>모델 가져오기</button>
      </form>
      ${view && !cap.import ? html`<p class="models-note models-warning">지금은 가져올 수 없음: ${view.capabilities?.import_reason || cap.reason}</p>` : null}
      <details class="models-details"><summary>모델 패키지에 어떤 파일이 필요한가요?</summary><p>같은 배포에서 내보낸 policy.onnx, manifest.json, deployment-contract.json을 함께 묶으세요. deployment-execution.json이 있으면 같이 넣으세요. 가져올 때 용도와 호환성을 검사해요.</p></details>
    </section>

    ${!view && loading ? html`<div class="board models-panel models-note">모델 라이브러리 읽는 중…</div>` : null}
    ${view ? groups.map(([source, label]) => {
      const group = items.filter(item => item.source === source);
      return html`<section class="board models-panel" aria-label=${label}>
        <div class="models-section-head"><h2>${label}</h2><span class="models-count">${group.length}개</span></div>
        ${group.length ? html`<div class="models-list">${group.map(item => html`<${ModelItem} key=${item.id} item=${item} view=${view} cap=${cap} busy=${busy}
          onOp=${onOp} onConfirm=${setConfirm} onBind=${jumpBind} />`)}</div>` : html`<p class="models-note">${source === 'imported' ? '아직 직접 가져온 모델이 없어요. 위에서 모델 패키지를 선택하세요.' : '내장 모델을 아직 읽지 못했어요.'}</p>`}
      </section>`;
    }) : null}

    ${view ? html`<section class="board models-panel" aria-label="현재 용도" data-model-slots>
      <h2>현재 용도</h2><p class="models-note">‘현재 선택됨’은 이 용도에 준비해 둔 모델이에요. 동작을 실행할 때만 ‘실행 중’이 표시돼요. 모델을 바꿔도 토크가 자동으로 켜지지 않아요.</p>
      <div class="models-slot-list">${(view.slots || []).map(slot => html`<div class="models-slot" data-slot=${slot.slot}>
        <div><strong>${slot.label}</strong><p class="models-note">${itemName(view, slot.model_id) || (slot.path ? '현재 모델이 라이브러리에 없어요' : '설치 안 됨')}${slot.error ? html`<br /><span class="models-error">${slot.error}</span>` : null}</p></div>
        <button class="models-btn" type="button" data-model-action="restore" aria-label=${`${slot.label} 내장 모델로 되돌리기`} disabled=${busy || !cap.select || !slot.default_id || slot.is_default || slot.default_id === slot.model_id}
          title=${!cap.select ? cap.reason : !slot.default_id ? '이 용도의 기본 설정이 저장돼 있지 않아요' : slot.is_default ? '이미 기본 설정을 쓰고 있어요' : undefined}
          onClick=${() => setConfirm({ title: slot.default_disabled ? `‘${slot.label}’ 용도를 기본 비활성 상태로 되돌릴까요?` : `‘${slot.label}’ 용도를 내장 모델로 되돌릴까요?`,
            lines: [slot.default_disabled ? '이 용도는 원래 모델을 로드하지 않았어요. 되돌리면 이 용도가 비활성화되고, 직접 가져온 모델은 라이브러리에 남아요.' : '직접 가져온 모델은 라이브러리에 남고, 게임패드 버튼 할당은 현재 설정 그대로예요.'],
            label: slot.default_disabled ? '기본 비활성으로 되돌리기' : '내장 모델로 되돌리기', args: { op: 'restore', slot: slot.slot },
            success: `${slot.label}: ${slot.default_disabled ? '기본 비활성 상태' : '내장 모델'}로 되돌렸어요` })}>${slot.default_disabled ? '기본 비활성으로 되돌리기' : '내장으로 되돌리기'}</button>
      </div>`)}</div>
    </section>` : null}

    ${view ? html`<section ref=${bindingsArea} class="board models-panel models-bindings" aria-label="게임패드 버튼" id="models-bindings">
      <div class="models-section-head"><h2>게임패드 버튼</h2><button class="models-btn" type="button" aria-label="기본 버튼으로 되돌리기" disabled=${busy || !cap.select}
        onClick=${() => setConfirm({ title: '이 다섯 버튼을 기본 할당으로 되돌릴까요?', lines: ['A, X, LB, RB, 십자 아래가 메인 프로그램의 기본 동작으로 돌아가요. 현재 선택한 모델은 바뀌지 않아요.'],
          label: '기본 버튼으로 되돌리기', args: { op: 'reset_bindings' }, success: '버튼을 기본 할당으로 되돌렸어요' })}>기본 버튼으로 되돌리기</button></div>
      <p class="models-note">먼저 동작에 쓸 모델을 선택한 뒤 버튼을 고르세요. 할당은 그 동작에 현재 선택된 모델을 따라가요. 걷기는 기존의 서기·걷기 조작을 써요.</p>
      ${capture ? html`<div class="models-capture" role="status" aria-label="게임패드 버튼 입력 대기 중"><strong>‘${slotName(view, capture.slot)}’ 버튼 설정 · ${seconds}초</strong>
        <p>${captureNote}</p><button class="models-btn" type="button" aria-label="버튼 캡처 취소" onClick=${() => setCapture(null)}>버튼 캡처 취소</button></div>` : null}
      ${preset ? html`<p class="models-bind-hint" role="status">‘${slotName(view, preset.slot)}’ 선택됨. 아래에서 버튼을 하나 골라 ‘할당’을 누르세요.</p>` : null}
      ${BUTTONS.map(button => html`<${BindingRow} key=${button.button} binding=${{ ...button, ...(view.bindings || []).find(b => b.button === button.button) }}
        view=${view} busy=${busy} cap=${cap} preset=${preset} onBind=${bind} onOp=${onOp} />`)}
    </section>` : null}
  </section>`;
}
