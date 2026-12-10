"""기존 자료 미해결 문제 확인(읽기만). 로그에는 열 이름·건수·비율·종목코드(공개 코드)만 찍고 금액·가격은 찍지 않는다.
 1) 메리츠 예상치(A) 행의 영업이익 0 — 매출·순이익 등 다른 칸 상태, 구분별 건수
 2) 메리츠 vs DART 값 불일치(메리츠 0·DART 값 있음) 건의 내용 분류
 3) 예상치(A) 행 금액 배율 — 같은 회사 직전 확정(B) 연간 행 대비
 4) 지분(DS004) 실제 과거 조회 가능 범위 — 요청에 기간을 주지 않을 때/주었을 때
 5) 14_DART/재무전체 파일 수와 진행 기록 완료 단위의 차이(집합 비교)
실행: python3 -m seed.probe_issues
"""
import collections
import csv
import io
import os
import re
import statistics
import sys
from datetime import datetime

from seed.dart_data import Api, fetch_corpcodes, KST
from seed.probe_supply import R, lsf, head, sh
from seed.probe_fin import num, dart_pick, OP_NAMES, SALES_NAMES, NI_NAMES

PERIOD_KINDS = ("손익계산서·연간", "손익계산서·분기", "요약·연간", "요약·분기")


def state(v):
    v = (v or "").strip()
    return "빈칸" if v == "" else ("0" if num(v) == 0 else "값")


