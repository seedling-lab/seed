"""메리츠 국내 지수(업종 포함) 일봉이 몇 년 전까지 받아지는지 지수마다 잰다(읽기만). 로그엔 건수·날짜·오류 코드만.
실행: python3 -m seed.probe_index   (메리츠 토큰 시간대 06:00~08:00, 20:00~22:30 KST 에만, 다른 메리츠 작업이 없을 때)
"""
import csv
import io
import os
import subprocess

from .meritz import Meritz
from .probe import call

R = "seed:seed자료/05_시장"


def index_codes():
    r = subprocess.run(["rclone", "lsf", "-R", "--files-only", "--include", "*국내지수.csv", R], capture_output=True, text=True)
    files = sorted(x for x in r.stdout.split("\n") if x.strip().endswith("_국내지수.csv"))
    print(f"파일 후보 {len(files)}개 · 마지막 {files[-1] if files else '없음'} · rclone 오류 {r.stderr.strip()[:120] or '없음'}", flush=True)
    last = files[-1]
    b = subprocess.run(["rclone", "cat", f"{R}/{last}"], capture_output=True).stdout.decode("utf-8", "replace")
    rows = list(csv.DictReader(io.StringIO(b.lstrip("﻿"))))
    print(f"읽은 글자 {len(b)} · 행 {len(rows)} · 첫 열 이름 {list(rows[0].keys())[:3] if rows else '없음'}", flush=True)
    seen, out = set(), []
    for x in rows:
        c = (x.get("지수코드") or "").strip()
        if c and c not in seen:
            seen.add(c)
            out.append((c, x.get("한글종목명", "")))
    return out


def main():
    c = Meritz(os.environ["MERITZ_APP_KEY"], os.environ["MERITZ_APP_SECRET"], os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.11)
    c.token()
    names = [x.strip() for x in os.environ.get("PROBE_NAMES", "").split(",") if x.strip()]
    if names:  # 이름을 못 찾던 업종코드가 지수 시세에서 이름을 주는지 확인(이름만 찍음, 시세 값은 찍지 않음)
        for code in names:
            try:
                d = c.request("GET", "/market/v1/index/prices", {"iscd": code})
                rows = d.get("data") or []
                rows = [rows] if isinstance(rows, dict) else rows
                nm = (rows[0].get("kor_isnm") or "").strip() if rows else ""
            except Exception as e:  # noqa: BLE001
                nm = f"오류 {type(e).__name__}"
            print(f"업종명 {code}: {nm or '이름 없음'}", flush=True)
        if os.environ.get("PROBE_CODES") == "-":
            return 0
    codes = index_codes()
    only = [x.strip() for x in os.environ.get("PROBE_CODES", "").split(",") if x.strip() and x.strip() != "-"]
    if only:  # 지난 시험에서 못 잰 코드만 다시
        codes = [(c, n) for c, n in codes if c in only]
    print(f"지수 {len(codes)}개", flush=True)
    firsts = []
    for code, _ in codes:
        n, lo, hi, np_, err = call(c, "/market/v1/index/candles/days", {"iscd": code, "period_cls_code": "D"}, pages=150)
        print(f"{code} | {n}건 | {lo} ~ {hi} | {np_}페이지{'(상한)' if np_ >= 150 else ''} | 오류 {err or '없음'}", flush=True)
        if lo:
            firsts.append(lo)
    if firsts:
        ys = sorted(x[:4] for x in firsts)
        print("가장 이른 연도 분포:", {y: ys.count(y) for y in sorted(set(ys))})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
