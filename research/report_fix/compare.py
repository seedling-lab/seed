"""보고서 개선 — 점수 방식(S0~S3) × 재무 공개 시점(P0~P2) 비교. 기준은 00_사전설정.md(결과 보기 전 고정).

운영 코드·추천기록·보고서는 건드리지 않는다. 결과에는 종목 코드·가격을 쓰지 않는다(개수·비율·통계만).
실행(GitHub Actions 시험 워크플로): python3 -m research.report_fix.compare --panel ... --info ... --fin ... --idx ... --rel 07_공시/KR --out out
"""
import argparse
import glob
import json
import math
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from seed import quant as q
from seed.finfactors import fin_codes_from_index, fin_factors, load_fin_long, pit_wide
from seed.newfactors import new_factors
from seed.oos_check import BACK_END, BACK_START, FRONT_END, FRONT_START, RECENT_START

COST = 0.30
S_NAMES = {"S0": "현행(한 축이어도 점수)", "S1": "두 축 필수", "S2": "결측 축 중립 0.5", "S3": "금융업 가격 축만·그 밖 결측 0.5"}
P_NAMES = {"P0": "추정 공개일(현행)", "P1": "실제 최초 접수일 우선", "P2": "실제 접수일+정정 분기는 마지막 정정일부터"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load_release(src, y0=2009):
    """07_공시/KR/연/날짜_공시.csv → 정기보고서 최초 접수일·마지막 정정 접수일(code, ym 단위)."""
    rows = []
    for y in sorted(os.listdir(src)):
        if not y.isdigit() or int(y) < y0:
            continue
        for p in sorted(glob.glob(os.path.join(src, y, "*.csv"))):
            try:
                d = pd.read_csv(p, encoding="utf-8-sig", dtype=str, usecols=["접수일자", "종목코드", "보고서명"])
            except Exception:
                continue
            d = d[d["종목코드"].notna() & d["보고서명"].str.contains("사업보고서|반기보고서|분기보고서", na=False)]
            if d.empty:
                continue
            m = d["보고서명"].str.extract(r"(\d{4})\.(\d{2})\)")
            d = d.assign(ym=(m[0] + m[1]), corr=d["보고서명"].str.startswith("["))
            d = d[d["ym"].notna() & ~d["보고서명"].str.contains("감사보고서|첨부추가|\\[발행조건확정\\]", na=False)]
            rd = pd.to_datetime(d["접수일자"].str.replace("-", ""), format="%Y%m%d", errors="coerce")
            rows.append(pd.DataFrame({"code": d["종목코드"].str.strip().str.zfill(6), "ym": d["ym"].astype(int),
                                      "rdate": rd, "corr": d["corr"].to_numpy()}))
    if not rows:
        return pd.DataFrame(columns=["code", "ym", "first", "corr_last", "n_corr"])
    a = pd.concat(rows, ignore_index=True).dropna(subset=["rdate"])
    o = a[~a["corr"]].groupby(["code", "ym"])["rdate"].min().rename("first")
    c = a[a["corr"]].groupby(["code", "ym"])["rdate"].agg(["max", "count"]).rename(columns={"max": "corr_last", "count": "n_corr"})
    return pd.concat([o, c], axis=1).reset_index()


def fin_set(fin_long, C, MCAP, IND, codes, release=None, mode="act"):
    P = pit_wide(fin_long, C.index, release=release, release_mode=mode)
    ff = fin_factors(P, C, MCAP, IND, codes)
    if IND is not None and "sue" in ff:      # oos_check.pit_factors 와 같게: 금융업은 F18 도 없음
        is_fin = IND.reindex(C.columns).isin(codes or set()).to_numpy()
        ff["sue"] = ff["sue"].loc[:, ~is_fin].reindex(columns=C.columns)
    return {k: v.reindex_like(C) for k, v in ff.items()}


def axes_on(f, U, d):
    u = U.loc[d]
    out = []
    for g in q.PLAN_AXES:
        rk = [f[k].loc[d][u].rank(pct=True) for k in g if k in f]
        out.append(pd.concat(rk, axis=1).mean(axis=1, skipna=True) if rk else pd.Series(dtype=float))
    return pd.concat(out, axis=1, keys=["price", "fin"])


def score_variant(f, U, d, S, is_fin):
    A = axes_on(f, U, d)
    has = A.notna()
    any_ = has.any(axis=1)
    if S == "S0":     # recheck.combo 와 같음(축 2개 → 최소 1개)
        sc = A.mean(axis=1, skipna=True).where(has.sum(axis=1) >= max(1, math.ceil(A.shape[1] * 0.5)))
    elif S == "S1":
        sc = A.mean(axis=1).where(has.all(axis=1))
    elif S == "S2":
        sc = A.fillna(0.5).mean(axis=1).where(any_)
    elif S == "S3":
        fin = is_fin.reindex(A.index).fillna(False).to_numpy()
        sc = A.fillna(0.5).mean(axis=1).where(any_)
        p_only = A["price"].where(fin)
        sc = sc.where(~fin, p_only)
    else:
        raise ValueError(S)
    sc = sc.dropna()
    o = f["sue"].loc[d][U.loc[d]].dropna() if "sue" in f else pd.Series(dtype=float)
    if len(o) >= 50:
        orank = o.rank(pct=True).reindex(sc.index)
        sc = sc.where(orank.isna(), (1 - q.PLAN_W) * sc + q.PLAN_W * orank)
    on = f["overnight_mom"].loc[d][U.loc[d]].dropna()
    ex = set(on[on >= on.quantile(1 - q.TOP)].index) if len(on) >= 50 else set()
    sc = sc.drop(index=[c for c in sc.index if c in ex])
    kind = pd.Series("both", index=A.index)
    kind[has["price"] & ~has["fin"]] = "price_only"
    kind[~has["price"] & has["fin"]] = "fin_only"
    return sc, kind


def rounds(f, U, C, O, dates, S, is_fin, lo, hi, entry="open1", cost=COST):
    rows = []
    n = len(dates)
    for i in range(252, n - q.H, q.H):
        d = dates[i]
        if i + 1 + q.H >= n or d < lo or dates[i + 1 + q.H] > hi:
            continue
        sc, kind = score_variant(f, U, d, S, is_fin)
        bench = U.loc[d][U.loc[d]].index
        rec = {"신호일": d}
        if len(sc) < 50 or len(bench) < 50:
            rows.append({**rec, "유효": 0})
            continue
        top = list(sc[sc >= sc.quantile(1 - q.TOP)].index)
        buy = C.iloc[i + 1] if entry == "close1" else O.iloc[i + 1]
        r = (C.iloc[i + 1 + q.H] / buy - 1).replace([np.inf, -np.inf], np.nan)
        a, b = r.reindex(top).mean(), r.reindex(bench).mean()
        k = kind.reindex(top)
        rows.append({**rec, "유효": int(np.isfinite(a) and np.isfinite(b)), "선택수": len(top),
                     "가격만": int((k == "price_only").sum()), "재무만": int((k == "fin_only").sum()),
                     "금융업": int(is_fin.reindex(top).fillna(False).sum()),
                     "진입가결측": int(buy.reindex(top).isna().sum()),
                     "a": a * 100, "b": b * 100, "e": (a - b) * 100 - cost})
    return pd.DataFrame(rows)


def summ(R):
    if R is None or not len(R):
        return {"n": 0}
    v = R[R["유효"] == 1]
    e = v["e"]
    rec = v[v["신호일"] >= RECENT_START]["e"]
    t = e.mean() / (e.std() + 1e-12) * np.sqrt(len(e)) if len(e) >= 2 else np.nan
    f = lambda x: None if x is None or not np.isfinite(x) else round(float(x), 4)
    sel = v["선택수"].sum() if "선택수" in v else 0
    if "가격만" not in v:
        sel = 0
    return {"n": int(len(v)), "e": f(e.mean()), "hit": f((e > 0).mean() * 100) if len(e) else None,
            "recent": f(rec.mean()) if len(rec) else None, "recent_n": int(len(rec)), "t": f(t),
            "worst": f(e.min()) if len(e) else None,
            "가격만비율": f(v["가격만"].sum() / sel * 100) if sel else None,
            "재무만비율": f(v["재무만"].sum() / sel * 100) if sel else None,
            "금융업비율": f(v["금융업"].sum() / sel * 100) if sel else None}


def judge(row, base):
    def ge(a, b):
        return a is not None and b is not None and a >= b - 1e-9
    c = {"1 뒤 순초과": ge(row["back"]["e"], base["back"]["e"]),
         "2 뒤 이긴 비율": ge(row["back"]["hit"], base["back"]["hit"]),
         "3 최근 3년": ge(row["back"]["recent"], base["back"]["recent"]),
         "4 앞 순초과": ge(row["front"]["e"], base["front"]["e"]),
         "5 비용 0.5%": ge(row["back05"]["e"], base["back05"]["e"])}
    return c, all(c.values())


def sg(x, unit="%p", nd=2):
    if x is None:
        return "—"
    return ("0.00" if x == 0 else f"{'+' if x > 0 else '−'}{abs(x):.{nd}f}") + unit


def run(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    notes = []
    df = q.load_panel(a.panel)
    df = df[df["date"] >= q.START["KR"]]
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]
    df = df[df["date"] <= full.index[-1]]
    C, V, base_f, U, fwd = q.factors(df, "KR")
    info_df = q.load_info(a.info)
    Cc, Vc, R, O, IND, IDXR, MCAP, diag = q.candidate_inputs(df, info_df)
    U = U.fillna(False)
    dates = list(C.index)
    codes = fin_codes_from_index(a.idx)
    if not codes:
        raise SystemExit("업종지수 파일 없음 — 금융업 구분 불가")
    is_fin = IND.reindex(C.columns).isin(codes)
    f0 = {k: v.reindex_like(C) for k, v in base_f.items()}
    f0.update({k: v.reindex_like(C) for k, v in new_factors(Cc, Vc, R, O, IND, IDXR).items()})
    log("재무 읽기")
    fin_long = load_fin_long(a.fin, C.columns)
    rel = load_release(a.rel) if a.rel and os.path.isdir(a.rel) else None
    if rel is None or not len(rel):
        notes.append("07_공시 접수일 자료 없음 — P1·P2 계산 불가")
    else:
        notes.append(f"정기보고서 접수 기록 {len(rel):,}건(코드·결산월), 정정 이력 {int(rel['corr_last'].notna().sum()):,}건")
    FS = {"P0": fin_set(fin_long, C, MCAP, IND, codes)}
    if rel is not None and len(rel):
        FS["P1"] = fin_set(fin_long, C, MCAP, IND, codes, rel, "act")
        FS["P2"] = fin_set(fin_long, C, MCAP, IND, codes, rel, "act_corr")
        # 진단: 추정일 대비 실제 접수일이 늦은 비율(추정일을 쓰면 미래 정보를 보게 되는 경우)
        r = rel.dropna(subset=["first"]).copy()
        ym = r["ym"].astype(int)
        me = pd.to_datetime(pd.DataFrame({"year": ym // 100, "month": ym % 100, "day": 1})) + pd.offsets.MonthEnd(0)
        late45 = (r["first"] > me + pd.Timedelta(days=90)).where(ym % 100 == 12, r["first"] > me + pd.Timedelta(days=45))
        notes.append(f"실제 최초 접수일이 추정 공개일보다 늦은 비율 {late45.mean() * 100:.1f}% ({int(late45.sum()):,}/{len(late45):,}) — 현행은 이 경우 공시 전에 값을 씀")
    res = {}
    for P, ff in FS.items():
        f = {**f0, **ff}
        for S in S_NAMES:
            key = f"{S}·{P}"
            log("계산", key)
            Rb = rounds(f, U, C, O, dates, S, is_fin, BACK_START, BACK_END)
            Rf = rounds(f, U, C, O, dates, S, is_fin, FRONT_START, FRONT_END)
            Rb5 = rounds(f, U, C, O, dates, S, is_fin, BACK_START, BACK_END, cost=0.5)
            res[key] = {"back": summ(Rb), "front": summ(Rf), "back05": summ(Rb5)}
            Rb.to_csv(out / f"회차_{S}_{P}_뒤.csv", index=False, encoding="utf-8-sig")
            if S == "S0" and P == "P0":
                from seed.oos_check import back_rounds
                Ro = back_rounds(f, U, C, O, dates, q.PLAN_AXES, "sue", entry="open1")
                d0 = abs(summ(Ro)["e"] - res[key]["back"]["e"])
                notes.append(f"재현 확인: 기존 oos_check(익일 시가) 뒤 기간 순초과와 차이 {d0:.4f}%p" + (" — 일치" if d0 < 1e-6 else " — 불일치(점검 필요)"))
                Rc = rounds(f, U, C, O, dates, S, is_fin, BACK_START, BACK_END, entry="close1")
                res["재현 S0·P0 익일 종가"] = {"back": summ(Rc)}
    base = res["S0·P0"]
    verdicts = {}
    for k, v in res.items():
        if "·P" in k and k != "S0·P0" and "back05" in v:
            verdicts[k] = judge(v, base)
    json.dump({"결과": res, "판정": {k: {"기준": c, "통과": ok} for k, (c, ok) in verdicts.items()}, "메모": notes},
              open(out / "요약.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    L = ["# 점수 방식·공시일 비교 결과", "", "기준·후보는 `00_사전설정.md`(결과 보기 전 고정). 진입 = 신호 다음 거래일 시가, 20거래일 보유, 비용 0.3%.", ""]
    L += [f"- {x}" for x in notes] + [""]
    L.append("| 후보 | 뒤 회수 | 뒤 순초과 | 이긴 비율 | 최근 3년 | 앞 순초과 | 뒤 비용0.5% | 최악 회차 | 상위 중 가격만·재무만·금융업 | 판정 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for k, v in res.items():
        b, fr, b5 = v["back"], v.get("front", {}), v.get("back05", {})
        if "·P" in k:
            S, P = k.split("·")
            nm = f"{k} {S_NAMES[S]} / {P_NAMES[P]}"
        else:
            nm = k
        vd = "기준" if k == "S0·P0" else ("—" if k not in verdicts else ("통과" if verdicts[k][1] else "미달(" + ",".join(x[0] for x, ok in verdicts[k][0].items() if not ok) + ")"))
        mix = f"{sg(b.get('가격만비율'), '%', 1)}·{sg(b.get('재무만비율'), '%', 1)}·{sg(b.get('금융업비율'), '%', 1)}"
        L.append(f"| {nm} | {b.get('n')} | {sg(b.get('e'))} | {sg(b.get('hit'), '%', 1)} | {sg(b.get('recent'))} | "
                 f"{sg(fr.get('e'))} | {sg(b5.get('e'))} | {sg(b.get('worst'))} | {mix} | {vd} |")
    L += ["", "판정 기준(모두 현행 이상): 1 뒤 순초과 · 2 뒤 이긴 비율 · 3 최근 3년 · 4 앞 순초과 · 5 비용 0.5% 뒤 순초과.",
          "같은 자료를 이미 본 사후 비교이며 독립 표본외 검증이 아니다. 생존 편향·최신 정정본 재무·시총 근사는 그대로 남는다."]
    (out / "비교결과.md").write_text("\n".join(L), encoding="utf-8")
    log("끝")
    print("\n".join(L))


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("panel", "info", "fin", "idx"):
        ap.add_argument(f"--{k}", required=True)
    ap.add_argument("--rel", default="")
    ap.add_argument("--out", default="out")
    run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
