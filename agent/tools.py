"""사내 헬프데스크가 쓰는 도구: 간이 ERP(SQLite), 결재, 효과 지표, 규정 검색, 규정 위반 확인.

Claude를 부르지 않는 순수 함수라 단독으로 테스트할 수 있다:
  python agent/tools.py
"""
import csv
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "output" / "erp.db"
SEED = ROOT / "output" / "results_opus.csv"  # PoC① n8n 처리 결과
POLICY_DIR = ROOT / "data" / "policies"

TYPES = ["구매", "수리", "경비정산", "문의", "취소·기타"]
STATUS = {"구매": "결재 대기", "수리": "처리 중", "경비정산": "정산 대기", "문의": "답변 완료", "취소·기타": "수동 확인"}
COLUMNS = ["id", "received_at", "dept", "sender", "type", "item", "quantity", "est_amount",
           "urgent", "approver", "status", "summary", "channel", "headcount"]
# 아직 사람이 처리하지 않은 상태 → 승인했을 때 바뀔 상태
PENDING = {"결재 대기": "승인됨", "정산 대기": "정산 완료", "처리 중": "처리 완료", "수동 확인": "처리 완료"}


def approver(type_, est_amount):
    """구매규정 제2조. n8n 워크플로우의 '결재자 지정' 노드와 같은 규칙."""
    if type_ == "구매":
        if est_amount is None:
            return "팀장 (금액 확인 필요)"
        if est_amount < 500_000:
            return "팀장"
        if est_amount < 2_000_000:
            return "본부장"
        return "대표이사"
    return {"경비정산": "재무팀", "수리": "총무팀", "취소·기타": "수동 확인"}.get(type_, "자동응답")


# ---------- 간이 ERP ----------

def _conn(db=DB):
    db.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.execute(f"CREATE TABLE IF NOT EXISTS requests ({', '.join(c + ' TEXT' for c in COLUMNS)})")
    con.execute("CREATE TABLE IF NOT EXISTS decisions (n INTEGER PRIMARY KEY, request_id TEXT, decided_at TEXT, "
                "decided_by TEXT, role TEXT, result TEXT, amount INTEGER, reason TEXT, seen INTEGER DEFAULT 0)")
    con.execute("CREATE TABLE IF NOT EXISTS chats (at TEXT, user TEXT, seconds REAL, input_tokens INTEGER, "
                "output_tokens INTEGER, tools TEXT)")
    seed = []
    if SEED.exists():
        with open(SEED, encoding="utf-8-sig") as f:
            seed = list(csv.DictReader(f))
    if "channel" not in [c["name"] for c in con.execute("PRAGMA table_info(requests)")]:  # 예전 DB에 열 추가
        con.execute("ALTER TABLE requests ADD COLUMN channel TEXT")
        con.execute("ALTER TABLE requests ADD COLUMN headcount TEXT")
        con.execute("UPDATE requests SET channel = '채팅', headcount = ''")
        con.executemany("UPDATE requests SET channel = '메일' WHERE id = ?", [[r["id"]] for r in seed])
        con.commit()
    if not con.execute("SELECT 1 FROM requests LIMIT 1").fetchone():
        for r in seed:
            r.update(status=STATUS.get(r["type"], "접수"), channel="메일")
            _insert(con, r)
        con.commit()
    return con