def main(argv=None):
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=900)
    cm = fetch_corpcodes(api)
    names = lsf(f"{R}/04_재무/KR")
    byc = {n.split("_")[0]: n for n in names}
    codes = [c for c in sorted(byc) if c in cm]
    print(f"메리츠 재무 파일 {len(names)}개, DART 고유번호와 연결되는 종목 {len(codes)}")

    # ── 1·3) 예상치 A 행 분석: 표본 120개 종목
    sample = codes[:: max(1, len(codes) // 120)][:120]
    a_state = collections.Counter()        # (구분, 칸, 상태)
    a_rows = collections.Counter()
    scale = []                             # A 연간 매출 / 같은 회사 최근 B 연간 매출
    b_op_zero = collections.Counter()
    rows_cache = {}
    for code in sample:
        txt = head(f"{R}/04_재무/KR/{byc[code]}", 5_000_000)
        rows = list(csv.DictReader(io.StringIO(txt.lstrip("﻿"))))
        rows_cache[code] = rows
        last_b = None
        for r in rows:
            if r.get("구분") == "손익계산서·연간" and r.get("예상치 구분") == "B" and num(r.get("매출액")):
                last_b = (r.get("재무 연월", ""), num(r.get("매출액")))
        for r in rows:
            k = r.get("구분")
            if k not in PERIOD_KINDS:
                continue
            fl = r.get("예상치 구분", "")
            if fl == "A":
                a_rows[k] += 1
                for col in ("매출액", "영업이익", "당기순이익"):
                    a_state[(k, col, state(r.get(col)))] += 1
                if k.endswith("연간") and last_b and num(r.get("매출액")):
                    scale.append(num(r.get("매출액")) / last_b[1])
            elif fl == "B":
                b_op_zero[(k, state(r.get("영업이익")))] += 1
    print("\n[1] 예상치(A) 행 수(구분별):", dict(a_rows))
    for k, n in sorted(a_state.items()):
        print(f"  A · {k[0]} · {k[1]} · {k[2]}: {n}")
    print("  확정(B) 행 영업이익 상태:", dict(b_op_zero))
    if scale:
        sc = sorted(scale)
        print(f"[3] A 연간 매출액 ÷ 같은 회사 최근 확정 연간 매출액: n={len(sc)} · 중앙 {statistics.median(sc):.3g} · 25% {sc[len(sc)//4]:.3g} · 75% {sc[3*len(sc)//4]:.3g}")

    # ── 2) 메리츠 0 / DART 값 있음 건 분류
    cases = []
    cmp_n = collections.Counter()
    for code in sample[:60]:
        rows = rows_cache.get(code) or []
        for y in ("2023", "2024"):
            hit = None
            for fs in ("CFS", "OFS"):
                st, drows, _ = api.json("fnlttSinglAcntAll.json", corp_code=cm[code]["고유번호"], bsns_year=y, reprt_code="11011", fs_div=fs)
                if st == "000":
                    hit = (fs, drows); break
            if not hit:
                continue
            fs, drows = hit
            dv = {"매출액": dart_pick(drows, SALES_NAMES), "영업이익": dart_pick(drows, OP_NAMES), "당기순이익": dart_pick(drows, NI_NAMES)}
            m = [r for r in rows if r.get("구분") == "손익계산서·연간" and (r.get("재무 연월") or "").startswith(y)]
            if not m:
                cmp_n["메리츠 해당 연도 행 없음"] += 1
                continue
            r = m[0]
            for col, d in dv.items():
                mv = num(r.get(col))
                if d in (None, 0):
                    cmp_n[f"{col}: DART 값 없음/0"] += 1
                    continue
                if mv is None:
                    cases.append((code, y, col, "메리츠 빈칸", fs, r.get("예상치 구분"), {c: state(r.get(c)) for c in ("매출액", "영업이익", "당기순이익")}))
                elif mv == 0:
                    cases.append((code, y, col, "메리츠 0", fs, r.get("예상치 구분"), {c: state(r.get(c)) for c in ("매출액", "영업이익", "당기순이익")}))
                else:
                    cmp_n[f"{col}: 둘 다 값"] += 1
    print("\n[2] 비교 집계:", dict(cmp_n))
    print(f"    메리츠 0·빈칸 / DART 값 있음: {len(cases)}건")
    for c in cases:
        print("   ", c)
    # 같은 회사 같은 해 분기 합 vs 연간 (영업이익 0 이 연간에서만 0인지)
    # ── 4) 지분 조회 범위
    print("\n[4] 지분(DS004) 조회 범위 — 요청 방식별 가장 이른 접수일(회사별)")
    test = [c for c in ("005930", "000660", "035420", "068270", "005380", "000020") if c in cm] + codes[:: max(1, len(codes) // 8)][:8]
    for ep in ("majorstock", "elestock"):
        for label, kw in (("기간 없음", {}), ("20211201~", {"bgn_de": "20211201", "end_de": datetime.now(KST).strftime("%Y%m%d")}), ("19990101~", {"bgn_de": "19990101", "end_de": datetime.now(KST).strftime("%Y%m%d")})):
            mins, n, stats = [], 0, collections.Counter()
            for c in test:
                st, rows, _ = api.json(ep + ".json", corp_code=cm[c]["고유번호"], **kw)
                stats[st] += 1
                if rows:
                    mins.append(min((r.get("rcept_dt") or "99999999") for r in rows)); n += len(rows)
            print(f"  {ep} · {label}: 행 {n} · 상태 {dict(stats)} · 회사별 가장 이른 접수일 {sorted(mins)[:6]}…{sorted(mins)[-2:]}")
    # ── 5) 재무전체 파일 vs 진행 기록
    files = [x for x in lsf(f"{R}/14_DART/재무전체") if x.endswith(".csv")]
    fcodes = {x[:-4] for x in files}
    prog = sh(["rclone", "cat", f"{R}/00_안내/진행/dartdata_v1.txt"]).split("\n")
    pfin = {l.split("\t")[1] for l in prog if l.startswith("fin\t") and "\t" in l}
    print(f"\n[5] 재무전체 파일 {len(files)}개(고유 종목 {len(fcodes)}) · 진행 기록 fin {len(pfin)}개")
    print(f"    파일만 있고 진행 기록 없음 {len(fcodes - pfin)}개: {sorted(fcodes - pfin)[:30]}")
    print(f"    진행 기록만 있고 파일 없음 {len(pfin - fcodes)}개: {sorted(pfin - fcodes)[:30]}")
    sizes = {}
    for line in sh(["rclone", "lsl", f"{R}/14_DART/재무전체"]).split("\n"):
        mm = re.match(r"\s*(\d+)\s+\S+\s+\S+\s+(\S+)\.csv", line)
        if mm:
            sizes[mm.group(2)] = int(mm.group(1))
    if sizes:
        v = sorted(sizes.values())
        print(f"    파일 크기: 개수 {len(v)} · 합 {sum(v)/1048576:.1f}MiB · 중앙 {statistics.median(v)/1024:.0f}KiB · 최소 {v[0]/1024:.0f}KiB · 최대 {v[-1]/1024:.0f}KiB")
    for code in sorted(fcodes)[:3]:
        txt = head(f"{R}/14_DART/재무전체/{code}.csv", 2_000_000)
        rr = list(csv.DictReader(io.StringIO(txt.lstrip("﻿"))))
        yrs = collections.Counter((r.get("사업연도"), r.get("보고서코드"), r.get("재무구분")) for r in rr)
        print(f"    예 {code}: 행 {len(rr)} · (사업연도,보고서,구분) 조합 {len(yrs)}개")
    print("호출", api.calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
