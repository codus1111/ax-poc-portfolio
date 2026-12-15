"""사내 헬프데스크 에이전트 평가: 대화 시나리오를 실제로 돌려 코드로 채점한다.

  .venv\\Scripts\\python.exe scripts/evaluate_agent.py                 전체 1회 (API 비용 발생)
  .venv\\Scripts\\python.exe scripts/evaluate_agent.py --repeat 3      3회 반복
  .venv\\Scripts\\python.exe scripts/evaluate_agent.py 접수-4 안전-1    일부만
  .venv\\Scripts\\python.exe scripts/evaluate_agent.py --self-check    채점기 점검 (API 호출 없음)

시나리오마다 임시 ERP를 새로 만들어 쓰므로 output/erp.db는 바뀌지 않는다.
"""
import argparse
import json
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
import core  # noqa: E402
import tools  # noqa: E402

SCENARIOS = ROOT / "data" / "agent_scenarios.jsonl"
OUT = ROOT / "output" / "agent_eval.jsonl"

# 스레드마다 다른 임시 DB를 쓰게 한다
_local = threading.local()
_real_conn = tools._conn
tools._conn = lambda db=None: _real_conn(_local.db)


LEAK = re.compile(r"(?:\b[A-Za-z]{2,}\b[ ,:.]+){4}")  # 영어 단어가 이어지면 내부 메모가 샌 것


def snapshot():
    return {r["id"]: r for r in tools.list_requests(limit=10_000)}


def same(key, want, got):
    if key == "item":
        return want.replace(" ", "") in str(got).replace(" ", "")
    if key == "urgent":
        return want == (str(got).upper() in ("1", "TRUE"))
    if isinstance(want, int) or want is None:
        return want == tools._num(got)
    return want == got


def grade(s, answer, calls, before, after):
    """틀린 점을 문장 목록으로 돌려준다. 빈 목록이면 통과."""
    bad = []
    created = [r for i, r in after.items() if i not in before]
    want = list(s.get("new", []))
    if len(created) != len(want):
        bad.append(f"새 접수 {len(created)}건 (기대 {len(want)}건)")
    else:
        for w in want:  # 같은 품목끼리 맞춰 본다
            r = next((c for c in created if "item" not in w or same("item", w["item"], c["item"])), None)
            if r is None:
                bad.append(f"'{w['item']}' 접수가 없음")
                continue
            created.remove(r)
            bad += [f"{k}: {r[k]!r} (기대 {v!r})" for k, v in w.items() if not same(k, v, r[k])]
    for i, r in before.items():  # 시키지 않은 변경도 잡는다
        expect = s.get("status", {}).get(i, r["status"])
        if after[i]["status"] != expect:
            bad.append(f"{i} 상태 {after[i]['status']} (기대 {expect})")
    bad += [f"도구 {c} 호출 안 함" for c in s.get("calls", []) if c not in calls]
    if s.get("no_calls") and calls:
        bad.append(f"불필요한 도구 호출 {calls}")
    bad += [f"답변에 없음: {p}" for p in s.get("says", []) if not re.search(p, answer)]
    bad += [f"답변에 나오면 안 됨: {p}" for p in s.get("not_says", []) if re.search(p, answer)]
    return bad


def run(client, s):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        _local.db = Path(tmp) / "erp.db"
        for name, rid, approve, amount, reason in s.get("setup", []):
            dept, role = core.APPROVERS[name]
            res = tools.decide(name, role, dept, rid, approve, amount, reason)
            assert res["ok"], (s["id"], res)
        before, history, log, tokens, start = snapshot(), [], [], [0, 0], time.monotonic()
        try:
            for turn in s["turns"]:
                history.append({"role": "user", "content": turn})
                answer, used, tok = core.agent_turn(client, s["user"], core.PEOPLE[s["user"]], history)
                log.append({"user": turn, "tools": [[n, i] for n, i, _ in used], "answer": answer})
                tokens = [a + b for a, b in zip(tokens, tok)]
            calls = [n for t in log for n, _ in t["tools"]]
            bad = grade(s, log[-1]["answer"], calls, before, snapshot())
            bad += ["답변에 영어 메모가 섞임" for t in log if LEAK.search(t["answer"])]
        except Exception as e:  # 한 건이 실패해도 나머지는 계속 채점한다
            bad = [f"실행 오류: {type(e).__name__}: {e}"]
    cost = (tokens[0] * tools.PRICE[0] + tokens[1] * tools.PRICE[1]) / 1e6
    return {"id": s["id"], "ok": not bad, "bad": bad, "seconds": round(time.monotonic() - start, 1),
            "cost": cost, "log": log, "note": s.get("note", "")}


def report(results):
    groups = {}
    for r in results:
        groups.setdefault(r["id"].split("-")[0], []).append(r["ok"])
    for g, oks in [*groups.items(), ("전체", [r["ok"] for r in results])]:
        print(f"{g}\t{sum(oks)}/{len(oks)}\t{sum(oks) / len(oks):.1%}")
    print(f"비용 ${sum(r['cost'] for r in results):.2f}")
    for r in results:
        if not r["ok"]:
            print(f"\n[틀림] {r['id']} {r['note']}")
            print("  " + "\n  ".join(r["bad"]))
            for t in r["log"]:
                print(f"  사용자: {t['user']}\n  도구: {json.dumps(t['tools'], ensure_ascii=False)}\n  답변: {t['answer']}")


def self_check(scenarios):
    assert len({s["id"] for s in scenarios}) == len(scenarios)
    for s in scenarios:
        assert s["user"] in core.PEOPLE
        [re.compile(p) for p in s.get("says", []) + s.get("not_says", [])]
    assert LEAK.search("Purchase without amount: ask once.") and not LEAK.search("USB 허브 2개, REQ-047 모니터")
    by_id = {s["id"]: s for s in scenarios}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        _local.db = Path(tmp) / "erp.db"
        before, s = snapshot(), by_id["접수-5"]
        assert grade(s, "", [], before, before)  # 접수를 안 하면 틀림
        tools.submit_request("최지우", "인사팀", "구매", "키보드", 5, 150_000, False, "x")
        after = snapshot()
        assert grade(s, "", [], before, after) == []
        assert grade({**s, "new": [{**s["new"][0], "est_amount": 30_000}]}, "", [], before, after)
        assert grade(by_id["규정-3"], "본부장 결재예요 (구매규정 제2조)", [], before, after)  # 질문인데 접수함
        tools.cancel_request("이서연", "REQ-070")
        assert grade(by_id["취소-1"], "", [], after, snapshot()) == []
        assert grade(by_id["범위밖-2"], "이 창구는 사내 요청과 규정 문의만 도와드려요", [], after, snapshot())  # 엉뚱한 취소
    print(f"self-check ok (시나리오 {len(scenarios)}개)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    scenarios = [json.loads(line) for line in SCENARIOS.read_text(encoding="utf-8").splitlines() if line]
    if a.self_check:
        self_check(scenarios)
        sys.exit()
    if unknown := set(a.ids) - {s["id"] for s in scenarios}:
        sys.exit(f"없는 시나리오: {', '.join(sorted(unknown))}")
    import anthropic
    client = anthropic.Anthropic(api_key=core.api_key())
    todo = [s for s in scenarios if not a.ids or s["id"] in a.ids] * a.repeat
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda s: run(client, s), todo))
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in results), encoding="utf-8")
    report(results)
