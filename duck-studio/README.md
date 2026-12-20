# 우리 덕 스튜디오

MicroDuck Studio(2026.10.27, 로봇 웹 조종 화면)를 바탕으로 한국어로 바꾸고 기능을 더한 버전이에요.
원본 코드는 [`software/studio/`](../software/studio/)에 있어요 (Apache 2.0).

## 더한 것

- 화면 전체 한국어 번역
- 조이스틱 창, 라이다 창 (상태에 방향 odom_yaw 표시)
- ToF 센서 자율주행 창 (`#/auto`): 앞에 막히면 돌고, 비면 앞으로
- 넘어졌을 때 '일어나기' 버튼 (조이스틱, 개요 원격 조종)
- 웹으로 조종할 때 돌기 명령이 없으면 방향 유지 (똑바로 걷기)
- 조이스틱 주행과 버튼 조합 개선

## 폴더

- `studio/`: 백엔드 (Python, Starlette)
- `web/`: 화면 (Preact + htm, 빌드 과정 없음)
- `deps/`: 버전이 고정된 의존성
- `deploy/`: 공식 설치 스크립트, 서비스 파일
- `run.py`: 시작 파일

## PC에서 띄워 보기 (로봇 없이)

```bash
/usr/bin/python3 -I run.py --help
```

시스템 Python 3.12를 쓰세요. conda의 3.10에서는 문법 오류가 나요.

## 로봇에 넣기

바뀐 파일만 로봇 SD 카드의 Studio 폴더에 덮어써요.

## 자율주행 (#/auto)

- `web/autopilot.js`: 판단 (ToF 한 장 → 앞으로 / 돌기). 화면, 네트워크 없이 테스트할 수 있어요.
- `web/auto.js`: 화면. 보내는 건 웹 원격 조종(`useVpad().setAuto`)을 그대로 써요.
- 테스트: 이 폴더에서 `python3 -m http.server 8931` 후 브라우저로
  `http://127.0.0.1:8931/tests/autopilot-test.html` (규칙 검사),
  `http://127.0.0.1:8931/tests/autopilot-sim.html` (방 안 가상 주행).