def _insert(con, row):
    con.execute(f"INSERT INTO requests ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                [row.get(c, "") for c in COLUMNS])


def list_requests(sender=None, request_id=None, limit=20, db=DB):
    with _conn(db) as con:
        q, args = "SELECT * FROM requests WHERE 1=1", []
        if sender:
            q, args = q + " AND sender = ?", args + [sender]
        if request_id:
            q, args = q + " AND id = ?", args + [request_id]
        q += " ORDER BY received_at DESC LIMIT ?"
        rows = [dict(r) for r in con.execute(q, args + [limit])]
        for r in rows:  # 반려 사유, 다음 결재자로 넘어간 이력까지 함께 준다
            r["decisions"] = [dict(d) for d in con.execute(
                "SELECT decided_at, decided_by, role, result, reason FROM decisions WHERE request_id = ? ORDER BY n", [r["id"]])]
        return rows


def submit_request(sender, dept, type_, item, quantity, est_amount, urgent, summary, headcount=None, db=DB):
    if type_ not in TYPES:
        raise ValueError(f"알 수 없는 유형: {type_}")
    with _conn(db) as con:
        n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        row = dict(id=f"REQ-{n + 1:03d}", received_at=datetime.now().isoformat(timespec="minutes"),
                   dept=dept, sender=sender, type=type_, item=item or "", quantity=quantity if quantity is not None else "",
                   est_amount=est_amount if est_amount is not None else "", urgent=urgent,
                   approver=approver(type_, est_amount), status=STATUS[type_], summary=summary,
                   channel="채팅", headcount=headcount if headcount is not None else "")
        _insert(con, row)
    row["policy_warnings"] = policy_warnings(type_, item, est_amount, headcount)
    return row


def cancel_request(sender, request_id, db=DB):
    with _conn(db) as con:
        r = con.execute("SELECT sender, status FROM requests WHERE id = ?", [request_id]).fetchone()
        if not r:
            return {"ok": False, "reason": f"{request_id} 요청이 없습니다."}
        if r["sender"] != sender:
            return {"ok": False, "reason": "본인이 낸 요청만 취소할 수 있습니다."}
        if r["status"] not in PENDING:
            return {"ok": False, "reason": f"이미 '{r['status']}' 상태라 취소할 수 없습니다."}
        con.execute("UPDATE requests SET status = '취소됨' WHERE id = ? AND status = ?", [request_id, r["status"]])
    return {"ok": True, "id": request_id, "status": "취소됨"}


# ---------- 결재 ----------

def _num(v):
    return int(float(v)) if v not in (None, "") else None


def can_decide(role, dept, r):
    """구매규정 제2조의 결재선. 부서가 적힌 팀장은 자기 팀 요청만 결재한다."""
    if r["status"] not in PENDING:
        return False
    if role == "총무팀":
        return r["approver"] in ("총무팀", "수동 확인")
    if role == "팀장":
        return r["approver"].startswith("팀장") and dept in ("전 부서", r["dept"])
    return r["approver"] == role


def inbox(role, dept, db=DB):
    """지금 이 담당자가 처리할 수 있는 요청. 오래된 것부터."""
    with _conn(db) as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM requests ORDER BY received_at")]
    rows = [r for r in rows if can_decide(role, dept, r)]
    for r in rows:
        r["est_amount"] = _num(r["est_amount"])
        r["needs_amount"] = r["type"] == "구매" and r["est_amount"] is None
        r["policy_warnings"] = policy_warnings(r["type"], r["item"], r["est_amount"], _num(r["headcount"]))
    return rows


def decide(name, role, dept, request_id, approve, amount=None, reason="", db=DB):
    reason = (reason or "").strip()[:300]
    if not approve and not reason:
        return {"ok": False, "reason": "반려 사유를 적어 주세요."}
    with _conn(db) as con:
        con.execute("BEGIN IMMEDIATE")  # 두 사람이 동시에 눌러도 한 번만 처리
        r = con.execute("SELECT * FROM requests WHERE id = ?", [request_id]).fetchone()
        if not r or not can_decide(role, dept, r):
            return {"ok": False, "reason": "이미 처리됐거나 결재 권한이 없는 요청입니다."}
        to, status, filled = r["approver"], "반려됨", None
        if approve:
            status = PENDING[r["status"]]
            if r["type"] == "구매" and _num(r["est_amount"]) is None:
                if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                    return {"ok": False, "reason": "금액을 입력해야 승인할 수 있습니다 (구매규정 제1조)."}
                filled, to = amount, approver("구매", amount)
                if to != role:  # 금액이 한도를 넘으면 승인 대신 윗선으로 넘긴다
                    status = "결재 대기"
                con.execute("UPDATE requests SET est_amount = ? WHERE id = ?", [amount, request_id])
        result = f"{to}에게 전달" if status in PENDING else status
        con.execute("UPDATE requests SET status = ?, approver = ? WHERE id = ?", [status, to, request_id])
        con.execute("INSERT INTO decisions (request_id, decided_at, decided_by, role, result, amount, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [request_id, datetime.now().isoformat(timespec="seconds"), name, role, result, filled, reason])
    return {"ok": True, "id": request_id, "status": status, "result": result}


def unseen_decisions(sender, db=DB):
    with _conn(db) as con:
        return [dict(r) for r in con.execute(
            "SELECT d.*, r.item, r.type, r.summary, r.est_amount FROM decisions d JOIN requests r ON r.id = d.request_id "
            "WHERE r.sender = ? AND d.seen = 0 ORDER BY d.n", [sender])]


def mark_seen(sender, ns, db=DB):
    with _conn(db) as con:
        con.executemany("UPDATE decisions SET seen = 1 WHERE n = ? AND request_id IN "
                        "(SELECT id FROM requests WHERE sender = ?)", [[n, sender] for n in ns])


# ---------- 효과 지표 ----------

PRICE = (4.0, 20.0)  # Claude Opus 5.5 입력·출력 단가 ($/100만 토큰)
MONTHLY, MINUTES = 400, 5  # data/company.md: 월 400건, 건당 4~6분의 중간값


def log_chat(user, seconds, input_tokens, output_tokens, tools_used, db=DB):
    with _conn(db) as con:
        con.execute("INSERT INTO chats VALUES (?, ?, ?, ?, ?, ?)",
                    [datetime.now().isoformat(timespec="seconds"), user, round(seconds, 2),
                     input_tokens, output_tokens, ",".join(tools_used)])


def _cost(rows):
    return sum(int(r["input_tokens"]) * PRICE[0] + int(r["output_tokens"]) * PRICE[1] for r in rows) / 1e6


def metrics(db=DB):
    with _conn(db) as con:
        reqs = [dict(r) for r in con.execute("SELECT * FROM requests")]
        decisions = [dict(r) for r in con.execute("SELECT * FROM decisions")]
        chats = [dict(r) for r in con.execute("SELECT * FROM chats")]
    with open(SEED, encoding="utf-8-sig") as f:
        mails = list(csv.DictReader(f))

    def count(key):
        out = {}
        for r in reqs:
            out[r[key]] = out.get(r[key], 0) + 1
        return dict(sorted(out.items(), key=lambda x: -x[1]))

    filled = {d["request_id"] for d in decisions if d["amount"] is not None}
    # AI가 끝내지 못해 사람이 내용을 다시 봐야 했던 건: 취소·변경 메일, 금액을 못 찾은 구매
    manual = [r for r in reqs if r["type"] == "취소·기타" or "금액 확인" in r["approver"] or r["id"] in filled]
    rate = len(manual) / len(reqs) if reqs else 0
    before = MONTHLY * MINUTES / 60
    received = {r["id"]: r for r in reqs}
    waits = [(datetime.fromisoformat(d["decided_at"]) - datetime.fromisoformat(received[d["request_id"]]["received_at"])).total_seconds() / 60
             for d in decisions if received[d["request_id"]]["channel"] == "채팅" and "전달" not in d["result"]]
    return {
        "total": len(reqs), "by_channel": count("channel"), "by_type": count("type"), "by_status": count("status"),
        "pending": sum(r["status"] in PENDING for r in reqs),
        "manual": len(manual), "manual_rate": rate,
        "monthly": MONTHLY, "minutes": MINUTES,
        "hours_before": before, "hours_after": before * rate,
        "warned": sum(bool(policy_warnings(r["type"], r["item"], _num(r["est_amount"]), _num(r["headcount"]))) for r in reqs),
        "decisions": len(decisions),
        "approved": sum(d["result"] in PENDING.values() for d in decisions),
        "rejected": sum(d["result"] == "반려됨" for d in decisions),
        "escalated": sum("전달" in d["result"] for d in decisions),
        "decision_minutes": median(waits) if waits else None,
        "chats": len(chats),
        "chat_seconds": median(c["seconds"] for c in chats) if chats else None,
        "chat_cost": _cost(chats) / len(chats) if chats else None,
        "mail_cost": _cost(mails) / len(mails) if mails else None,
    }


# ---------- 규정 ----------

def policy_warnings(type_, item, est_amount, headcount=None):
    item = item or ""
    warnings = []
    if type_ == "구매" and est_amount is None:
        warnings.append("예상 금액이 없어 결재자를 확정할 수 없습니다 (구매규정 제1조).")
    if type_ == "구매" and any(k in item for k in ("노트북", "모니터")):
        warnings.append("IT 장비는 개발팀 IT 담당자의 사양 검토 후 발주합니다 (구매규정 제4조).")
    if type_ == "경비정산" and any(k in item for k in ("식", "식대", "식사")) and headcount and est_amount:
        per = est_amount / headcount
        if per > 50_000:
            warnings.append(f"1인당 {per:,.0f}원으로 고객 미팅 식대 한도 5만 원을 넘습니다 (경비규정 제2조).")
    return warnings


def _articles():
    out = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        doc = path.stem
        for chunk in re.split(r"\n(?=## )", path.read_text(encoding="utf-8")):
            if chunk.startswith("## "):
                title, _, body = chunk.partition("\n")
                out.append({"doc": doc, "article": title[3:].strip(), "text": body.strip()})
    return out


def _bigrams(s):
    s = re.sub(r"\s+", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def search_policy(query, top_k=3):
    # shortcut: 글자 2-gram 겹침으로 순위를 매김. 문서가 수십 개를 넘으면 임베딩 검색으로 바꾼다.
    q = _bigrams(query)
    scored = [(len(q & _bigrams(a["article"] + a["text"])), a) for a in _articles()]
    return [a for score, a in sorted(scored, key=lambda x: -x[0])[:top_k] if score > 0]


# ---------- self-check ----------

if __name__ == "__main__":
    import tempfile

    assert approver("구매", 300_000) == "팀장" and approver("구매", 1_650_000) == "본부장"
    assert approver("구매", 30_000_000) == "대표이사" and approver("구매", None).startswith("팀장")
    assert search_policy("식대 한도 얼마야")[0]["article"].startswith("제2조 (식대)")
    assert search_policy("연차 이월")[0]["doc"] == "인사규정"
    assert any("5만 원" in w for w in policy_warnings("경비정산", "식사", 210_000, 4))
    assert policy_warnings("경비정산", "식사", 150_000, 4) == []

    tmp = Path(tempfile.mkdtemp()) / "erp.db"
    r = submit_request("김민준", "영업팀", "구매", "노트북", 1, 1_650_000, False, "노트북 교체", db=tmp)
    assert r["approver"] == "본부장" and any("제4조" in w for w in r["policy_warnings"])
    assert cancel_request("이서연", r["id"], db=tmp)["ok"] is False  # 남의 요청
    assert cancel_request("김민준", r["id"], db=tmp)["ok"] is True

    # 결재: 권한, 중복 처리, 금액 미정 건의 윗선 전달, 알림
    def new(item, amount, dept="영업팀"):
        return submit_request("김민준", dept, "구매", item, 1, amount, False, item, db=tmp)["id"]
    a, b, c = new("의자", 300_000), new("프린터", None), new("서버", 5_000_000)
    assert a in [r["id"] for r in inbox("팀장", "영업팀", db=tmp)]
    assert a in [r["id"] for r in inbox("팀장", "전 부서", db=tmp)]
    assert decide("x", "팀장", "개발팀", a, True, db=tmp)["ok"] is False  # 다른 팀 팀장
    assert decide("x", "팀장", "영업팀", c, True, db=tmp)["ok"] is False  # 한도 초과
    assert decide("x", "팀장", "영업팀", a, False, db=tmp)["ok"] is False  # 사유 없는 반려
    assert decide("x", "팀장", "영업팀", a, True, db=tmp)["status"] == "승인됨"
    assert decide("x", "팀장", "영업팀", a, True, db=tmp)["ok"] is False  # 두 번 승인
    assert cancel_request("김민준", a, db=tmp)["ok"] is False  # 승인 뒤 취소
    assert decide("x", "팀장", "영업팀", b, True, db=tmp)["ok"] is False  # 금액 없이 승인
    assert decide("x", "팀장", "영업팀", b, True, 700_000, db=tmp)["result"] == "본부장에게 전달"
    assert decide("y", "본부장", "경영진", b, False, reason="예산 초과", db=tmp)["status"] == "반려됨"
    notes = unseen_decisions("김민준", db=tmp)
    assert [n["request_id"] for n in notes] == [a, b, b] and not unseen_decisions("이서연", db=tmp)
    mark_seen("이서연", [n["n"] for n in notes], db=tmp)  # 남의 알림은 못 지운다
    assert len(unseen_decisions("김민준", db=tmp)) == 3
    mark_seen("김민준", [n["n"] for n in notes], db=tmp)
    assert not unseen_decisions("김민준", db=tmp)
    log_chat("김민준", 3.0, 1000, 100, ["submit_request"], db=tmp)
    m = metrics(db=tmp)
    assert (m["approved"], m["rejected"], m["escalated"]) == (1, 1, 1) and abs(m["chat_cost"] - 0.006) < 1e-9
    print("self-check ok")
