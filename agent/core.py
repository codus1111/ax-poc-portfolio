"""사내 헬프데스크 에이전트: Claude가 도구를 골라 쓰는 대화 루프."""
import json
import os
import tomllib
from datetime import date

import tools

MODEL = "claude-opus-5-5"
PEOPLE = {"김민준": "영업팀", "이서연": "마케팅팀", "박도윤": "개발팀", "최지우": "인사팀",
          "정하준": "재무팀", "강수아": "물류팀", "윤예준": "영업팀", "임지호": "개발팀"}
# 결재·처리 담당자: 이름 → (부서, 결재 역할)
# 데모에서는 팀장 한 명이 전 부서를 맡는다. 부서를 적으면 그 팀 요청만 결재한다.
APPROVERS = {"오세진": ("전 부서", "팀장"), "권해린": ("경영진", "본부장"), "한동욱": ("경영진", "대표이사"),
             "남지안": ("재무팀", "재무팀"), "양시우": ("총무팀", "총무팀")}
SECRETS = tools.ROOT / "secrets.toml"

TOOLS = [
    {
        "name": "submit_request",
        "description": "사내 요청(구매, 수리, 경비정산, 문의, 취소·기타)을 간이 ERP에 접수한다. "
                       "결재자는 규정에 따라 자동 지정되고, 규정 위반 소지가 있으면 policy_warnings로 돌려준다.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": tools.TYPES},
                "item": {"type": ["string", "null"], "description": "품목, 장비, 경비 항목명"},
                "quantity": {"type": ["integer", "null"], "description": "구매 수량"},
                "est_amount": {"type": ["integer", "null"], "description": "총 금액(원). 단가만 있으면 단가×수량, 범위면 상한"},
                "urgent": {"type": "boolean"},
                "summary": {"type": "string", "description": "담당자가 볼 한 줄 요약"},
                "headcount": {"type": ["integer", "null"], "description": "식대 정산일 때 본인 포함 식사 인원"},
            },
            "required": ["type", "item", "quantity", "est_amount", "urgent", "summary", "headcount"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_my_requests",
        "description": "현재 사용자가 낸 요청 목록과 처리 상태를 최신순으로 조회한다. request_id를 주면 그 건만 조회한다.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"request_id": {"type": ["string", "null"]}},
            "required": ["request_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_request",
        "description": "현재 사용자가 낸 요청을 취소한다. 본인 요청만 취소할 수 있다.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"request_id": {"type": "string"}},
            "required": ["request_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_policy",
        "description": "사내 규정(구매, 경비, 인사·근무)에서 질문과 관련된 조문을 찾는다.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def system_prompt(user, dept):
    return (
        f"너는 한빛상사의 사내 헬프데스크다. 오늘은 {date.today().isoformat()}이고, "
        f"지금 대화 중인 사람은 {dept} {user}이다.\n"
        "하는 일은 네 가지뿐이다: 총무 요청(구매, 수리, 경비정산) 접수, 요청 현황 조회, 요청 취소, "
        "사내 규정(구매, 경비, 인사·근무) 안내.\n"
        "- 이 범위 밖의 질문(잡담, 날씨, 일반 상식, 코딩, 개인 고민 상담 등)에는 답하지 말고 "
        "'이 창구는 사내 요청과 규정 문의만 도와드려요'라고 한 문장으로 안내한 뒤, 할 수 있는 일을 짧게 알려준다.\n"
        "- 새 요청은 submit_request로 접수한다. 구매인데 금액이 없으면 접수 전에 한 번만 물어보고, "
        "모른다고 하면 금액 없이 접수한다. 그 밖의 정보는 되묻지 말고 메일 수준의 정보로 접수한다.\n"
        "- 같은 내용의 요청이 이미 있어 보이면 새로 접수하기 전에 확인한다.\n"
        "- 접수 결과(번호, 결재자, 상태)는 화면에 카드로 따로 보이므로 다시 나열하지 말고, "
        "한두 문장으로 결과와 policy_warnings만 전달한다.\n"
        "- 규정 질문은 search_policy 결과에 근거해서만 답하고 '경비규정 제2조'처럼 출처를 밝힌다. "
        "검색 결과에 없으면 모른다고 하고 담당 부서를 안내한다.\n"
        "- 결재 결과나 반려 사유를 물으면 list_my_requests의 decisions를 보고 답한다. 결재를 대신 하거나 재촉할 수는 없다.\n"
        "- 취소는 본인 요청만, 아직 처리 전일 때만 할 수 있다. 어떤 건을 취소할지 모호하면 먼저 list_my_requests로 확인한다.\n"
        "- 지금 물어본 일과 관련 없는 다른 요청(예: 다른 품목의 중복)은 먼저 꺼내지 않는다.\n"
        "- 답변에는 직원에게 하는 말만 한국어로 쓴다. 판단 과정이나 메모는 쓰지 않는다.\n"
        "- 메신저 대화체로 짧게 답한다. 표와 제목(#)은 쓰지 말고, 필요하면 '- ' 목록과 **굵게**만 쓴다."
    )


def run_tool(name, args, user, dept):
    if name == "submit_request":
        return tools.submit_request(user, dept, args["type"], args["item"], args["quantity"],
                                    args["est_amount"], args["urgent"], args["summary"], args["headcount"])
    if name == "list_my_requests":
        return tools.list_requests(sender=user, request_id=args["request_id"], limit=10)
    if name == "cancel_request":
        return tools.cancel_request(user, args["request_id"])
    if name == "search_policy":
        return tools.search_policy(args["query"])
    raise ValueError(f"unknown tool {name}")


def api_key():
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    if SECRETS.exists():
        return tomllib.loads(SECRETS.read_text(encoding="utf-8")).get("ANTHROPIC_API_KEY")
    return None


def agent_turn(client, user, dept, history):
    """사용자 메시지 하나를 처리한다. history는 API 형식 메시지 리스트(제자리에서 늘어난다).
    반환: (답변 텍스트, [(도구 이름, 입력, 결과), ...], (입력 토큰, 출력 토큰))"""
    used, tokens = [], [0, 0]
    for _ in range(8):  # 도구 호출 반복 상한
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=system_prompt(user, dept),
            tools=TOOLS,
            messages=history,
        )
        tokens[0] += resp.usage.input_tokens
        tokens[1] += resp.usage.output_tokens
        history.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "refusal":
            return "이 요청은 처리할 수 없어요.", used, tokens
        calls = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not calls:
            return "\n".join(b.text for b in resp.content if b.type == "text").strip(), used, tokens
        results = []
        for c in calls:
            try:
                out, err = run_tool(c.name, c.input, user, dept), False
            except Exception as e:  # 도구 오류는 모델에 알려서 스스로 바로잡게 한다
                out, err = f"Error: {e}", True
            used.append((c.name, c.input, out))
            results.append({"type": "tool_result", "tool_use_id": c.id,
                            "content": json.dumps(out, ensure_ascii=False, default=str), "is_error": err})
        history.append({"role": "user", "content": results})
    return "처리 단계가 너무 길어져 멈췄어요. 요청을 나눠서 다시 말씀해 주세요.", used, tokens
