"""docs/poc-report.html의 수치가 저장된 결과에서 다시 계산한 값과 같은지 확인한다. API는 부르지 않는다."""
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"


def accuracy(name):
    run = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts" / "evaluate.py", OUT / name],
                         capture_output=True, encoding="utf-8", check=True)
    return re.search(r"전체 일치\s+([\d.]+%)", run.stdout).group(1)


def monthly_cost(name, price_in, price_out):
    rows = list(csv.DictReader(open(OUT / name, encoding="utf-8-sig")))
    total = sum(int(r["input_tokens"]) * price_in + int(r["output_tokens"]) * price_out for r in rows) / 1e6
    return total / len(rows) * 400


def jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def regrade(r, s):
    """v1 답변을 지금 기준으로 다시 본다. 데이터 변경 검사는 v1에서 모두 통과했으므로 답변만 본다."""
    answer = r["log"][-1]["answer"]
    leak = re.compile(r"(?:\b[A-Za-z]{2,}\b[ ,:.]+){4}")  # evaluate_agent.py의 LEAK과 같은 규칙
    return (all(re.search(p, answer) for p in s.get("says", []))
            and not any(re.search(p, answer) for p in s.get("not_says", []))
            and not any(leak.search(t["answer"]) for t in r["log"]))


def expected():
    mails = list(csv.DictReader(open(OUT / "results_opus.csv", encoding="utf-8-sig")))
    manual = sum(r["type"] == "취소·기타" or "금액 확인" in r["approver"] for r in mails)
    rate = manual / len(mails)
    saved = lambda minutes: 400 * minutes / 60 * (1 - rate)  # noqa: E731
    v1, v2 = jsonl(OUT / "agent_eval_v1.jsonl"), jsonl(OUT / "agent_eval_v2.jsonl")
    scenarios = {s["id"]: s for s in jsonl(ROOT / "data" / "agent_scenarios.jsonl")}
    return {
        "mail_v1": accuracy("results_v1.csv"), "mail_v2": accuracy("results_v2.csv"),
        "mail_haiku": accuracy("results_haiku.csv"),
        "opus_month": f"${monthly_cost('results_opus.csv', 4, 20):.2f}",
        "haiku_month": f"${monthly_cost('results_haiku.csv', 0.1, 0.5):.3f}",
        "agent_v1_raw": f"{sum(r['ok'] for r in v1)}/{len(v1)}",
        "agent_v1": f"{sum(regrade(r, scenarios[r['id']]) for r in v1)}/{len(v1)}",
        "agent_v2": f"{sum(r['ok'] for r in v2)}/{len(v2)}",
        "agent_cost": f"${sum(r['cost'] for r in v2) / len(v2):.3f}",
        "manual": f"{manual}건", "manual_rate": f"{rate:.1%}",
        "before": f"{400 * 5 / 60:.1f}시간", "after": f"{400 * 5 / 60 * rate:.1f}시간",
        "saved": f"{saved(5):.0f}시간", "saved_range": f"{saved(4):.0f}~{saved(6):.0f}시간",
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    html = (ROOT / "docs" / "poc-report.html").read_text(encoding="utf-8")
    shown, want = re.findall(r'<data value="(\w+)">(.*?)</data>', html), expected()
    bad = [f"{k}: 보고서 {v}, 계산 {want.get(k)}" for k, v in shown if v != want.get(k)]
    bad += [f"{k}: 보고서에 없음" for k in want if k not in dict(shown)]
    print("\n".join(bad) or f"REPORT NUMBERS OK ({len(shown)}곳)")
    sys.exit(bool(bad))
