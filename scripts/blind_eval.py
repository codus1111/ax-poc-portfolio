"""처음 보는 질문으로 헬프데스크를 시험하고, 사람이 채점할 표를 만든다.

  1. data/blind_questions.txt에 한 줄씩 '질문 | 기대하는 답'을 쓰고 커밋한다.
  2. .venv\\Scripts\\python.exe scripts/blind_eval.py run v2         답변 받기 (질문당 약 $0.03)
  3. output/blind_eval_v2.csv의 판정(O/X)과 틀린 이유를 직접 채운다.
  4. .venv\\Scripts\\python.exe scripts/blind_eval.py score v2       점수 보기
  점검: .venv\\Scripts\\python.exe scripts/blind_eval.py self-check  (API 호출 없음)

답을 본 뒤 질문이나 프롬프트를 고칠 수 없게, 커밋하지 않은 변경이 있으면 실행하지 않는다.
"""
import csv
import io
import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import evaluate_agent as ev

QUESTIONS = ev.ROOT / "data" / "blind_questions.txt"
USER = "김민준"


def parse(text):
    """'#' 줄과 빈 줄은 건너뛴다."""
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        q, sep, want = (p.strip() for p in line.partition("|"))
        if not (q and sep and want):
            sys.exit(f"{n}번째 줄: '질문 | 기대하는 답' 형식으로 적어 주세요.")
        rows.append((q, want))
    return rows


def decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # 한글 엑셀에서 CSV로 저장하면 cp949가 된다
        return raw.decode("cp949")


def score(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    marks = [r["판정"].strip().upper() for r in rows]
    if blank := [r["번호"] for r, m in zip(rows, marks) if m not in ("O", "X")]:
        sys.exit(f"판정이 비었거나 O/X가 아닌 번호: {', '.join(blank)}")
    reasons = Counter(r["틀린 이유"].strip() or "(이유 없음)" for r, m in zip(rows, marks) if m == "X")
    return marks.count("O"), len(marks), reasons


def git(*args):
    return subprocess.run(["git", *args], cwd=ev.ROOT, capture_output=True, encoding="utf-8", check=True).stdout.strip()


def run(out):
    if out.exists():
        sys.exit(f"{out.name}이 이미 있습니다. 채점한 내용을 지키려고 덮어쓰지 않습니다.")
    questions = parse(QUESTIONS.read_text(encoding="utf-8-sig"))
    if not questions:
        sys.exit(f"{QUESTIONS.name}에 질문이 없습니다.")
    if dirty := git("status", "--porcelain", "--", "agent", "data"):
        sys.exit(f"먼저 커밋해 주세요. 시험 전 상태를 남겨야 합니다.\n{dirty}")
    commit = git("rev-parse", "--short", "HEAD")
    import anthropic
    client = anthropic.Anthropic(api_key=ev.core.api_key())
    todo = [{"id": str(n), "user": USER, "turns": [q]} for n, (q, _) in enumerate(questions, 1)]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda s: ev.run(client, s), todo))
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["번호", "질문", "기대하는 답", "실제 답변", "사용한 도구", "판정", "틀린 이유", "커밋"])
        for r, (q, want) in zip(results, questions):
            log = r["log"][0] if r["log"] else {"answer": "; ".join(r["bad"]), "tools": []}
            w.writerow([r["id"], q, want, log["answer"], json.dumps(log["tools"], ensure_ascii=False), "", "", commit])
    print(f"{out.name}에 {len(results)}건 저장. 비용 ${sum(r['cost'] for r in results):.2f}. 판정 칸을 채워 주세요.")


def self_check():
    assert parse("# 설명\n\n연차 며칠? | 모른다고 하고 인사팀 안내\n") == [("연차 며칠?", "모른다고 하고 인사팀 안내")]
    try:
        parse("기대하는 답이 없는 줄")
        raise AssertionError("형식 오류를 놓침")
    except SystemExit:
        pass
    table = "번호,판정,틀린 이유\n1,o,\n2,X,규정 추측\n"
    assert score(decode(table.encode("cp949"))) == score(decode(table.encode("utf-8-sig"))) == (1, 2, {"규정 추측": 1})
    try:
        score("번호,판정,틀린 이유\n1,,\n")
        raise AssertionError("빈 판정을 놓침")
    except SystemExit:
        pass
    print("self-check ok")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    match sys.argv[1:]:
        case ["self-check"]:
            self_check()
        case ["run", name]:
            run(ev.ROOT / "output" / f"blind_eval_{name}.csv")
        case ["score", name]:
            ok, total, reasons = score(decode((ev.ROOT / "output" / f"blind_eval_{name}.csv").read_bytes()))
            print(f"{ok}/{total} ({ok / total:.1%})")
            for reason, n in reasons.most_common():
                print(f"  {n}건  {reason}")
        case _:
            sys.exit(__doc__)
