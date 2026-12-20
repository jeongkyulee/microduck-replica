import { html, useEffect, useRef, useState } from './vendor/preact-htm.module.js';
import { audioLabel, rhythmLabel } from './audio-ui-state.js';

export function AudioInteraction({ pad, link, activity }) {
  const status = pad?.audio;
  const [active, setActive] = useState(activity.active);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const alive = useRef(false), busy = useRef(false);
  useEffect(() => {
    alive.current = true;
    const off = activity.subscribe(({active:value}) => setActive(value));
    return () => { alive.current = false; off(); };
  }, [activity]);
  const change = async values => {
    if (busy.current || !activity.active || link.status !== 'open') return;
    busy.current = true; setPending(true); setError(null);
    try {
      const response = await link.cmd('pad.op', {op:'audio', ...values}, 2500);
      if (alive.current && !response?.ok) setError(response?.reason || response?.error || '음성 스위치 전환이 완료되지 않았어요');
    } catch (err) {
      if (alive.current) setError(err?.message || '음성 연결이 끊겼어요');
    } finally {
      busy.current = false;
      if (alive.current) setPending(false);
    }
  };
  const ready = active && link.status === 'open' && !pending;
  return html`<section id="audio-interaction" class="pd-motion" aria-label="음성·음악 상호작용">
    <div class="motion-heading"><h4>음성·음악 상호작용</h4>
      <span class="motion-state" role="status" data-audio-listening=${!!status?.listening}>${audioLabel(status)}</span>
    </div>
    <div class="motion-toolbar">
      <a class="btn-light" href="#/settings" data-ai-link>AI 대화 설정 (텍스트 시험 대화)</a>
      <button type="button" class=${status?.listening ? 'motion-stop' : 'btn-primary'} data-audio="listening"
        disabled=${!ready || !status?.available} onClick=${() => change({listening:!status?.listening})}>
        ${status?.listening ? '듣기 끄기' : '듣기 켜기'}</button>
      <button type="button" class="btn-light" data-audio="music" disabled=${!ready || !status?.available}
        onClick=${() => change({music:!status?.music})}>${status?.music ? '음악 모드 종료' : '음악 듣기'}</button>
    </div>
    ${error || status?.error ? html`<p class="motion-error" role="alert">${error || status.error}</p>` : null}
    ${!status?.available ? html`<p class="pd-small-p">${status?.why || '음성 서비스 연결 대기 중'}</p>` : null}
    ${status?.listening && status?.music ? html`<p class="pd-small-p" data-audio-rhythm>${rhythmLabel(status.rhythm)}</p>
      <p class="pd-small-p">휴대폰이나 스피커로 옆에서 노래를 틀고 “感觉怎么样”(느낌이 어때?), “喜欢这种歌吗”(이런 노래 좋아해?)라고 중국어로 물어볼 수 있어요.
      울음소리는 최근 리듬의 느낌에 따라 달라지고, 확신이 낮을 때는 되묻는 소리로 답해요. 음악 모드에서는 앉기/일어서기 음성 명령이나 노래 전체 따라 하기를 실행하지 않아요.</p>` : null}
    <p class="pd-small-p motion-note">R3를 한 번 누르면 켜지면서 짧게 울고, 다시 누르면 꺼져요. 알림음이 난 뒤 잠깐 쉬었다가 말하세요.
      평소 음성 명령은 “坐下”(앉기), “站起来”(일어서기)이며 중국어로 말해야 해요. 실행한 뒤 울음소리로 확인하고, 일반적인 말은 그대로 재생하지 않아요. 녹음 따라 하기는 따로 남겨 두었고, 전용 버튼은 나중에 정해요.</p>
    <p class="pd-small-p motion-note">듣기는 끌 때까지 계속돼요. 음악 듣기를 켠 뒤에는 먼저 실물 게임패드를 끄고, 안정적으로 선 상태에서 ‘걷기 시작’을 누른 다음,
      웹 페이지를 화면 앞에 띄워 둔 채 원격 조종 영역에 머물면서 아래의 ‘음악 리듬 타기’를 누르세요. 머리가 박자에 맞춰 작게 움직여요. 몸이 따라 움직이는 정도는 동작 모델에 따라 달라요.
      음악 리듬 타기를 단독으로 켜면 포커스를 잃거나, 백그라운드로 가거나, 원격 조종 영역 밖으로 스크롤하거나, 사이트 안의 다른 페이지로 이동해도 계속돼요. 웹 페이지를 닫거나 연결이 끊기면 멈춰요.
      페이지로 돌아오면 리듬 타기를 멈출 수 있어요. 녹화와 녹화 중의 음악 리듬 타기는 페이지가 화면 앞에 있고 원격 조종 영역이 보여야 하며, 벗어나면 멈춰요.</p>
  </section>`;
}
