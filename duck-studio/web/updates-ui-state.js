export const PHASES={queued:'작업 시작 대기 중',uploading:'업로드 중',checking:'릴리스 소스 확인 중',downloading:'다운로드 중',downloaded:'다운로드 완료',
  preflight:'정지 상태와 전원 확인 중',verifying:'서명과 소프트웨어 패키지 검증 중',extracting:'실행 파일 검증 중',swapping:'버전 전환 중',
  applying:'호환되는 웹·음성 서비스 시작 중',health_gate:'웹과 로컬 음성 확인 중',committing:'설치 결과 기록 중',
  rolling_back:'이전 버전 복구 중',completed:'작업 완료',failed:'작업 실패',interrupted:'작업이 중단된 적이 있어요. 결과를 확인해 주세요',
  waiting_validation:'다운로드 완료, 덕이 멈추면 검증해요',rolled_back:'업데이트 실패, 이전 버전을 복구했어요'};
export function updateMessage(data){
  if(!data?.available)return '소프트웨어 업데이트 서비스가 아직 설치되지 않았거나 잠시 사용할 수 없어요';
  const job=data.job;
  if(job?.phase==='rolled_back')return '업데이트에 실패해 이전 버전을 복구했어요. '+(job.error||'');
  if(job?.phase==='waiting_validation')return '다운로드했어요. 덕이 멈추면 검증해요. '+(job.error||'');
  if(job?.phase==='failed'||job?.phase==='interrupted')return (PHASES[job.phase]||'작업 미완료')+': '+(job.error||'다시 시도해 주세요');
  if(data.busy)return PHASES[job?.phase]||'업데이트 작업 진행 중';
  if(data.ready)return '업그레이드 엔진이 서명과 실행 파일을 검증했어요. 설치할 수 있어요.';
  if(data.source_state==='no_release')return '아직 배포된 소프트웨어 업데이트가 없어요.';
  if(data.source_state==='network_error')return '네트워크 확인에 실패했어요. 잠시 후 다시 시도해 주세요. 업데이트 여부는 아직 확인되지 않았어요.';
  if(data.source_state==='up_to_date')return '릴리스 소스의 최신 소프트웨어 버전을 사용 중이에요.';
  if(data.source_state==='available')return '소프트웨어 업데이트가 있어요. 다운로드하면 업그레이드 엔진이 검증해요.';
  return job?.phase==='completed'?'작업 완료.':'소프트웨어 업데이트를 직접 확인하거나 오프라인 패키지를 업로드하세요.';
}
export function updateActions(data,pending=false){
  const idle=!!data?.available&&!data.busy&&!pending;
  return {check:idle,upload:idle,download:idle&&!!data.candidate&&data.source_state==='available',
    validate:idle&&!!data.staged,install:idle&&data.ready===true,rollback:idle&&data.can_rollback===true};
}
