"""읽기 전용 시험: 국내 새 점수에서 가격 기록이 짧은 종목(신규 상장)이 어떻게 점수를 받는지 본다.
점수 계산은 quant.analyze 와 똑같이(quant.kr_plan_inputs·recheck.combo 방식) 하고, 값은 바꾸지 않는다.
로그에는 개수·비율·순위만 찍는다(가격·금액 없음)."""
import argparse
import math

import numpy as np
import pandas as pd

from . import quant as Q
from .recheck import combo


def axes_of(f, U, d, groups=Q.PLAN_AXES):
    u = U.loc[d]
    out = []
    for g in groups:
        rk = [f[k].loc[d][u].rank(pct=True) for k in g if k in f]
        out.append(pd.concat(rk, axis=1).mean(axis=1, skipna=True))
    return pd.concat(out, axis=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", required=True)
    ap.add_argument("--info")
    ap.add_argument("--fin")
    ap.add_argument("--idx")
    ap.add_argument("--code", default="")
    a = ap.parse_args()
    df = Q.load_panel(a.panel)
    df = df[df["date"] >= Q.START["KR"]]
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]
    df = df[df["date"] <= full.index[-1]]
    C, V, f, U, fwd = Q.factors(df, "KR")
    pf, why = Q.kr_plan_inputs(df, C, a.info, a.fin, a.idx)
    if pf is None:
        print("새 방식 입력 없음:", why)
        return
    plan = {**f, **pf}
    d = C.index[-1]
    print("기준일", d, "· 유니버스", int(U.loc[d].sum()))
    sc, ex = Q.plan_score(plan, U, d)
    sc = sc.sort_values(ascending=False)
    A = axes_of(plan, U, d)
    print("오늘 점수 매겨진 종목", len(sc), "· 야간 상위10% 제외", len(ex))
    one1 = A[0].isna() & A[1].notna()
    one2 = A[1].isna() & A[0].notna()
    print("가격축 없음·재무축만", int(one1.sum()), "· 재무축 없음·가격축만", int(one2.sum()), "· 두 축 다", int((A[0].notna() & A[1].notna()).sum()))
    top20 = list(sc.head(20).index)
    top100 = list(sc.head(100).index)
    only = set(A.index[one1 | one2])
    print("상위 20 중 한 축만으로 점수 받은 종목", len([c for c in top20 if c in only]), "· 상위 100 중", len([c for c in top100 if c in only]))
    # 가격 기록 길이
    cnt = C.notna().sum()
    print("가격 기록 일수: 252일 미만 종목(유니버스 안)", int((cnt[U.loc[d][U.loc[d]].index] < 252).sum()))
    if a.code and a.code in C.columns:
        c = a.code
        print(f"[대상] 가격 기록 {int(cnt[c])}일 · 유니버스 안 {bool(U.loc[d].get(c, False))} · 오늘 순위 {list(sc.index).index(c) + 1 if c in sc.index else '없음'} / {len(sc)}")
        for k in ("hi52", "fip", "cfo_ev", "f_score", "sue", "overnight_mom", "mom"):
            v = plan[k].loc[d].get(c, np.nan) if k in plan else np.nan
            print(f"  {k}: {'없음(NaN)' if not np.isfinite(v) else '있음'}")
        u = U.loc[d]
        for k in ("hi52", "fip", "cfo_ev", "f_score", "sue"):
            r = plan[k].loc[d][u].dropna().rank(pct=True)
            if c in r.index:
                print(f"  {k} 순위 백분위 {r[c] * 100:.0f}% (값 있는 종목 {len(r)}개 중)")
        print("  축1(가격 힘) =", "없음" if not np.isfinite(A.loc[c, 0]) else f"{A.loc[c, 0] * 100:.0f}", "· 축2(재무) =", "없음" if not np.isfinite(A.loc[c, 1]) else f"{A.loc[c, 1] * 100:.0f}",
              "· 최종 점수", f"{sc[c] * 100:.0f}" if c in sc.index else "없음")
    # 과거: 매 시점 상위 10% 중 한 축만 있는 비율과 그 성적(참고, 비용 0.3% 뺌)
    rows = []
    E, _, _ = Q.backtest(f, U, fwd)
    for dd in E.index:
        s, _ = Q.plan_score(plan, U, dd)
        r = fwd.loc[dd][U.loc[dd]].dropna()
        s = s[s.index.isin(r.index)]
        if len(s) < 50:
            continue
        top = s[s >= s.quantile(0.9)].index
        Ad = axes_of(plan, U, dd)
        single = [c for c in top if c in Ad.index and (Ad.loc[c].isna().any())]
        both = [c for c in top if c not in single]
        rows.append((len(top), len(single), r[single].mean() * 100 if single else np.nan, r[both].mean() * 100 if both else np.nan, r.mean() * 100))
    t = pd.DataFrame(rows, columns=["n", "single", "r_single", "r_both", "r_all"])
    print("과거", len(t), "회 · 상위 10% 중 한 축만 있는 종목 비율(평균)", f"{(t['single'].sum() / t['n'].sum()) * 100:.1f}%")
    print("한 축만 있는 종목이 상위에 든 회차", int((t["single"] > 0).sum()))
    m = t.dropna(subset=["r_single"])
    print("한 축만: 회당 평균 %.2f%% (회차 %d) · 두 축 모두: %.2f%% · 전체 평균 %.2f%%  [비용 안 뺌]" % (m["r_single"].mean(), len(m), t["r_both"].mean(), t["r_all"].mean()))


if __name__ == "__main__":
    main()
