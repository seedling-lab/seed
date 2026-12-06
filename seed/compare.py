"""POSTBOX 업무 4번 — 국내 복합안1·안2 같은 규칙 비교 + 맨 위 10% 빼기 시험(F05·F10·F15·F16).

사용자 결정(12-06): 안2를 만들되 안1도 나란히 계산, 빼기는 시험만. 분석·보고서 동작은 바꾸지 않고 결과 보고서만 만든다.
보고서에는 종목 코드·가격을 쓰지 않는다(비율·개수·통계만).

같은 규칙(안1·안2 공통)
- 축 균등: 축 안 순위 평균 → 축 평균, 축의 절반 이상 값이 있는 종목만(2축이면 1축만 있어도 들어감).
- 금융업: F17·F19 와 똑같이 F18 도 금융업은 값 없음(덧붙이지 않음). 업종지수 파일이 없으면 금융 제외 없음.
- F18 이 없는 종목은 빠지지 않고 안1 점수 그대로. F18 은 그날 값이 50개 이상일 때만 덧붙임.
- 동점: 순위는 평균 순위, 상위 10% 경계 동점은 모두 포함.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from seed import recheck as rc
from seed.finfactors import fin_codes_from_index, fin_factors, load_fin_long, pit_wide
from seed.newfactors import new_factors
from seed.quant import H, TOP, candidate_inputs, factors, load_info, load_panel

EXCL = ["abn_vol", "overnight_mom", "accruals", "asset_growth"]      # F05·F10·F15·F16
SURV_WARN = {"accruals", "asset_growth"}                             # 상장폐지 누락 착시 위험
WEIGHTS = (0.1, 0.2, 0.3)
AXES = [["hi52", "fip"], ["cfo_ev", "f_score"]]


def run_pick(S, Upick, Ubench, fwd, dates):
    """점수 S 의 상위 TOP 을 Upick 안에서 고르고, 초과는 Ubench(원래 유동성 통과 전체) 평균 대비."""
    ex, to, prev = [], [], None
    for d in dates:
        ub = Ubench.loc[d] & fwd.loc[d].notna()
        up = Upick.loc[d] & ub
        s = S.loc[d][up].dropna() if S is not None and d in S.index else pd.Series(dtype=float)
        if ub.sum() < 50 or len(s) < 50:
            ex.append(np.nan)
            to.append(np.nan)
            continue
        r = fwd.loc[d]
        top = set(s[s >= s.quantile(1 - TOP)].index)
        ex.append(r[list(top)].mean() - r[ub].mean())
        to.append(1.0 if prev is None else len(top - prev) / max(len(top), 1))
        prev = top
    return pd.Series(ex, index=dates, dtype=float), pd.Series(to, index=dates, dtype=float)


def evaluate(S, Upick, U, fwds, dates, Uhi, mask=None):
    """mask(빼기 대상, True=뺌)가 있으면 고르는 범위에서만 뺀다. 비교 기준(전체 평균)은 그대로."""
    keep = (~mask).reindex_like(U).fillna(True) if mask is not None else None
    up = (Upick & keep) if keep is not None else Upick
    uph = (Uhi & keep) if keep is not None else Uhi
    ex, to = run_pick(S, up, U, fwds["base"], dates)
    n, m, t = rc.st(ex)
    row = {"n": n, "mean": m, "t": t, "thirds": rc.thirds(ex), "recent": rc.recent(ex), "turnover": to.mean(), "ex": ex}
    for c in rc.COSTS:
        row[f"net{c}"] = rc.st(ex - to * c / 100)[1:]
    e2, _ = run_pick(S, up, U, fwds["lag1"], dates)
    row["lag1"] = rc.st(e2)[1:]
    e3, _ = run_pick(S, uph, Uhi, fwds["base"], dates)
    row["hi"] = rc.st(e3)
    return row


def top_mask(F, U, dates):
    """날짜별 신호 F 의 맨 위 10%(유동성 통과 종목 안) = True."""
    out = {}
    for d in dates:
        s = F.loc[d][U.loc[d]].dropna()
        m = pd.Series(False, index=U.columns)
        if len(s) >= 50:
            m[s[s >= s.quantile(1 - TOP)].index] = True
        out[d] = m
    return pd.DataFrame(out).T


def overlay_days(f, U, dates, key="sue", need=50):
    return [d for d in dates if key in f and f[key].loc[d][U.loc[d]].notna().sum() >= need]


def run(panel, info, fin_dir=None, idx=None, out_md=None):
    df = load_panel(panel)
    info_df = load_info(info)
    C, V, R, O, IND, IDXR, MCAP, _ = candidate_inputs(df, info_df)
    _, _, base_f, U, _ = factors(df, "KR")
    U = U.reindex_like(C).fillna(False)
    Uhi = (U & (V.rolling(20, min_periods=15).mean() >= rc.LIQ_HI["KR"])).fillna(False)
    fwds = {"base": (C.shift(-H) / C - 1).replace([np.inf, -np.inf], np.nan),
            "lag1": (C.shift(-(H + 1)) / C.shift(-1) - 1).replace([np.inf, -np.inf], np.nan)}
    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update(new_factors(C, V, R, O, IND, IDXR))
    notes = []
    codes = None
    if fin_dir:
        codes = fin_codes_from_index(idx)
        P = pit_wide(load_fin_long(fin_dir, C.columns), C.index, lag_q=45, lag_y=90)
        f.update(fin_factors(P, C, MCAP, IND, codes))
        if codes and IND is not None and "sue" in f:
            is_fin = IND.reindex(C.columns).isin(codes)
            f["sue"] = f["sue"].loc[:, ~is_fin.values].reindex(columns=C.columns)
            notes.append(f"금융업 제외(F17·F18·F19 같은 규칙): 금융 업종코드 {len(codes)}개, 제외 종목 {int(is_fin.sum())}개")
        elif not codes:
            notes.append("업종지수 파일이 없어 금융업 제외 없음")
    else:
        notes.append("재무 자료 없음 — F15~F19 없이 계산(시험용)")
    dates = rc.rebal_dates(C.index)

    # ② 복합안 비교
    plans = {"현재: 52주 고점": ([["hi52"]], None, 0.2), "안1: 2축": (AXES, None, 0.2)}
    for w in WEIGHTS:
        plans[f"안2: 안1 + F18 {w * 100:.0f}%"] = (AXES, "sue", w)
    scores, prow = {}, {}
    for nm, (g, ov, w) in plans.items():
        S = pd.DataFrame({d: rc.combo(f, U, d, g, ov, w) for d in dates}).T.reindex(columns=U.columns)
        scores[nm] = S
        prow[nm] = evaluate(S, U, U, fwds, dates, Uhi)
    od = overlay_days(f, U, dates)
    a1, a2 = "안1: 2축", "안2: 안1 + F18 20%"
    on = {nm: rc.st(prow[nm]["ex"].reindex(od))[1:] for nm in (a1, a2)} if od else {}
    off = [d for d in dates if d not in set(od)]
    offd = {nm: rc.st(prow[nm]["ex"].reindex(off))[1:] for nm in (a1, a2)} if od else {}
    diff = (prow[a2]["ex"] - prow[a1]["ex"]).reindex(od).dropna() if od else pd.Series(dtype=float)

    # ④ 빼기 시험
    ex_rows = {}
    bases = ["현재: 52주 고점", a2]
    for k in EXCL:
        if k not in f:
            continue
        M = top_mask(f[k], U, dates)
        for b in bases:
            ex_rows[(k, b)] = evaluate(scores[b], U, U, fwds, dates, Uhi, mask=M)

    md = report(prow, on, offd, diff, len(od), ex_rows, bases, dates, notes)
    if out_md:
        Path(out_md).parent.mkdir(parents=True, exist_ok=True)
        Path(out_md).write_text(md, encoding="utf-8")
    return {"plans": prow, "excl": ex_rows, "overlay_days": len(od), "md": md}


US_EXCL = ["indmom", "max_ret", "skew60", "overnight_mom"]            # F02·F04·F09·F10 (미국에서 t 가 음수였던 4개)
US_BASES = {"현재: 12-1 모멘텀": [["mom"]], "12-1 모멘텀+F07 (1축)": [["mom", "ind_adj_mom"]]}


def run_us(panel, info, out_md=None):
    """미국 맨 위 10% 빼기 시험(POSTBOX 000005). 미국은 t 가 크게 음수인 신호가 없어(−1.2 이상) 기대가 작은 시험."""
    df = load_panel(panel)
    info_df = load_info(info)
    C, V, R, O, IND, IDXR, MCAP, _ = candidate_inputs(df, info_df)
    _, _, base_f, U, _ = factors(df, "US")
    U = U.reindex_like(C).fillna(False)
    Uhi = (U & (V.rolling(20, min_periods=15).mean() >= rc.LIQ_HI["US"])).fillna(False)
    fwds = {"base": (C.shift(-H) / C - 1).replace([np.inf, -np.inf], np.nan),
            "lag1": (C.shift(-(H + 1)) / C.shift(-1) - 1).replace([np.inf, -np.inf], np.nan)}
    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update(new_factors(C, V, R, O, IND, IDXR))
    dates = rc.rebal_dates(C.index)
    scores = {nm: pd.DataFrame({d: rc.combo(f, U, d, g) for d in dates}).T.reindex(columns=U.columns)
              for nm, g in US_BASES.items()}
    base_rows = {nm: evaluate(S, U, U, fwds, dates, Uhi) for nm, S in scores.items()}
    ex_rows = {}
    for k in US_EXCL:
        if k not in f:
            continue
        M = top_mask(f[k], U, dates)
        for nm, S in scores.items():
            ex_rows[(k, nm)] = evaluate(S, U, U, fwds, dates, Uhi, mask=M)
    from seed.recheck import label
    L = ["# 미국 맨 위 10% 빼기 시험 — POSTBOX 000005", "",
         f"- 기간: {dates[0]} ~ {dates[-1]} ({len(dates)}회, {H}거래일마다). 초과 = 상위 {TOP * 100:.0f}% 평균 − 유동성 통과 전체 평균(%/회)",
         "- 빼기 대상 = 미국 검증에서 t 가 음수였던 F02·F04·F09·F10(모두 t −1.2 이상이라 우연과 구분하기 어려움). 시험만, 점수·보고서 반영 안 함.",
         "- 마지막 열 = 빼기 전보다 비용 0.3% 뒤 성적이 얼마나 달라졌나(+면 빼기가 도움).", "",
         HEAD[0] + " 빼기 효과 |", HEAD[1] + "---:|"]
    for nm, r0 in base_rows.items():
        L.append(_row(f"**{nm} (빼기 없음)**", r0))
        for (k, b), r in ex_rows.items():
            if b == nm:
                L.append(_row(f"{nm} − {label(k)} 위10%", r, r0))
    L += ["", "## 주의", "",
          "- 빼기 대상·기준은 결과를 본 뒤 정한 것. 효과가 ±0.05%p 안쪽이면 우연과 구분하기 어려움.",
          "- 현재 상장 종목 목록 기준(상장폐지 종목 없음, 생존 편향).", ""]
    md = "\n".join(L)
    if out_md:
        Path(out_md).parent.mkdir(parents=True, exist_ok=True)
        Path(out_md).write_text(md, encoding="utf-8")
    return {"base": base_rows, "excl": ex_rows, "md": md}


def _row(nm, r, base=None):
    th = " / ".join(rc.fmt(v) for v in r["thirds"])
    d = "" if base is None else f" | {rc.fmt(r['net0.3'][0] - base['net0.3'][0])}"
    return (f"| {nm} | {r['n']} | {rc.fmt(r['mean'])} | {rc.fmt(r['t'], pct=False)} | {th} | {rc.fmt(r['recent'])} | "
            f"{rc.fmt(r['lag1'][0])} | {rc.fmt(r['hi'][1])} | {rc.pc(r['turnover'])} | "
            f"{rc.fmt(r['net0.3'][0])}({rc.fmt(r['net0.3'][1], pct=False)}) | {rc.fmt(r['net0.8'][0])}{d} |")


HEAD = ("| 안 | n | 초과 | t | 3분할(초·중·후) | 최근5년 | 하루 늦게 | 큰 종목 | 교체 | 비용0.3% 뒤(t) | 비용0.8% 뒤 |",
        "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|")


def report(prow, on, offd, diff, n_od, ex_rows, bases, dates, notes):
    from seed.recheck import label
    L = ["# 복합안 비교·빼기 시험 (국내) — POSTBOX 000004", "",
         f"- 기간: {dates[0]} ~ {dates[-1]} ({len(dates)}회, {H}거래일마다). 초과 = 상위 {TOP * 100:.0f}% 평균 − 유동성 통과 전체 평균(%/회)",
         "- 안1 = (52주 고점+F06) / (F17+F19) 2축 균등. 안2 = 안1 + F18(그날 값 50개 이상일 때만, 비중 10·20·30%)",
         "- 안1·안2 같은 규칙: F18 없는 종목은 안1 점수 그대로, 금융업은 F17·F18·F19 모두 값 없음, 동점은 평균 순위"]
    L += [f"- {x}" for x in notes]
    L += ["", "## 1. 복합안 비교 (같은 규칙)", "", *HEAD]
    L += [_row(nm, r) for nm, r in prow.items()]
    if on:
        a1, a2 = list(on)
        L += ["", f"### F18 이 붙은 날만 따로 ({n_od}회 / 전체 {len(dates)}회)", "",
              "| 구간 | 안1 초과(t) | 안2 20% 초과(t) |", "|---|---:|---:|",
              f"| F18 붙은 날 | {rc.fmt(on[a1][0])}({rc.fmt(on[a1][1], pct=False)}) | {rc.fmt(on[a2][0])}({rc.fmt(on[a2][1], pct=False)}) |",
              f"| 안 붙은 날 | {rc.fmt(offd[a1][0])}({rc.fmt(offd[a1][1], pct=False)}) | {rc.fmt(offd[a2][0])}({rc.fmt(offd[a2][1], pct=False)}) |"]
        n, m, t = rc.st(diff)
        L += ["", f"- 붙은 날 안2 − 안1 차이: {rc.fmt(m)}/회 (t {rc.fmt(t, pct=False)}, {n}회). "
              "안 붙은 날은 두 안이 같은 점수라 차이 0이 정상."]
    L += ["", "## 2. 맨 위 10% 빼기 시험 (시험만, 점수·보고서 반영 안 함)", "",
          "- 방법: 고르기 전에 그 신호 맨 위 10% 종목을 후보에서 뺀 뒤 상위 10%를 고름. 비교 기준(전체 평균)은 빼지 않은 그대로.",
          "- 마지막 열 = 빼기 전보다 비용 0.3% 뒤 성적이 얼마나 달라졌나(+면 빼기가 도움).", "",
          HEAD[0] + " 빼기 효과 |", HEAD[1] + "---:|"]
    for b in bases:
        L.append(_row(f"**{b} (빼기 없음)**", prow[b]))
        for (k, bb), r in ex_rows.items():
            if bb == b:
                warn = " ⚠" if k in SURV_WARN else ""
                L.append(_row(f"{b} − {label(k)} 위10%{warn}", r, prow[b]))
    L += ["", "## 3. 주의", "",
          "- ⚠ F15·F16: 상장폐지 종목이 자료에 없어(생존 편향) 빼기 효과가 실제보다 좋아 보일 수 있음.",
          "- 안1·안2 신호 구성은 결과를 본 뒤 정한 것 — 실제 성적은 이보다 낮을 수 있음. 3분할이 모두 같은 부호인지 볼 것.",
          "- 빼기 대상 4개도 결과를 본 뒤 고름. 효과가 작으면(±0.05%p 안쪽) 우연과 구분하기 어려움.",
          "- 교체 비율은 상위 10% 구성 변화(동일가중). 실제 체결 충격은 반영 안 함.", ""]
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description="복합안 비교·빼기 시험")
    p.add_argument("--market", default="KR", type=str.upper, choices=["KR", "US"])
    p.add_argument("--panel", required=True)
    p.add_argument("--info", required=True)
    p.add_argument("--fin", default=None)
    p.add_argument("--idx", default=None)
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if a.market == "US":
        run_us(a.panel, a.info, a.out)
    else:
        run(a.panel, a.info, a.fin, a.idx, a.out)


if __name__ == "__main__":
    main()
