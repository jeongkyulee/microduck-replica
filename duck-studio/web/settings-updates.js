import {html,useEffect,useRef,useState} from './vendor/preact-htm.module.js';
import {updateMessage,updateActions,PHASES} from './updates-ui-state.js';

const CSS=`.update-settings{padding:18px 20px;min-width:0;overflow-wrap:anywhere}.update-settings h2{font-size:20px;margin:0 0 8px}.update-settings p{font-size:13px;line-height:1.65;color:var(--text-2);margin:8px 0}.update-actions{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.update-settings button{border:0;border-radius:999px;padding:9px 14px;min-height:38px;font:inherit;font-size:14px;background:#e9e9ee;color:#242428;cursor:pointer}.update-settings button.primary{background:#007aff;color:white}.update-settings button:disabled{opacity:.4;cursor:default}.update-settings button:focus-visible{outline:2px solid #007aff;outline-offset:2px}.update-settings [role=alert]{color:var(--red,#b42318)}.update-settings pre{white-space:pre-wrap;font:inherit;font-size:13px;line-height:1.6;max-height:200px;overflow:auto}.update-settings input{max-width:100%;font-size:13px}.update-settings progress{width:100%}@media(max-width:480px){.update-settings{padding:16px 12px}.update-settings button{max-width:100%;white-space:normal}}`;
if(!document.getElementById('updates-css')){const style=document.createElement('style');style.id='updates-css';style.textContent=CSS;document.head.appendChild(style);}

export function UpdateSettings({api,csrf}){
  const [data,setData]=useState(null),[pending,setPending]=useState(false),[error,setError]=useState(''),[reconnecting,setReconnecting]=useState(false);
  const mounted=useRef(true),loading=useRef(false),input=useRef(null);
  async function refresh(){
    if(loading.current)return;loading.current=true;
    try{const result=await api('/api/updates');if(!mounted.current)return;
      if(!result.ok){setError(result.error||'지금은 업데이트 상태를 읽을 수 없어요');return;}
      setData(result);setReconnecting(false);
    }catch{if(mounted.current)setReconnecting(true);}finally{loading.current=false;}
  }
  useEffect(()=>{mounted.current=true;refresh();const timer=setInterval(refresh,2000);return()=>{mounted.current=false;clearInterval(timer);};},[]);
  async function operate(op){
    if(pending)return;setPending(true);setError('');
    try{const result=await api('/api/updates',{op},20000);if(!mounted.current)return;
      if(!result.ok)throw new Error(result.error||'업데이트 요청이 완료되지 않았어요');setData(result);
    }catch(reason){if(mounted.current)setError(reason.message||'연결이 끊겼어요. 작업 상태를 다시 읽는 중이에요');}
    finally{if(mounted.current){setPending(false);refresh();}}
  }
  async function upload(event){
    const file=event.target.files?.[0];if(!file)return;
    if(!file.size||file.size>160*1024*1024){setError('160 MiB 이하의 소프트웨어 업데이트 패키지를 선택해 주세요');event.target.value='';return;}
    setPending(true);setError('');
    try{const response=await fetch('/api/updates/upload',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/octet-stream','X-CSRF':csrf},body:file});
      const result=await response.json();if(!result.ok)throw new Error(result.error||'업로드가 완료되지 않았어요');if(mounted.current)setData(result);
    }catch(reason){if(mounted.current)setError(reason.message||'업로드가 중단됐어요. 파일을 다시 선택해 주세요');}
    finally{event.target.value='';if(mounted.current){setPending(false);refresh();}}
  }
  const actions=updateActions(data,pending),job=data?.job;
  return html`<section class="board update-settings" data-updates aria-label="소프트웨어 업데이트">
    <h2>소프트웨어 업데이트</h2>
    <p>현재 패키지: <strong data-update-installed>${data?.installed||'아직 등록되지 않음'}</strong> · 웹 콘솔, 이에 맞는 헬퍼, 로컬 앉기·서기 음성이 포함돼요.</p>
    <p>업데이트 전에 정책, 음성 듣기, 음악을 끄고 서보·캘리브레이션·녹화·재생 세션을 끝낸 뒤, 덕을 가만히 세워 두고 배터리를 충분히 유지해 주세요.</p>
    <p>설치 중에 웹과 음성 서비스가 잠깐 다시 시작돼요. 페이지는 자동으로 다시 연결해 저장된 작업 결과를 읽어요.</p>
    ${!data&&!error?html`<p role="status">업데이트 서비스를 읽는 중…</p>`:null}
    <p role="status" data-update-phase=${job?.phase||'idle'}>${updateMessage(data)}${typeof job?.percent==='number'?` (${job.percent}%)`:''}</p>
    ${reconnecting?html`<p role="status">웹 연결이 끊겼어요. 독립 업데이트 서비스의 작업 상태를 다시 읽는 중…</p>`:null}
    ${data?.busy&&typeof job?.percent==='number'?html`<progress max="100" value=${job.percent} aria-label=${PHASES[job.phase]||'업데이트 진행률'} />`:null}
    ${data?.candidate?html`<p>배포 버전: <strong>${data.candidate.version}</strong> (다운로드해 검증하기 전까지는 릴리스 소스가 제공한 정보예요)</p><pre>${data.candidate.changelog||'이 릴리스에는 업데이트 설명이 없어요.'}</pre>`:null}
    ${data?.staged?html`<p>보드에 받아 둔 버전: ${data.staged.version} · ${data.ready?'검증 통과':'현재 설치 조건 검증을 아직 통과하지 못함'}</p>`:null}
    <div class="update-actions">
      <button type="button" data-update="check" disabled=${!actions.check} onClick=${()=>operate('check')}>업데이트 확인</button>
      <button type="button" data-update="download" disabled=${!actions.download} onClick=${()=>operate('download')}>업데이트 다운로드</button>
      <button type="button" data-update="upload" disabled=${!actions.upload} onClick=${()=>input.current?.click()}>오프라인 패키지 업로드</button>
      <input ref=${input} type="file" aria-label="소프트웨어 업데이트 패키지" accept=".tar" style="display:none" disabled=${!actions.upload} onChange=${upload} />
      <button type="button" data-update="validate" disabled=${!actions.validate} onClick=${()=>operate('validate')}>다시 검증</button>
      <button type="button" class="primary" data-update="install" disabled=${!actions.install} onClick=${()=>operate('install')}>지금 업데이트</button>
      <button type="button" data-update="rollback" disabled=${!actions.rollback} onClick=${()=>operate('rollback')}>이전 버전으로 되돌리기</button>
    </div>
    ${pending?html`<p role="status">요청을 보내는 중…</p>`:null}
    ${error?html`<p role="alert">${error} <button type="button" onClick=${()=>{setError('');refresh();}}>다시 읽기</button></p>`:null}
    ${job?.id?html`<p>작업: ${job.id}</p>`:null}
  </section>`;
}
