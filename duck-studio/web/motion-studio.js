import { html, useEffect, useRef, useState } from './vendor/preact-htm.module.js';
import { createMotionHeartbeat, isBackgroundMusic, motionTime } from './motion-heartbeat.js';
import { musicMotionLabel } from './audio-ui-state.js';

if (typeof document !== 'undefined' && !document.getElementById('motion-studio-css')) {
  const sheet = document.createElement('link');
  sheet.id = 'motion-studio-css'; sheet.rel = 'stylesheet';
  sheet.href = new URL('./motion-studio.css', import.meta.url).href;
  document.head.appendChild(sheet);
}

const LABELS = { idle: '시작 대기', recording: '녹화 중', record_paused: '녹화 일시정지됨', draft: '저장 대기',
  playing: '재생 중', play_paused: '재생 일시정지됨', idle_motion: '아이들 모션 중' };
const START = { record_start: 'recording', play: 'playing', idle_start: 'idle_motion' };
const RUNNING = new Set(['recording', 'record_paused', 'playing', 'play_paused', 'idle_motion']);

export function MotionStudio({ pad, link, activity }) {
  const motion = pad?.motion_studio;
  const [active, setActive] = useState(activity.active);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(null);
  const [name, setName] = useState('');
  const [selected, setSelected] = useState('');
  const [loops, setLoops] = useState(1);
  const [editing, setEditing] = useState(null);
  const [rename, setRename] = useState('');
  const [deleting, setDeleting] = useState(null);
  const focused = useRef(true), alive = useRef(false), epoch = useRef(0), busy = useRef(false);
  const expectedStop = useRef(false), lease = useRef(null);
  const currentMotion = useRef(motion), backgroundStart = useRef(false);
  currentMotion.current = motion;
  const state = motion?.state || 'idle';
  const owned = !!motion?.owner?.mine;
  const other = !!motion?.owner && !owned;
  const running = RUNNING.has(state);
  const recording = state === 'recording' || state === 'record_paused';
  const playing = state === 'playing' || state === 'play_paused';
  const clips = motion?.recordings || [];
  const chosen = clips.find(clip => clip.id === selected);
  const ready = active && link.status === 'open' && !pending && !other;

  useEffect(() => {
    alive.current = true;
    lease.current = createMotionHeartbeat({
      send: args => link.cmd('pad.op', args, 800),
      isActive: () => activity.active && focused.current,
      isConnected: () => link.status === 'open',
      onError: reason => { if (alive.current && !expectedStop.current) setError(reason); },
    });
    const interrupt = reason => {
      if (reason === 'inactive' && (backgroundStart.current ||
          (currentMotion.current?.owner?.mine && isBackgroundMusic(currentMotion.current)))) {
        lease.current?.interrupt(reason);
        return;
      }
      epoch.current += 1; busy.current = false; setPending(null);
      backgroundStart.current = false;
      lease.current?.interrupt(reason);
    };
    const offActivity = activity.subscribe(({ active: value }) => {
      setActive(value); if (!value) interrupt('inactive');
    });
    const offLink = link.on(message => { if (message.t === '_status' && message.status !== 'open') interrupt('disconnect'); });
    const blur = () => { focused.current = false; interrupt('inactive'); };
    const focus = () => { focused.current = true; };
    window.addEventListener('blur', blur); window.addEventListener('focus', focus);
    return () => {
      alive.current = false; epoch.current += 1;
      offActivity(); offLink(); window.removeEventListener('blur', blur); window.removeEventListener('focus', focus);
      lease.current?.dispose(); lease.current = null;
    };
  }, [link, activity]);

  useEffect(() => { lease.current?.sync(motion); }, [motion?.session_id, state, owned, motion?.idle_kind]);
  useEffect(() => {
    if (!clips.some(clip => clip.id === selected)) setSelected(clips[0]?.id || '');
  }, [clips, selected]);

  const command = async (action, params = {}) => {
    if (busy.current && action !== 'stop') return null;
    if (!activity.active || !focused.current || link.status !== 'open') { setError('원격 조종 영역으로 돌아와 연결을 복구한 뒤 조작하세요'); return null; }
    const mine = ++epoch.current;
    const startingBackground = action === 'idle_start' && params.kind === 'music' && !recording;
    backgroundStart.current = startingBackground;
    busy.current = true; setPending(action); setError(null);
    const ending = action === 'stop' || action === 'record_finish' || (action === 'idle_stop' && !recording);
    if (ending) expectedStop.current = true;
    else if (START[action]) expectedStop.current = false;
    try {
      const request = { op: 'motion', action,
        ...(motion?.session_id && RUNNING.has(state) ? { session_id: motion.session_id } : {}), ...params };
      const result = await link.cmd('pad.op', request, 8000);
      if (!alive.current || epoch.current !== mine ||
          (!startingBackground && (!activity.active || !focused.current))) {
        if (START[action] && result?.ok && result.data?.session_id) {
          void link.cmd('pad.op', { op: 'motion', action: 'stop', session_id: result.data.session_id }, 1000);
        }
        return null;
      }
      if (!result?.ok) { if (ending) expectedStop.current = false; setError(result?.reason || result?.error || '작업이 완료되지 않았어요'); return result; }
      if (ending) lease.current?.sync(null);
      if (START[action] && result.data?.session_id) {
        lease.current?.sync({ state: action === 'idle_start' && recording ? state : START[action],
          idle_kind: action === 'idle_start' ? params.kind || 'lively' : null,
          session_id: result.data.session_id, owner: { mine: true } });
      }
      if (action === 'save') setName('');
      if (action === 'rename') setEditing(null);
      if (action === 'delete') setDeleting(null);
      return result;
    } catch (err) {
      if (alive.current && mine === epoch.current) setError(err?.message || '작업 중 연결이 끊겼어요');
      return null;
    } finally {
      if (alive.current && mine === epoch.current) {
        busy.current = false; backgroundStart.current = false; setPending(null);
      }
    }
  };
  const button = (action, label, enabled = true, params = {}, className = 'btn-light') => html`
    <button type="button" class=${className} data-motion=${action} data-motion-kind=${params.kind || null} disabled=${!ready || !enabled}
      onClick=${() => command(action, params)}>${pending === action ? '처리 중…' : label}</button>`;
  const idleCanStart = !running || state === 'recording';
  const hasDraft = state === 'draft' && !!motion?.draft;
  const max = recording ? 60 : Math.max(0.1, motion?.duration_s || 0.1);
  const progress = Math.max(0, Math.min(max, motion?.elapsed_s || 0));

  return html`<section id="motion-studio" class="pd-motion" data-state=${state} data-loop=${motion?.loop || 0} aria-label="동작 녹화 및 재생">
    <div class="motion-heading"><h4>동작 녹화 및 재생</h4>
      <span class=${`motion-state ${state === 'recording' ? 'is-recording' : ''}`} role="status">${musicMotionLabel(motion) || LABELS[state] || '상태 확인 중'}</span>
    </div>
    ${!motion ? html`<p class="pd-small-p">동작 기능이 아직 준비되지 않았어요. 연결한 뒤 다시 확인하세요.</p>` : html`
      ${other ? html`<p class="pd-small-p pd-why">${motion.owner.by || '다른 페이지'}에서 동작 기능을 사용 중이에요. 먼저 멈추거나 제어를 가져오세요.</p>` : null}
      ${error || motion.error ? html`<p class="motion-error" role="alert">${error || motion.error}</p>` : null}
      ${motion.library_warning ? html`<p class="motion-library-warning" role="status">${motion.library_warning}</p>` : null}
      <div class="motion-toolbar">
        ${!recording && !playing && state !== 'draft' ? button('record_start', '녹화 시작', motion.record_available?.ok) : null}
        ${state === 'recording' ? button('record_pause', '녹화 일시정지', owned) : null}
        ${state === 'record_paused' ? button('record_resume', '녹화 계속', owned) : null}
        ${recording ? button('record_finish', '녹화 끝내기', owned) : null}
        ${motion.idle_running ? button('idle_stop', motion.idle_kind === 'music' ? '리듬 타기 중지' : '아이들 모션 중지', owned) :
          button('idle_start', '아이들 모션', idleCanStart && state !== 'draft' && motion.idle_available?.ok)}
        ${!motion.idle_running ? button('idle_start', '음악 리듬 타기', idleCanStart && state !== 'draft' && motion.idle_available?.ok
          && pad?.audio?.available && pad?.audio?.listening && pad?.audio?.music, {kind:'music'}) : null}
        ${running ? html`<button type="button" class="motion-stop" data-motion="stop" disabled=${!active || !owned || link.status !== 'open'}
          onClick=${() => command('stop', { session_id: motion.session_id })}>현재 동작 중지</button>` : null}
      </div>
      ${motion.posture_step ? html`<p class="motion-posture" data-motion-posture=${motion.posture_step.target} role="status">
        ${motion.posture_step.label}</p>` : null}
      ${!running && !hasDraft && motion.record_available?.why ? html`<p class="pd-small-p pd-why">${motion.record_available.why}</p>` : null}
      ${!motion.idle_running && !motion.idle_available?.ok && motion.idle_available?.why && motion.idle_available.why !== motion.record_available?.why
        ? html`<p class="pd-small-p">아이들 모션: ${motion.idle_available.why}</p>` : null}
      ${running ? html`<div class="motion-progress"><progress max=${max} value=${progress} aria-label="동작 진행률"></progress>
        <span class="num">${motionTime(motion.elapsed_s)}${playing ? ` / ${motionTime(motion.duration_s)} · ${motion.loop || 1}/${motion.loops || 1}회` : recording ? ' / 1:00.0' : ''}</span></div>` : null}
      ${hasDraft ? html`<form class="motion-save" onSubmit=${e => { e.preventDefault(); void command('save', { name: name.trim() }); }}>
        <p>녹화 완료: ${motionTime(motion.draft.duration_s)}${motion.draft.reason ? ` · ${motion.draft.reason}` : ''}</p>
        <label>동작 이름<input name="motion-name" value=${name} maxLength="32" placeholder="예: 인사하기" autoComplete="off"
          onInput=${e => setName(e.currentTarget.value)} disabled=${!!pending || other} /></label>
        <div class="motion-toolbar">${button('save', '동작 저장', !!name.trim(), { name: name.trim() }, 'btn-primary')}
          ${button('discard', '이 녹화 버리기', !other)}</div>
      </form>` : null}
      <div class="motion-library">
        <div class="motion-heading"><b>저장된 동작</b><small>${clips.length} / 20개</small></div>
        ${clips.length ? html`<label>동작 선택<select aria-label="저장된 동작 선택" value=${selected} disabled=${running || !!pending || other}
          onChange=${e => { setSelected(e.currentTarget.value); setEditing(null); setDeleting(null); }}>
          ${clips.map(clip => html`<option key=${clip.id} value=${clip.id}>${clip.name} · ${motionTime(clip.duration_s)}</option>`)}
        </select></label>
        <div class="motion-toolbar"><label class="motion-repeat">재생 횟수<select aria-label="재생 횟수" value=${loops}
          disabled=${running || !!pending || other} onChange=${e => setLoops(Number(e.currentTarget.value))}>
          ${[1, 3, 5].map(count => html`<option value=${count}>${count}회</option>`)}</select></label>
          ${button('play', '재생 시작', !!chosen && state === 'idle', { id: selected, loops }, 'btn-primary')}
          ${state === 'playing' ? button('pause', '재생 일시정지', owned) : null}
          ${state === 'play_paused' ? button('resume', '재생 계속', owned) : null}
        </div>
        ${chosen ? html`<p class="motion-clip-name">${chosen.name} <small>${motionTime(chosen.duration_s)}</small></p>
          <div class="motion-toolbar"><button type="button" class="btn-light" data-motion="rename_open" disabled=${!ready || running || hasDraft}
            onClick=${() => { setEditing(chosen.id); setRename(chosen.name); setDeleting(null); }}>이름 변경</button>
          <button type="button" class="btn-light" data-motion="delete_open" disabled=${!ready || running || hasDraft}
            onClick=${() => { setDeleting(chosen.id); setEditing(null); }}>삭제</button></div>` : null}
        ${editing && chosen?.id === editing ? html`<form class="motion-edit" onSubmit=${e => { e.preventDefault(); void command('rename', { id: editing, name: rename.trim() }); }}>
          <label>새 이름<input name="motion-rename" value=${rename} maxLength="32" autoComplete="off" disabled=${!!pending}
            onInput=${e => setRename(e.currentTarget.value)} /></label><div class="motion-toolbar">
          ${button('rename', '이름 저장', !!rename.trim() && !running, { id: editing, name: rename.trim() })}
          <button type="button" class="btn-light" disabled=${!!pending} onClick=${() => setEditing(null)}>변경 취소</button></div>
        </form>` : null}
        ${deleting && chosen?.id === deleting ? html`<div class="motion-edit" role="group" aria-label="동작 삭제 확인">
          <p>“${chosen.name}” 동작을 삭제할까요?</p><div class="motion-toolbar">${button('delete', '삭제 확인', !running, { id: deleting })}
          <button type="button" class="btn-light" disabled=${!!pending} onClick=${() => setDeleting(null)}>동작 유지</button></div></div>` : null}`
          : html`<p class="pd-small-p">아직 저장된 동작이 없어요. 조작을 녹화한 뒤 이름을 붙여 보세요.</p>`}
      </div>
      ${motion.last_result ? html`<p class="pd-small-p motion-result" role="status">${motion.last_result}</p>` : null}
      <p class="pd-small-p motion-note">동작 하나는 최대 60초예요. 제어 명령과 타이밍을 녹화하므로, 재생할 때 실제 이동 경로는 달라질 수 있어요.
        스틱, 머리, 몸, 부리, 울음소리, 앉기와 일어서기를 녹화할 수 있어요. 발차기, 구르기, 줍기는 아직 녹화하지 않아요.
        앉기/서기는 목표 자세 기준으로 재생하고, 상태가 확인된 뒤 다음으로 넘어가요. 일반 중지는 이후 단계를 취소하지만, 이미 시작한 앉기/서기는 메인 프로그램이 끝까지 수행해요.
        일반 아이들 모션은 머리와 부리만 조금씩 움직여요. 원격 조종 영역을 벗어나거나, 백그라운드로 전환하거나, 포커스를 잃거나, 연결이 끊기면 이후 출력이 멈추니 돌아온 뒤 다시 시작하세요.</p>
      <p class="pd-small-p motion-note">음악 리듬 타기는 머리를 박자에 맞춰 조금씩 움직여요. 몸이 따라 움직이는 정도는 동작 모델에 따라 달라요. 박자가 뚜렷하지 않으면 기다리고, 음악이나 듣기가 멈추면 정면으로 돌아와요.
        단독으로 켠 음악 리듬 타기는 포커스를 잃거나, 백그라운드로 전환하거나, 원격 조종 영역 밖으로 스크롤하거나, Studio 안의 다른 페이지로 이동해도 계속돼요. 웹 페이지를 닫거나 연결이 끊기면 멈춰요.
        녹화 중의 음악 리듬 타기는 페이지가 앞에 있고 원격 조종 영역이 보여야 하며, 벗어나면 멈춰요. 페이지로 돌아오면 상태를 확인하고 리듬 타기를 멈출 수 있어요.
        웹 스틱을 밀거나, 동작을 실행하거나, 실물 게임패드가 제어를 가져가면 기존 제어 규칙에 따라 리듬 타기가 멈춰요.</p>
    `}
  </section>`;
}
