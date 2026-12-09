"""메리츠 재무(04_재무/KR)와 DART 전체 재무 대조(읽기만). 로그에는 열 이름·개수·비율만 찍는다(회사 이름·금액은 찍지 않는다).
확인: 예상치 A/B 의미 · 금액 단위(메리츠 ÷ DART) · 영업이익 칸만 분리한 값/0/빈칸 비율 · 메리츠 0 인데 DART 는 값이 있는 경우
      · 예상치 변경 이력과 공시일 열이 있는지.
실행: python3 -m seed.probe_fin [--n 40]
"""
import argparse
import collections
import csv
import io
import os
import statistics
import sys
from datetime import datetime

from seed.dart_data import Api, fetch_corpcodes, KST
from seed.probe_supply import R, lsf, head

OP_NAMES = ("영업이익", "영업이익(손실)")
SALES_NAMES = ("매출액", "수익(매출액)", "영업수익", "매출")
NI_NAMES = ("당기순이익", "당기순이익(손실)", "연결당기순이익", "분기순이익", "반기순이익")


def num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def dart_pick(rows, names):
    for nm in names:
        for r in rows:
            if (r.get("account_nm") or "").strip() == nm and r.get("sj_div") in ("IS", "CIS"):
                v = num(r.get("thstrm_amount"))
                if v is not None:
                    return v
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args(argv)
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=700)
    cm = fetch_corpcodes(api)
    names = lsf(f"{R}/04_재무/KR")
    byc = {n.split("_")[0]: n for n in names}
    codes = [c for c in sorted(byc) if c in cm]
    sample = codes[:: max(1, len(codes) // a.n)][: a.n]
    print(f"표본 {len(sample)}개 종목 (메리츠 재무 파일 {len(names)}개 중)")

    flag_span = {}                 # 예상치구분 → [연월]
    op_state = collections.Counter()   # (구분, 예상치구분, 상태)
    ratios = {"매출액": [], "영업이익": [], "당기순이익": []}
    mism = collections.Counter()
    cols_printed = False
    hist_cols = set()
    today_ym = datetime.now(KST).strftime("%Y%m")
    for code in sample:
        txt = head(f"{R}/04_재무/KR/{byc[code]}", 5_000_000)
        rows = list(csv.DictReader(io.StringIO(txt.lstrip("﻿"))))
        if not rows:
            continue
        if not cols_printed:
            print("메리츠 재무 열 이름:", ",".join(rows[0].keys()))
            cols_printed = True
        for k in rows[0]:
            if any(w in k for w in ("공시", "수집", "발표", "갱신", "변경", "일자", "일시")):
                hist_cols.add(k)
        for r in rows:
            flag_span.setdefault(r.get("예상치 구분", ""), []).append(r.get("재무 연월", ""))
            if r.get("구분") in ("손익계산서·연간", "손익계산서·분기", "요약·연간", "요약·분기"):
                v = (r.get("영업이익") or "").strip()
                st = "빈칸" if v == "" else ("0" if num(v) == 0 else "값")
                op_state[(r["구분"], r.get("예상치 구분", ""), st)] += 1
        # DART 대조: 연간(손익계산서·연간) 2023·2024, 연결 우선
        for y in ("2023", "2024"):
            for fs in ("CFS", "OFS"):
                st, drows, _ = api.json("fnlttSinglAcntAll.json", corp_code=cm[code]["고유번호"], bsns_year=y, reprt_code="11011", fs_div=fs)
                if st != "000":
                    continue
                d_sales, d_op, d_ni = dart_pick(drows, SALES_NAMES), dart_pick(drows, OP_NAMES), dart_pick(drows, NI_NAMES)
                m = [r for r in rows if r.get("구분") == "손익계산서·연간" and (r.get("재무 연월") or "").startswith(y)]
                for r in m[:1]:
                    for nm, dv in (("매출액", d_sales), ("영업이익", d_op), ("당기순이익", d_ni)):
                        mv = num(r.get(nm))
                        if mv is None or dv in (None, 0):
                            if dv not in (None, 0) and (r.get(nm) or "").strip() == "":
                                mism[(nm, "메리츠 빈칸·DART 값")] += 1
                            continue
                        if mv == 0:
                            mism[(nm, "메리츠 0·DART 값")] += 1
                            continue
                        ratios[nm].append((fs, mv / dv))
                break  # 연결이 있으면 별도는 생략
    print("\n[예상치 구분 A/B가 붙은 재무 연월 범위]")
    for k, v in sorted(flag_span.items()):
        v = [x for x in v if x]
        fut = sum(x > today_ym for x in v)
        print(f"  {k}: 행 {len(v)} · 연월 {min(v)}~{max(v)} · 오늘({today_ym}) 이후 {fut}행")
    print("\n[영업이익 칸 상태: 영업이익이 있는 구분(손익계산서·요약)만]")
    for k, n in sorted(op_state.items()):
        print(f"  {k}: {n}")
    print("\n[메리츠 ÷ DART 금액 비율 (같은 회사·같은 사업연도, 연결 우선)]")
    for nm, v in ratios.items():
        if v:
            r = [x for _, x in v]
            med = statistics.median(r)
            near = sum(1 for x in r if 0.99 <= x / med <= 1.01)
            print(f"  {nm}: 비교 {len(r)}건 · 중앙값 {med:.3g} · 중앙값과 1% 이내 {near}건 · 연결 {sum(1 for f,_ in v if f=='CFS')}건")
    print("\n[메리츠 값 이상]", dict(mism))
    print("\n[변경 이력·공시일 열 후보]", sorted(hist_cols) or "없음")
    print("호출", api.calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
