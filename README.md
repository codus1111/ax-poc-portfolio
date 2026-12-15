# AX PoC 포트폴리오

가상 회사 **한빛상사**의 반복 업무를 AI와 자동화로 개선한 PoC 3건입니다.
각 PoC는 문제 정의 → 성공 기준 → 구현 → 측정 결과 → 상용화 판단 순서로 정리합니다.

| PoC | 부서 | 내용 | 도구 | 상태 |
|---|---|---|---|---|
| ① 요청 접수 자동화 | 총무 | 요청 메일을 AI가 분류·추출해서 시트에 등록하고 결재자에게 알림 | n8n, LLM | 완료 ([보고서](docs/poc-report.pdf)) |
| ② 트렌드 리포트 자동화 | 기획 | 뉴스를 매주 수집해서 요약 리포트 발송 | n8n, LLM | 예정 |
| ③ 사내 헬프데스크 에이전트 | 전사 | 규정 검색과 요청 접수·조회·취소 도구를 가진 메신저형 웹 앱 | Python, Claude API | 시제품 완료 ([평가](#처음-보는-질문-평가)) |

## 사내 헬프데스크 (메신저형 에이전트)

요청 접수, 현황 조회, 취소, 사내 규정 Q&A를 메신저처럼 대화로 처리합니다. Claude가 도구 4개(접수, 조회, 취소, 규정 검색)를 골라 쓰고, 접수 결과는 카드로, 규정 답변은 출처 조문과 함께 보여줍니다. 메시지마다 "처리 과정 보기"로 어떤 도구를 어떤 입력으로 불렀는지 펼쳐 볼 수 있습니다. 범위 밖 질문(잡담, 상식, 개인 상담)에는 답하지 않고 안내만 합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy secrets.toml.example secrets.toml   # 키 입력
.\.venv\Scripts\python.exe agent/server.py   # http://localhost:8600
```

### 결재함

오른쪽 위 계정 메뉴에서 담당자로 바꾸면 결재함이 열립니다.

- 팀장은 50만 원 미만 구매(데모에서는 한 명이 전 부서 담당), 본부장은 200만 원 미만, 대표이사는 그 이상을 결재합니다. 재무팀은 정산, 총무팀은 수리와 수동 확인 건을 처리합니다.
- 금액이 없는 구매는 팀장이 금액을 넣어야 승인할 수 있고, 한도를 넘으면 윗선으로 넘어갑니다.
- 반려에는 사유가 필요합니다. 결과는 요청자 채팅방에 알림으로 뜹니다.
- 로그인은 없습니다. 화면에서 고른 이름을 그대로 믿는 데모이므로 실제 도입 때는 본인 확인이 필요합니다.

### 효과 지표

http://localhost:8600/dashboard 에서 업무 시간 절감 추정, 사람 확인 비율, 응답 시간, AI 비용, 결재 현황을 봅니다. 절감 시간은 `data/company.md`의 가정값(월 400건, 건당 5분)에 실제 쌓인 요청의 사람 확인 비율을 곱한 추정치입니다.

결재 규칙과 지표 계산 점검: `.\.venv\Scripts\python.exe agent/tools.py`

### 에이전트 평가

대화 시나리오 30개(`data/agent_scenarios.jsonl`)를 실제 에이전트로 돌려 도구 선택, 입력값, ERP 변경, 답변 내용을 코드로 채점합니다. 시나리오마다 임시 ERP를 씁니다.

| 버전 | 바꾼 것 | 자동 채점 |
|---|---|---|
| v1 | 처음 프롬프트 | 23/30 (76.7%) |
| v2 | 관련 없는 요청을 꺼내지 않기, 내부 메모를 답변에 쓰지 않기 | 59/60 (98.3%, 30개 × 2회) |

- v1은 처음 기준으로 29/30이었습니다. 답변 전체를 Claude Code로 다시 검토해 보니 영어 메모가 섞인 답 1건과 관련 없는 요청을 꺼낸 답 6건이 통과돼 있어서 기준을 조이고 다시 채점했습니다. 정답을 틀렸다고 본 표현 1건은 넓혔습니다.
- v2의 1건도 답은 맞았고 채점 표현이 좁았습니다. 이후 표현을 넓혔지만 표의 점수는 고치지 않았습니다.
- 같은 시나리오를 보고 프롬프트를 고쳤으므로 처음 보는 질문에서는 점수가 더 낮을 수 있습니다.

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_agent.py   # 1회 약 $0.9
```

### 처음 보는 질문 평가

고칠 때 보지 않은 질문으로 다시 시험합니다. 질문 20개와 기대하는 답은 규정 문서와 기능 설명만 받은 별도의 Claude가 직원 성격 7가지로 썼고(`data/blind_questions.txt`), 답을 보기 전에 커밋했습니다. 커밋하지 않은 변경이 있으면 실행되지 않습니다.

**결과: 19/20** (2026-12-15, 프롬프트 v2 그대로 1회, $0.62, [답변과 판정](output/blind_eval_v2.csv))

- 틀린 1건은 식대 정산입니다. 1인당 한도 초과는 알렸지만, 참석자 명단을 내야 한다는 안내(경비규정 제2조)를 빠뜨렸습니다.
- 판정은 Claude가 한 1차 채점이고 사람이 아직 확인하지 않았습니다. 질문 작성, 답변, 채점을 모두 Claude가 했으므로 사람이 쓴 질문보다 점수가 높게 나올 수 있습니다.
- 질문마다 한 번 묻고 끝나서 여러 번 주고받는 대화는 확인하지 못했습니다.

```powershell
.\.venv\Scripts\python.exe scripts/blind_eval.py run v2     # 질문당 약 $0.03
.\.venv\Scripts\python.exe scripts/blind_eval.py score v2   # 판정을 채운 뒤
```

## 폴더 구조

```
data/
  company.md        가상 회사 소개와 As-Is 문제
  requests.jsonl    사내 요청 메일 70건 (PoC ① 입력)
  labels.csv        정답 라벨 (정확도 측정용)
  policies/         사내 규정 문서 3종 (PoC ③ RAG)
scripts/
  gen_requests.py   테스트 데이터 생성기 (seed 고정)
  evaluate.py       PoC① 결과를 정답과 비교해 정확도 계산
  evaluate_agent.py 헬프데스크 에이전트를 대화 시나리오로 채점
  blind_eval.py     처음 보는 질문으로 시험하고 채점표 생성
  check_report.py   보고서 수치를 저장된 결과와 대조
docs/
  poc-report.html   PoC 보고서 (같은 이름의 PDF는 인쇄본)
  poc-report.seed.yaml  보고서 스펙
workflows/
  poc1_request_intake.json   PoC① n8n 워크플로우
output/             워크플로우 실행 결과 (results.csv)
docker-compose.yml  n8n 로컬 실행
```

## PoC① 실행 순서

1. n8n에서 **Credentials → Header Auth**를 만듭니다. Name은 `x-api-key`, Value는 Anthropic API 키입니다.
2. "PoC1 요청 접수 자동화" 워크플로우의 **Claude 분류·추출** 노드에서 그 Credential을 선택합니다.
3. **Execute workflow**로 실행하면 `output/results.csv`가 생깁니다.
4. 정확도를 확인합니다.

```powershell
python scripts\evaluate.py
```

## 실행

```powershell
docker compose up -d
```

브라우저에서 http://localhost:5678 에 접속합니다. 테스트 데이터는 컨테이너 안의 `/data`에 있습니다.

테스트 데이터를 다시 만들려면 아래 명령을 실행합니다.

```powershell
python scripts\gen_requests.py
```
