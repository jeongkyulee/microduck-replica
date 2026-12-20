export function audioLabel(status) {
  if (!status?.available) return '음성 서비스 연결 안 됨';
  if (!status.listening) return '듣기 꺼짐';
  return status.music ? '음악과 질문을 듣는 중' : '말을 듣는 중';
}

export function rhythmLabel(rhythm) {
  if (!rhythm || rhythm.confidence < .55 || !Number.isFinite(rhythm.bpm)
      || !Number.isFinite(rhythm.age) || rhythm.age > .5) return '또렷한 박자 대기 중';
  const feel = { lively: '경쾌함', mellow: '차분함', sway: '흔들흔들' }[rhythm.feel];
  return feel ? `${feel} · ${Math.round(rhythm.bpm)} BPM` : '또렷한 박자 대기 중';
}

export function musicMotionLabel(motion) {
  if (motion?.state !== 'idle_motion' || motion.idle_kind !== 'music') return null;
  return motion.idle_phase === 'moving' ? '음악 리듬 타는 중' : '안정된 박자 대기 중';
}
