import { html, useEffect, useRef, useState } from './vendor/preact-htm.module.js';
import { ARK_URL, blankDraft, draftFrom, isDirty, missingFields, requestMessages } from './ai-ui-state.js';

const CSS = `.ai-settings{padding:18px 20px;min-width:0}.ai-settings h2{margin:0 0 8px;font-size:20px}.ai-settings p{font-size:13px;line-height:1.65;color:var(--text-2);margin:8px 0}.ai-settings .ai-fields{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:14px 0}.ai-settings label{display:flex;flex-direction:column;gap:5px;font-size:13px;min-width:0}.ai-settings input,.ai-settings select,.ai-settings textarea{width:100%;min-width:0;box-sizing:border-box;border:1px solid var(--line,#d2d2d7);border-radius:9px;background:var(--surface,#fff);color:inherit;padding:9px;font:inherit}.ai-settings .ai-wide{grid-column:1/-1}.ai-settings .ai-check{flex-direction:row;align-items:center}.ai-settings .ai-check input{width:auto}.ai-settings .btn{border:0;border-radius:999px;padding:9px 15px;min-height:38px;font:inherit;font-size:14px;background:#e9e9ee;color:#242428;cursor:pointer}.ai-settings .btn.primary{background:#007aff;color:white}.ai-settings .btn:disabled{opacity:.4;cursor:default}.ai-settings .btn:focus-visible{outline:2px solid #007aff;outline-offset:2px}.ai-actions{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.ai-settings .ai-result{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}.ai-settings .ai-chat{border-top:1px solid var(--line,#ddd);margin-top:18px;padding-top:12px}.ai-settings .ai-message{white-space:pre-wrap;overflow-wrap:anywhere;border-radius:9px;padding:9px 11px;margin:7px 0;background:var(--surface-2,#f1f2f5);font-size:14px}.ai-settings .ai-message strong{font-size:12px;display:block;margin-bottom:3px}.ai-settings [role=alert]{color:var(--red,#b42318)}@media(max-width:480px){.ai-settings{padding:16px 12px}.ai-settings .ai-fields{grid-template-columns:1fr}.ai-settings .btn{max-width:100%;white-space:normal}}`;
if (!document.getElementById('ai-settings-css')) {
  const style = document.createElement('style'); style.id = 'ai-settings-css'; style.textContent = CSS; document.head.appendChild(style);
}

