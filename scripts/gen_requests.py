"""가상 회사(한빛상사)의 사내 요청 메일 50건과 정답 라벨을 만든다.

출력:
  data/requests.jsonl  - AI가 처리할 입력(메일)
  data/labels.csv      - 정확도 측정용 정답
"""
import csv
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

random.seed(42)  # 매번 같은 데이터가 나오게
OUT = Path(__file__).resolve().parent.parent / "data"

PEOPLE = [("김민준", "영업팀"), ("이서연", "마케팅팀"), ("박도윤", "개발팀"), ("최지우", "인사팀"),
          ("정하준", "재무팀"), ("강수아", "물류팀"), ("윤예준", "영업팀"), ("임지호", "개발팀")]

PURCHASE = [("A4 용지", 10, 35000), ("모니터", 2, 480000), ("노트북", 1, 1650000), ("무선 마우스", 5, 125000),
            ("토너 카트리지", 3, 270000), ("화이트보드 마커", 20, 30000), ("사무용 의자", 2, 560000)]
REPAIR = ["복합기", "회의실 프로젝터", "3층 에어컨", "탕비실 정수기", "출입 카드 리더기"]
EXPENSE = [("고객사 미팅 식대", 84000), ("출장 KTX 왕복", 119600), ("택시비", 23500), ("세미나 참가비", 150000)]
INQUIRY = ["연차 이월 규정이 어떻게 되나요?", "법인카드 한도 증액은 어디에 요청하나요?",
           "재택근무 신청 절차 알려주세요.", "명함 재발급은 누구에게 요청하나요?"]

URGENT_WORDS = ["급합니다", "오늘 중으로 부탁드려요", "내일 오전까지 필요합니다"]


def purchase(urgent):
    item, qty, amount = random.choice(PURCHASE)
    show_amount = random.random() < 0.7  # 30%는 금액을 안 적음 (현실적인 누락)
    style = random.choice(["formal", "casual"])
    if style == "formal":
        subject = f"[구매요청] {item} {qty}개"
        body = f"안녕하세요. {item} {qty}개 구매 요청드립니다."
        if show_amount:
            body += f" 예상 금액은 {amount:,}원입니다."
    else:
        subject = f"{item} 좀 사주세요"
        body = f"{item}이 부족해서요 {qty}개만 주문 부탁드립니다~"
        if show_amount:
            body += f" 대충 {amount // 10000}만원 정도 할 거예요."
            amount = amount // 10000 * 10000  # 메일에 적힌 값이 정답
    if urgent:
        body += " " + random.choice(URGENT_WORDS)
    return subject, body, dict(type="구매", item=item, quantity=qty, est_amount=amount if show_amount else "")


def repair(urgent):
    item = random.choice(REPAIR)
    symptom = random.choice(["작동을 안 합니다", "이상한 소리가 나요", "자꾸 꺼집니다", "에러 메시지가 떠요"])
    subject = random.choice([f"{item} 고장 신고", f"{item} 수리 요청", f"{item} 확인 부탁드립니다"])
    body = f"{item}이(가) {symptom}. 수리 요청드립니다."
    if urgent:
        body += " " + random.choice(URGENT_WORDS)
    return subject, body, dict(type="수리", item=item, quantity="", est_amount="")


def expense(urgent):
    item, amount = random.choice(EXPENSE)
    subject = random.choice(["경비 정산 요청", f"{item} 정산", "[정산] 영수증 첨부"])
    body = f"{item} {amount:,}원 정산 요청드립니다. 영수증은 첨부했습니다."
    if urgent:
        body += " " + random.choice(URGENT_WORDS)
    return subject, body, dict(type="경비정산", item=item, quantity="", est_amount=amount)


def inquiry(urgent):
    q = random.choice(INQUIRY)
    subject = random.choice(["문의드립니다", "질문 있어요", "규정 문의"])
    return subject, q, dict(type="문의", item="", quantity="", est_amount="")


MAKERS = [purchase] * 20 + [repair] * 12 + [expense] * 10 + [inquiry] * 8  # 총 50건, 실제 비율 흉내


def main():
    OUT.mkdir(exist_ok=True)
    random.shuffle(MAKERS)
    start = datetime(2026, 12, 1, 9, 0)
    requests, labels = [], []
    for i, make in enumerate(MAKERS, 1):
        name, dept = random.choice(PEOPLE)
        urgent = make is not inquiry and random.random() < 0.2
        subject, body, label = make(urgent)
        rid = f"REQ-{i:03d}"
        received = start + timedelta(hours=random.randint(0, 24 * 10), minutes=random.randint(0, 59))
        requests.append(dict(id=rid, received_at=received.isoformat(), sender=name, dept=dept,
                             subject=subject, body=f"{body}\n\n{dept} {name} 드림"))
        labels.append(dict(id=rid, set="easy", dept=dept, urgent=urgent, note="", **label))

    # 사람이 직접 쓴 까다로운 메일 (data/hard_cases.jsonl)
    with open(OUT / "hard_cases.jsonl", encoding="utf-8") as f:
        hard = [json.loads(line) for line in f if line.strip()]
    for i, h in enumerate(hard, len(requests) + 1):
        rid = f"REQ-{i:03d}"
        received = start + timedelta(days=10, hours=i)
        requests.append(dict(id=rid, received_at=received.isoformat(), sender=h["sender"], dept=h["dept"],
                             subject=h["subject"], body=f"{h['body']}\n\n{h['dept']} {h['sender']} 드림"))
        labels.append(dict(id=rid, set="hard", dept=h["dept"], type=h["type"], item=h["item"],
                           quantity=h["quantity"], est_amount=h["est_amount"], urgent=h["urgent"], note=h["note"]))

    with open(OUT / "requests.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
    with open(OUT / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "set", "type", "dept", "item", "quantity", "est_amount", "urgent", "note"])
        w.writeheader()
        w.writerows(labels)

    # self-check
    assert len(requests) == 50 + len(hard) and len({r["id"] for r in requests}) == len(requests)
    assert {l["type"] for l in labels if l["set"] == "easy"} == {"구매", "수리", "경비정산", "문의"}
    print(f"wrote {len(requests)} requests -> {OUT}")


if __name__ == "__main__":
    main()
