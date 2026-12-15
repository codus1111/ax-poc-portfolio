"""PoC① 결과(output/results.csv)를 정답(data/labels.csv)과 비교해 항목별 정확도를 낸다.

실행: python scripts/evaluate.py [결과 CSV 경로]
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["type", "item", "quantity", "est_amount", "urgent"]
# 같은 뜻으로 보는 품목명. 보고서에 기준을 함께 적는다.
SYNONYMS = [{"식대", "식사"}]


def norm(field, v):
    v = (v or "").strip()
    if field == "item":
        return v.replace(" ", "")
    if field == "urgent":
        return v.lower() == "true"
    if field in ("quantity", "est_amount"):
        return int(float(v)) if v else None
    return v


def same(field, truth, pred):
    t, p = norm(field, truth), norm(field, pred)
    if field == "item" and t and p:
        if any(t in s and p in s for s in SYNONYMS):
            return True
        return t in p or p in t  # "복합기" vs "사무실 복합기" 같은 표기 차이는 허용
    return t == p


def evaluate(labels, results):
    by_id = {r["id"]: r for r in results}
    hits = {f: 0 for f in FIELDS}
    misses = []
    all_ok = 0
    for lab in labels:
        pred = by_id.get(lab["id"], {})
        wrong = [f for f in FIELDS if not same(f, lab[f], pred.get(f))]
        for f in FIELDS:
            hits[f] += f not in wrong
        if wrong:
            misses.append((lab["id"], lab.get("note", ""), {f: (lab[f], pred.get(f, "(없음)")) for f in wrong}))
        else:
            all_ok += 1
    return hits, all_ok, misses


def load(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    labels = load(ROOT / "data" / "labels.csv")
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "output" / "results.csv"
    results = load(path)
    print(f"결과 파일: {path.name}")
    print(f"처리 건수: {len(results)} / {len(labels)}")
    errors = [r["id"] for r in results if r.get("error")]
    if errors:
        print(f"오류: {', '.join(errors)}")

    sets = [("전체", labels)] + [(s, [l for l in labels if l.get("set") == s]) for s in ("easy", "hard")]
    print(f"\n{'항목':<11}" + "".join(f"{name:>10}" for name, subset in sets if subset))
    scored = [(name, subset, *evaluate(subset, results)) for name, subset in sets if subset]
    for f in FIELDS:
        print(f"{f:<12}" + "".join(f"{hits[f] / len(sub):10.1%}" for _, sub, hits, _, _ in scored))
    print(f"{'전체 일치':<10}" + "".join(f"{ok / len(sub):10.1%}" for _, sub, _, ok, _ in scored))

    misses = scored[0][4]
    if misses:
        print("\n틀린 건 (정답 → 예측):")
        for rid, note, diff in misses:
            detail = ", ".join(f"{k} {t!r}→{p!r}" for k, (t, p) in diff.items())
            print(f"  {rid}: {detail}" + (f"   [{note}]" if note else ""))


def _self_check():
    labels = [{"id": "1", "type": "구매", "item": "A4 용지", "quantity": "10", "est_amount": "35000", "urgent": "False"}]
    good = [{"id": "1", "type": "구매", "item": "A4용지", "quantity": "10", "est_amount": "35000", "urgent": "false"}]
    bad = [{"id": "1", "type": "구매", "item": "A4 용지", "quantity": "10", "est_amount": "", "urgent": "false"}]
    assert evaluate(labels, good)[1] == 1
    hits, ok, misses = evaluate(labels, bad)
    assert ok == 0 and hits["est_amount"] == 0 and hits["type"] == 1
    assert same("item", "식사", "식대") and not same("item", "식사", "택시비")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
        print("self-check ok")
    else:
        main()