export function AiSettings({ api }) {
  const [data,setData] = useState(null), [form,setForm] = useState(blankDraft);
  const [selected,setSelected] = useState(''), [busy,setBusy] = useState(false);
  const [error,setError] = useState(''), [notice,setNotice] = useState(''), [tested,setTested] = useState(false);
  const [history,setHistory] = useState([]), [input,setInput] = useState('');
  const alive = useRef(false), controller = useRef(null), pending = useRef(false);
  const clearConversation = () => {setHistory([]);setInput('');setTested(false);setNotice('');};
  const apply = (response, id) => {
    setData(response);setSelected(id || '');
    setForm(draftFrom(response.connections.find(item=>item.id === id)));
  };
  const run = async (body, done) => {
    if (pending.current) return;
    pending.current = true;setBusy(true);setError('');
    const ctl = new AbortController();controller.current = ctl;
    try {
      const response = await api('/api/ai',body,24000,ctl.signal);
      if (!alive.current) return;
      if (!response.ok) {
        if (response.code === 'stale') clearConversation();
        setError(response.error || 'AI 요청이 완료되지 않았어요');return;
      }
      done(response);
    } catch (error) {
      if (alive.current) setError(error?.name === 'AbortError' ? 'AI 요청 시간이 초과됐거나 취소됐어요. 다시 시도하세요' : '웹 페이지 연결이 끊겼어요. 다시 시도하세요');
    } finally {
      pending.current = false;
      if (alive.current) setBusy(false);
    }
  };
  useEffect(()=>{
    alive.current = true;
    run(undefined,response=>apply(response,response.current_id));
    return ()=>{alive.current = false;controller.current?.abort();};
  },[]);
  const saved = data?.connections.find(item=>item.id === selected);
  const dirty = isDirty(form,saved), missing = missingFields(form,saved);
  const ready = !!saved?.ready && !dirty && !busy;
  const edit = (key,value) => {setForm({...form,[key]:value});setError('');clearConversation();};
  const choose = id => {setSelected(id);setForm(draftFrom(data.connections.find(item=>item.id === id)));setError('');clearConversation();};
  const save = () => run({op:'save',connection:form},response=>{apply(response,response.saved_id);clearConversation();setNotice('연결을 저장했어요. 저장할 때는 제공업체에 접속하지 않아요');});
  const select = () => run({op:'select',id:selected},response=>{apply(response,selected);clearConversation();setNotice('현재 연결로 설정했어요');});
  const remove = () => run({op:'delete',id:selected},response=>{apply(response,'');clearConversation();setNotice('연결을 삭제했어요');});
  const test = () => {setTested(false);setNotice('');run({op:'test',id:selected,revision:saved.revision},response=>{
    if (response.id === selected && response.revision === saved.revision) {setTested(true);setNotice(response.text);}
  });};
  const send = () => {
    const content = input.trim();if (!content || !ready) return;
    const messages = requestMessages(history,content);
    run({op:'chat',id:selected,revision:saved.revision,messages},response=>{
      if (response.id === selected && response.revision === saved.revision) {
        setHistory([...messages,{role:'assistant',content:response.text}].slice(-10));setInput('');
      }
    });
  };
  return html`<section id="ai-settings" class="board ai-settings" data-ai-settings aria-label="AI 대화">
    <h2>AI 대화</h2>
    <p>먼저 제공업체와 모델 설정을 저장하고, 계정을 개통한 뒤 Key를 입력하세요. 지금은 웹 페이지의 텍스트 테스트 대화만 지원해요. 마이크, 스피커, 실시간 음성은 아직 연결되지 않았고, 대화로 로봇이 움직이지는 않아요.</p>
    ${error ? html`<p role="alert">${error}</p>` : null}
    ${!data ? html`<p>${busy ? 'AI 설정을 읽는 중…' : 'AI 설정을 지금은 쓸 수 없어요. 먼저 웹 페이지 비밀번호를 설정한 뒤 새로고침하세요.'}</p>` : html`
    <label>저장된 연결<select aria-label="저장된 연결" value=${selected} disabled=${busy} onChange=${e=>choose(e.target.value)}>
      <option value="">새 연결</option>${data.connections.map(item=>html`<option value=${item.id}>${item.name || '이름 없는 초안'}${item.id === data.current_id ? ' (현재)' : ''}</option>`)}
    </select></label>
    <p data-ai-current>현재: ${data.connections.find(item=>item.id === data.current_id)?.name || '선택 안 함'} · 저장됨 ${data.connections.length}/10</p>
    <div class="ai-actions"><button type="button" class="btn" data-ai="new" disabled=${busy || data.connections.length >= 10} onClick=${()=>choose('')}>새 연결</button></div>
    <fieldset disabled=${busy} style="border:0;padding:0;margin:0;min-width:0" data-ai-connection=${selected || ''}>
      <div class="ai-fields">
        <label>연결 이름<input aria-label="연결 이름" maxlength="80" value=${form.name} onInput=${e=>edit('name',e.target.value)} placeholder="예: Doubao 텍스트 모델" /></label>
        <label>제공업체<select aria-label="제공업체" value=${form.provider} onChange=${e=>{
          const provider=e.target.value;setForm({...form,provider,base_url:provider === 'doubao_ark' ? ARK_URL : '',api_key:'',clear_key:false});setError('');clearConversation();
        }}><option value="doubao_ark">Doubao·Ark 텍스트 모델</option><option value="openai_compatible">기타 OpenAI 호환 API</option></select></label>
        <label class="ai-wide">Base URL<input aria-label="Base URL" maxlength="500" value=${form.base_url} onInput=${e=>edit('base_url',e.target.value)} placeholder="https://서비스-주소/v1" spellcheck="false" /></label>
        <label class="ai-wide">Model ID<input aria-label="Model ID" maxlength="200" value=${form.model} onInput=${e=>edit('model',e.target.value)} placeholder="콘솔에서 제공하는 모델 ID 또는 엔드포인트 ID를 입력하세요" spellcheck="false" /></label>
        <label class="ai-wide">API Key<input type="password" aria-label="API Key" value=${form.api_key} maxlength="4096" autocomplete="new-password" onInput=${e=>edit('api_key',e.target.value)} placeholder=${saved?.key_configured ? '저장됨. 비워 두면 같은 제공업체와 주소의 Key를 유지해요' : '아직 설정되지 않았어요. 초안으로 먼저 저장할 수 있어요'} /></label>
        <label class="ai-check ai-wide"><input type="checkbox" checked=${form.clear_key} onChange=${e=>edit('clear_key',e.target.checked)} />저장된 API Key 지우기</label>
        <label class="ai-check ai-wide"><input aria-label="API Key 불필요 (로컬 서비스 전용)" type="checkbox" checked=${form.auth_mode === 'none'} onChange=${e=>edit('auth_mode',e.target.checked ? 'none' : 'bearer')} />API Key 불필요 (로컬 서비스 전용)</label>
      </div>
    </fieldset>
    <p>Key는 덕 본체에만 저장돼요. 웹 페이지에 다시 표시되지 않고, 브라우저 저장소나 로그, 진단 패키지에도 들어가지 않아요. 제공업체나 주소를 바꾸면 Key를 다시 입력하거나, Key가 필요 없는 로컬 서비스임을 명시적으로 선택해야 해요.</p>
    ${missing.length ? html`<p data-ai-missing>입력 필요: ${missing.join(', ')}. 초안으로 저장할 수 있지만, 모두 입력해 저장한 뒤에야 테스트와 테스트 대화를 할 수 있어요.</p>` : dirty ? html`<p>저장하지 않은 변경 사항이 있어요. 먼저 저장하세요.</p>` : null}
    <div class="ai-actions">
      <button class="btn primary" type="button" data-ai="save" disabled=${busy || !dirty || (!saved && data.connections.length >= 10)} onClick=${save}>연결 저장</button>
      <button class="btn" type="button" data-ai="select" disabled=${!ready || data.current_id === selected} onClick=${select}>현재 연결로 설정</button>
      <button class="btn" type="button" data-ai="delete" disabled=${busy || !saved} onClick=${remove}>연결 삭제</button>
      <button class="btn" type="button" data-ai="test" disabled=${!ready} onClick=${test}>연결 테스트</button>
    </div>
    <p>저장과 선택은 클라우드에 요청을 보내지 않아요. 연결 테스트는 짧은 텍스트 요청을 한 번 보내며, 제공업체 요금이 발생할 수 있어요.</p>
    ${busy ? html`<p role="status">처리 중…</p>` : null}
    ${notice ? html`<p class="ai-result" role="status" data-ai-tested=${tested}>${tested ? '테스트 성공: ' : ''}${notice}</p>` : null}
    <div class="ai-chat"><strong>텍스트 테스트 대화</strong><p>이 페이지 메모리에 있는 최근 대화 맥락만 유지해요 (최대 5회 왕복, 12000자). 입력은 한 번에 최대 2000자예요. 연결을 바꾸거나 수정하거나 설정 페이지를 벗어나면 지워지고, 대화 기록은 저장하지 않아요.</p>
      <div aria-live="polite" data-ai-history>${history.map(message=>html`<div class="ai-message"><strong>${message.role === 'user' ? '나' : '모델'}</strong>${message.content}</div>`)}</div>
      <label>대화 내용<textarea aria-label="대화 내용" rows="3" maxlength="2000" disabled=${busy} value=${input} onInput=${e=>setInput(e.target.value)} placeholder="서비스를 개통하고 테스트한 뒤 여기서 대화해 볼 수 있어요" /></label>
      <div class="ai-actions"><button class="btn primary" type="button" data-ai="send" disabled=${!ready || !input.trim()} onClick=${send}>보내기</button><button class="btn" type="button" data-ai="clear" disabled=${busy || (!history.length && !input)} onClick=${()=>{setHistory([]);setInput('');}}>대화 지우기</button></div>
    </div>
    <p>Doubao 실시간 음성은 별도의 WebSocket 주소와 프로토콜을 사용하므로, 음성 주소를 여기에 텍스트 API로 입력할 수 없어요. 실시간 음성 연결은 나중에 따로 설정할 예정이에요.</p>`}
  </section>`;
}
