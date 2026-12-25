# Nightshift 스토리 V2 3단계 모의심사 (2026-12-25)

대상: `docs/submission_v2.md` (1인칭 영어 평문, 소제목·기호 나열 없음)
심사 기준: Zyrelyx Global AI Hackathon 심사 관점(작동하는 산출물, 안전장치·사람 승인, 실측 평가 투명성, 재현성)

## 1단계 소리 내어 읽기

문단을 하나씩 소리 내어 읽으며 걸리는 곳을 표시했다.

- 1문단 "Everyone I asked about on-call work described the same first problem"은 하지 않은 인터뷰를 주장하는 문장이 되어 삭제. "From what I had read about on-call work, the first problem is always the same"으로 고쳤다.
- 4문단 뒤 결과가 바로 안 보여 중간에 힘이 빠짐. "It ended at 8 of 8 correct action classes; the interesting part is what had to be fixed to get there."를 붙여 뒤의 시행착오 단락으로 시선을 연결했다.
- 7문단 조사 데이터(4.5시간 전 배포, 배치 크기 10배, 810Mi vs 512Mi)는 trace의 tc_03·tc_04와 맞는지 대조했다. 맞음.
- 10문단 "Four human approvals across the set."에서 안전 주장이 빠져 있었다. "and no destructive action ran without one"을 더했다.
- 11문단 "the guardrails are deterministic, and the same deterministic parts are what made the agent reliable"이 순환 문장이라 "the parts that made the agent dependable are the deterministic ones, not the model's good behavior"으로 다듬었다.

## 2단계 남의 시점(바쁜 심사자)

- 첫 두 문장에 사람 냄새(대학생, 온콜 경험 없음, 새벽 3시)와 문제의식이 있어 계속 읽게 된다.
- 두 번째 문단에서 무엇을 만든 것인지 한 번에 파악된다. 세 번째 문단의 원칙 문장이 기억에 남는다.
- 회의적인 심사자가 던질 질문 세 가지에 본문이 먼저 답한다.
  - 진짜 모델을 돌린 것인가: 모델 호출과 저장된 실행은 실제, 환경은 시뮬레이션, 기록은 repo에 있음(10·11문단).
  - 실패를 숨기지 않았는가: 잘못된 메트릭 이름 3건, 인자 누락 복구 3건, 런북과의 충돌 1건, 두 답을 허용한 채점 1건을 먼저 밝힘(7·9문단).
  - 재현 가능한가: 명령 네 줄, CI가 데이터 재생성 차이를 검사, 영상·라이브 링크(12문단).
- 아쉬운 점: Devpost 카드에는 영상·라이브·소스 링크가 별도 필드로도 들어가지만, 본문만 읽어도 링크 세 개가 12문단에 모여 있어 괜찮다고 판단.

## 3단계 요강·심사 기준 대입

- 작동하는 산출물: 라이브 사이트(8개 케이스·160 이벤트 재생), 공개 데모 영상(2:05, 실제 화면 녹화), 저장소, 32개 테스트, CI green. 모든 케이스 전환·필터·결과 펼침·모바일 폭 확인.
- 안전장치·사람 승인: 승인 게이트, 행동 속성 기반 위험 등급 상향(alert-004 safe_write → destructive), 승인자 부재 시 에스컬레이션(alert-008, 계획 비어 있음), 인용 검사, 예산·상태 기계.
- 실측 평가 투명성: 8/8, 그중 2건은 "do nothing", 승인 4건(파괴적 행동은 전부 승인 후), 케이스당 7,777토큰·23.8초·모델 호출 7.6회(3~11), 160 이벤트, 32 테스트. 두 답 허용 1건과 시뮬레이션 환경을 명시.
- 재현성: `pytest -q`, `python -m nightshift evaluate`, `python -m nightshift replay docs/runs/alert-001.json`, `tools/make_web.py` + CI diff 검사, 영상은 배포 사이트 녹화.
- 요강: 공개 영상, 영어 본문, 개인(만 18세 이상) 자격, 온라인 완결. 금지 기호(`—`, `•`, `■`, `→`, 마크다운 제목·백틱) 0건.

## 검사 결과

- 글자수 7,522자(공백 포함), 1,286단어, 13문단, 소제목 0개.
- 금지 기호 검사: `—`, `–`, `•`, `■`, `→`, `✓`, 백틱, `**`, `##`, 이모지 0건. 줄바꿈 이스케이프(`\n`) 흔적 없음.
- 수치 대조: 8 of 8, 2건 do nothing, 4 human approvals, 7,777 tokens, 23.8 seconds, 7.6 model calls, 3~11, 160 trace events, 32 tests 모두 `docs/eval.md`·`data/runs.json`과 일치.
