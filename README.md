# MicroDuck duck-1372 — 무거운 머리 오리 로봇 강화학습

**한국어** · [English](README.en.md)

카메라를 단 무거운 머리의 오리 로봇 **duck-1372**를 직접 만들었습니다. 이 저장소는 이 로봇이 서고, 걷고, 넘어지면 스스로 일어나도록 강화학습으로 다시 훈련한 기록입니다.
시뮬레이션에서 학습한 정책을 실제 로봇에 올렸습니다. 실제 로봇에서 실패하면 원인을 시뮬레이션에서 재현하고, 고쳐서 다시 학습하는 과정을 반복했습니다.

> 하드웨어 설계, 기본 소프트웨어, 학습 환경은 [fanhao375/microduck-replica](https://github.com/fanhao375/microduck-replica)를 가져와 응용했습니다.
> 이 프로젝트는 [Pollen Robotics Microduck](https://pollen-robotics.com/microduck/)을 복제한 것입니다. 아래 내용은 그 위에 새로 더한 작업입니다.

---

## 로봇

| | |
|---|---|
| 이름 | duck-1372 |
| 서보 | Feetech HD-1910 × 14 |
| 보드 | Radxa ZERO 3W |
| 무게 | 약 840 g (원래 시뮬레이션 모델은 737 g) |
| 특징 | 머리 앞쪽에 카메라 등 약 65 g 추가 → 무게중심이 앞으로 쏠림 |

원래 정책을 그대로 올리면 다음 문제가 생겼습니다.
- 고개가 처집니다.
- 몸이 많이 흔들립니다.
- 넘어지면 일어나지 못했습니다.

## 한 일

### 1. 무거운 머리를 시뮬레이션에 반영
- 머리 앞쪽에 65 g 무게를 실제 위치에 넣었습니다.
- 무게는 50~80 g, 무게중심 위치는 ±1 cm로 무작위로 바꿔 가며 학습했습니다.
- 서기와 걷기, 앉기와 서기, 줍기, 앞구르기, 왼발·오른발 차기를 이 모델로 다시 학습하도록 설정했습니다.
- 코드: [`software/training/retrain/`](software/training/retrain/)

### 2. 배포된 정책에서 이어서 학습하는 도구
- ONNX 정책만 있어도 학습을 이어서 할 수 있게 체크포인트로 되돌리는 변환기를 만들었습니다.
  - 관측 정규화까지 정확히 복원합니다 (오차 2e-6).
- 처음에는 행동은 고정하고 가치 함수만 먼저 학습합니다.
  - 고정을 풀 때 생기던 폭주 버그(Adam 상태)를 찾아서 고쳤습니다.
- 코드: [`scripts/onnx_to_checkpoint.py`](software/training/scripts/onnx_to_checkpoint.py), [`finetune/`](software/training/finetune/), [`tests/test_actor_freeze.py`](software/training/tests/test_actor_freeze.py)

### 3. 실제 로봇에 맞춘 개선 (v6 → v11)

실제 로봇 기록을 보고 문제를 찾아, 하나씩 고쳤습니다.

| 버전 | 실제 로봇에서 본 문제 | 한 일 | 결과 (시뮬레이션) |
|---|---|---|---|
| v6 | 등으로 누우면 다리만 버둥거림 | 실제로 멈춘 자세(약 130°)를 시뮬레이션에서 재현해서 그 자세부터 연습 | 그 자세에서 일어나기 34% → **91%** |
| v6 | 옆이나 뒤로 못 걸음, 방향이 틀어짐 | 속도 따라가기 보상을 더 엄격하게 | 앞·뒤·왼쪽 걷기 가능 |
| v8 | 일어난 뒤 뒤로 휘청임 | 서 있을 때 고개를 살짝 숙이게, 누워 있으면 계속 시도하게 | 일어나기 **99~100%** |
| v10 | 경사에서 서 있기 | 기울어진 바닥 지형을 새로 만들고, 2단계로 경사를 점점 늘림 | 8° 경사에서 넘어짐 81% → **23%** |
| v11 | 걷다가 옆으로 넘어짐 | 걷는 중에 옆으로 미는 시험을 새로 만들고, 그 시험으로 고름 | 학습 중 |

- **경사 학습:** 몸통 높이를 출발점 대신 **발밑 바닥 기준**으로 재도록 고쳤습니다. 내리막을 걸을 때 "주저앉는다"고 잘못 감점되던 문제가 사라졌습니다.
- **결과 고르는 기준:** 500번 학습마다 결과를 자동으로 시험합니다. 걷기, 일어나기, 밀림 견디기를 모두 통과한 것만 남깁니다.
- **실제 로봇과 똑같이:** 실제 로봇은 관절 각도를 일정 범위 안으로 자릅니다. 학습할 때도 똑같이 잘랐습니다.

### 4. 시험 도구
실제 로봇에서 본 현상을 숫자로 확인하는 시뮬레이션 시험들입니다.
- 경사에서 서기와 걷기
- 방향별 걷기
- 밀려도 버티기 (서 있을 때, 걷는 중)
- 누운 자세에서 일어나기

위치: [`software/training/finetune/eval/`](software/training/finetune/eval/)

### 5. 덕 스튜디오 (로봇 웹 조종 화면)
원래 Studio를 한국어로 바꾸고 기능을 더했습니다.
- 넘어졌을 때 '일어나기' 버튼
- 조이스틱 창과 라이다 창
- ToF 센서로 장애물을 피하는 자율주행 창
- 웹으로 조종할 때 똑바로 걷도록 방향 유지

위치: [`duck-studio/`](duck-studio/)

## 폴더 안내

| 위치 | 내용 |
|---|---|
| [`software/training/finetune/`](software/training/finetune/) | 버전별 학습 설정, 평가 결과, 로봇 설치 패키지 |
| [`software/training/src/mjlab_microduck/tasks/`](software/training/src/mjlab_microduck/tasks/) | 학습 환경 (보상, 경사 지형 `slope_terrain.py` 등) |
| [`software/training/retrain/`](software/training/retrain/) | 무거운 머리 모델로 처음부터 다시 학습 |
| [`software/training/tests/`](software/training/tests/) | 설정과 변환이 맞는지 확인하는 테스트 |
| [`duck-studio/`](duck-studio/) | 한국어 Studio와 추가 기능 |

## 사용한 것

- 학습: [mjlab](https://github.com/mujocolab/mjlab) (MuJoCo Warp) + PPO (rsl_rl)
- 원본 복제 프로젝트: [fanhao375/microduck-replica](https://github.com/fanhao375/microduck-replica)
- 원본 로봇: [Pollen Robotics Microduck](https://pollen-robotics.com/microduck/)
- 처음 정책: kissqy HD-1910 정책 (개인·비상업 라이선스라 파일은 포함하지 않음)

라이선스는 원본을 따릅니다 ([LICENSE](LICENSE)).
