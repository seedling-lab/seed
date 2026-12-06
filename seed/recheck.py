"""신규 후보 재검증(POSTBOX 업무 2번) — 뒤집기·기간 나누기·10분위·체결 지연·유동성 상향·회전율 비용·신호 상관·복합안 비교.

판정·반영은 하지 않는다(사용자 결정). 코드·분석·보고서 동작은 바꾸지 않고 결과 보고서만 만든다.
보고서에는 종목 코드·가격을 쓰지 않는다(비율·개수·통계만).
"""
import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

from seed.candidate_check import KEY_TO_CODE, _momentum_rank_corr
from seed.finfactors import NAME_FIN, fin_codes_from_index, fin_factors, load_fin_long, pit_wide
from seed.newfactors import NAME_NEW, new_factors
from seed.quant import COST, H, LIQ, NAME, TOP, candidate_inputs, factors, load_info, load_panel, walk_forward, backtest

FLIP = ["abn_vol", "overnight_mom", "accruals", "asset_growth"]          # 국내에서 t 가 크게 음수였던 4개
LIQ_HI = {"KR": 5e9, "US": 5e7}                                           # 유동성 상향(20일 평균 거래대금)
COSTS = (0.3, 0.5, 0.8)                                                   # 한 번 전부 바꿀 때 왕복 비용(%)
RECENT_YEARS = 5


def label(k):
    neg = k.startswith("-")
    b = k[1:] if neg else k
    if b in KEY_TO_CODE:
        nm = {**NAME_NEW, **NAME_FIN}.get(b, b).split(" ", 1)[-1]
        s = f"{KEY_TO_CODE[b]} {nm}"
    else:
        s = NAME.get(b, b) + "(기존)"
    return s + (" [뒤집음]" if neg else "")


def rebal_dates(index):
    return [index[i] for i in range(252, len(index) - H, H)]


def run_signal(F, U, fwd, dates):
    """신호 하나 → 기간별 (초과수익, 상위 교체 비율). 상위 = 유동성 통과 종목 중 상위 TOP."""
    ex, to, prev = [], [], None
    for d in dates:
        u = U.loc[d] & fwd.loc[d].notna()
        s = F.loc[d][u].dropna() if F is not None else pd.Series(dtype=float)
        if u.sum() < 50 or len(s) < 50:
            ex.append(np.nan)
            to.append(np.nan)
            continue
        r = fwd.loc[d][u]
        top = set(s[s >= s.quantile(1 - TOP)].index)
        ex.append(r[list(top)].mean() - r.mean())
        to.append(1.0 if prev is None else len(top - prev) / max(len(top), 1))
        prev = top
    return pd.Series(ex, index=dates, dtype=float), pd.Series(to, index=dates, dtype=float)


def st(x):
    x = pd.Series(x).dropna()
    n = len(x)
    if n < 2:
        return n, np.nan, np.nan
    return n, x.mean() * 100, x.mean() / (x.std() + 1e-12) * math.sqrt(n)


def thirds(x):
    x = pd.Series(x).dropna()
    k = len(x) // 3
    if k < 2:
        return [np.nan] * 3
    return [x.iloc[:k].mean() * 100, x.iloc[k:2 * k].mean() * 100, x.iloc[2 * k:].mean() * 100]


def recent(x, years=RECENT_YEARS):
    x = pd.Series(x).dropna()
    if not len(x):
        return np.nan
    end = pd.to_datetime(x.index[-1])
    keep = pd.to_datetime(x.index) >= end - pd.DateOffset(years=years)
    return x[keep].mean() * 100


def deciles(F, U, fwd, dates):
    """원래 방향 기준 10분위(10 = 값이 가장 큼)별 평균 초과수익(%)."""
    acc = {b: [] for b in range(1, 11)}
    for d in dates:
        u = U.loc[d] & fwd.loc[d].notna()
        s = F.loc[d][u].dropna()
        if len(s) < 100:
            continue
        r = fwd.loc[d][s.index]
        b = pd.qcut(s.rank(method="first"), 10, labels=False) + 1
        m = r.mean()
        for k, g in r.groupby(b):
            acc[int(k)].append(g.mean() - m)
    return [np.mean(acc[b]) * 100 if acc[b] else np.nan for b in range(1, 11)]


def combo(f, U, d, groups, overlay=None, w_over=0.2):
    """묶음(축) 균등 가중: 축 안 순위 평균 → 축 평균(축의 절반 이상 있는 종목만). overlay 는 값이 50개 이상인 날만 가산."""
    u = U.loc[d]
    axes = []
    for g in groups:
        rk = [f[k].loc[d][u].rank(pct=True) for k in g if k in f]
        if rk:
            axes.append(pd.concat(rk, axis=1).mean(axis=1, skipna=True))
    if not axes:
        return pd.Series(dtype=float)
    A = pd.concat(axes, axis=1)
    need = max(1, math.ceil(A.shape[1] * 0.5))
    sc = A.mean(axis=1, skipna=True).where(A.notna().sum(axis=1) >= need).dropna()
    if overlay and overlay in f:
        o = f[overlay].loc[d][u].dropna()
        if len(o) >= 50:
            orank = o.rank(pct=True).reindex(sc.index)
            sc = sc.where(orank.isna(), (1 - w_over) * sc + w_over * orank)
    return sc


def combo_scores(f, U, dates, groups, overlay=None):
    out = {}
    for d in dates:
        out[d] = combo(f, U, d, groups, overlay)
    return pd.DataFrame(out).T.reindex(columns=U.columns) if out else None


def fmt(v, d=2, pct=True):
    if v is None or not np.isfinite(v):
        return "-"
    v = 0.0 if abs(v) < 1e-12 else v
    s = f"{abs(v):.{d}f}"
    return ("+" if v > 0 else "−" if v < 0 else "") + s + ("%" if pct else "")


def pc(v):
    return f"{v * 100:.0f}%" if v is not None and np.isfinite(v) else "-"


def evaluate(F, U, fwds, dates, Uhi):
    """한 신호(또는 복합 점수)의 모든 점검 한 줄."""
    ex, to = run_signal(F, U, fwds["base"], dates)
    n, m, t = st(ex)
    row = {"n": n, "mean": m, "t": t, "thirds": thirds(ex), "recent": recent(ex), "turnover": to.mean()}
    for c in COSTS:
        row[f"net{c}"] = st(ex - to * c / 100)[1:]
    for name in ("lag1", "open1"):
        e2, _ = run_signal(F, U, fwds[name], dates)
        row[name] = st(e2)[1:]
    e3, _ = run_signal(F, Uhi, fwds["base"], dates)
    row["hi"] = st(e3)
    return row


def run(market, panel, info, fin_dir=None, idx=None, out_md=None):
    mkt = market.upper()
    df = load_panel(panel)
    info_df = load_info(info)
    C, V, R, O, IND, IDXR, MCAP, _ = candidate_inputs(df, info_df)
    C0, V0, base_f, U, _fwd0 = factors(df, mkt)
    U = U.reindex_like(C).fillna(False)
    Uhi = (U & (V.rolling(20, min_periods=15).mean() >= LIQ_HI[mkt])).fillna(False)
    fwds = {
        "base": (C.shift(-H) / C - 1).replace([np.inf, -np.inf], np.nan),
        "lag1": (C.shift(-(H + 1)) / C.shift(-1) - 1).replace([np.inf, -np.inf], np.nan),
    }
    fwds["open1"] = ((C.shift(-(H + 1)) / O.shift(-1) - 1).replace([np.inf, -np.inf], np.nan)
                     if O is not None else fwds["lag1"] * np.nan)

    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update(new_factors(C, V, R, O, IND, IDXR))
    notes = []
    if mkt == "KR" and fin_dir:
        codes = fin_codes_from_index(idx)
        P = pit_wide(load_fin_long(fin_dir, C.columns), C.index, lag_q=45, lag_y=90)
        f.update(fin_factors(P, C, MCAP, IND, codes))
        n_fin = int(IND.reindex(C.columns).isin(codes or set()).sum()) if IND is not None else 0
        notes.append(f"금융업 제외(F14·F15·F17·F19): 금융 업종코드 {len(codes or [])}개, 제외 종목 {n_fin}개"
                     + ("" if codes else " — 업종지수 파일이 없어 빠지지 않음"))
    if mkt == "KR":
        for k in FLIP:
            if k in f:
                f["-" + k] = -f[k]

    dates = rebal_dates(C.index)

    # 1) 모든 신호 기본 + 점검
    if mkt == "KR":
        keys = list(base_f) + [k for _, k in sorted((c, k) for k, c in KEY_TO_CODE.items())] + ["-" + k for k in FLIP]
    else:
        keys = list(base_f) + [k for c, k in sorted((c, k) for k, c in KEY_TO_CODE.items()) if c <= "F13"]
    keys = [k for k in keys if k in f]
    rows = {k: evaluate(f[k], U, fwds, dates, Uhi) for k in keys}

    # 2) 뒤집기 후보 10분위
    dec = {k: deciles(f[k], U, fwds["base"], dates) for k in (FLIP if mkt == "KR" else []) if k in f}

    # 3) 신호 상관
    ck = ["hi52", "fip", "cfo_ev", "sue", "f_score"] if mkt == "KR" else ["mom", "resmom", "ind_adj_mom", "fip"]
    ck = [k for k in ck if k in f]
    corr = _momentum_rank_corr(f, U, pd.Index(dates), ck)

    # 4) 복합안
    if mkt == "KR":
        plans = {"기준: 지금 통과(52주 고점)": ([["hi52"]], None),
                 "안1: 52주 고점+F06 / F17+F19 (2축)": ([["hi52", "fip"], ["cfo_ev", "f_score"]], None),
                 "안2: 안1 + F18 공시 때만 가산": ([["hi52", "fip"], ["cfo_ev", "f_score"]], "sue"),
                 "안3: 52주 고점 / F06 / F19 (3축 각각)": ([["hi52"], ["fip"], ["f_score"]], None)}
    else:
        plans = {"기준: 지금 통과(12-1 모멘텀)": ([["mom"]], None),
                 "안1: 12-1 모멘텀+F07 (1축)": ([["mom", "ind_adj_mom"]], None),
                 "안2: F01+F07 (1축)": ([["resmom", "ind_adj_mom"]], None),
                 "안3: 12-1 모멘텀+F01+F07 (1축)": ([["mom", "resmom", "ind_adj_mom"]], None)}
    prow = {}
    for nm, (g, ov) in plans.items():
        S = combo_scores(f, U, dates, g, ov)
        prow[nm] = evaluate(S, U, fwds, dates, Uhi)

    # 5) 앞날 안 보는 자동 선택(지금 방식) — 기존 신호만 vs 기존+신규 풀(F18 제외: 공시 때만 값이 있어 지금 방식에서는 점수가 끊김)
    wf = {}
    for nm, pool in (("기존 신호만", list(base_f)),
                     ("기존+신규 후보", [k for k in f if k != "sue" and not k.startswith("-")])):
        fp = {k: f[k] for k in pool}
        E, _, _ = backtest(fp, U, fwds["base"])
        W = walk_forward(fp, U, fwds["base"], E)
        x = (W["top"] - W["all"]).dropna() / 100           # 비용 0.3% 이미 뺀 초과
        keys_last = W["keys"].dropna()
        wf[nm] = (st(x), thirds(x), keys_last.iloc[-1] if len(keys_last) else "")

    md = report(mkt, rows, dec, corr, ck, prow, wf, dates, notes)
    if out_md:
        Path(out_md).parent.mkdir(parents=True, exist_ok=True)
        Path(out_md).write_text(md, encoding="utf-8")
    return {"rows": rows, "dec": dec, "corr": corr, "plans": prow, "wf": wf, "md": md}


def report(mkt, rows, dec, corr, ck, prow, wf, dates, notes):
    L = [f"# 신규 후보 재검증 ({mkt}) — POSTBOX 000002", ""]
    L += [f"- 기간: {dates[0]} ~ {dates[-1]} ({len(dates)}회, {H}거래일마다)",
          f"- 초과 = 상위 {TOP * 100:.0f}% 평균 − 유동성 통과 전체 평균(%/회). 순초과 = 초과 − 교체 비율 × 왕복 비용",
          f"- 익일 종가 = 신호 다음 날 종가에 사서 {H}거래일 보유 / 익일 시가 = 다음 날 시가에 삼",
          f"- 대형 = 20일 평균 거래대금 {'50억원' if mkt == 'KR' else '5,000만 달러'} 이상만",
          f"- 3분할 = 유효 기간을 시간순 3등분 / 최근 = 마지막 {RECENT_YEARS}년"]
    L += [f"- {x}" for x in notes]
    L += ["", "## 1. 신호별 점검", "",
          "| 신호 | n | 초과 | t | 3분할(초·중·후) | 최근5년 | 익일종가 초과(t) | 익일시가 초과(t) | 대형 초과(t) | 교체 | 순초과 0.3%(t) | 순초과 0.5% | 순초과 0.8% |",
          "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"]

    def line(nm, r):
        th = " / ".join(fmt(v) for v in r["thirds"])
        return (f"| {nm} | {r['n']} | {fmt(r['mean'])} | {fmt(r['t'], pct=False)} | {th} | {fmt(r['recent'])} | "
                f"{fmt(r['lag1'][0])}({fmt(r['lag1'][1], pct=False)}) | {fmt(r['open1'][0])}({fmt(r['open1'][1], pct=False)}) | "
                f"{fmt(r['hi'][1])}({fmt(r['hi'][2], pct=False)}) | {pc(r['turnover'])} | "
                f"{fmt(r['net0.3'][0])}({fmt(r['net0.3'][1], pct=False)}) | {fmt(r['net0.5'][0])} | {fmt(r['net0.8'][0])} |")
    for k, r in rows.items():
        L.append(line(label(k), r))
    if dec:
        L += ["", "## 2. 뒤집기 후보 10분위 (원래 방향 기준, 10 = 원래 점수가 가장 높음)", "",
              "| 신호 | " + " | ".join(str(b) for b in range(1, 11)) + " |",
              "|---|" + "---:|" * 10]
        for k, v in dec.items():
            L.append(f"| {label(k)} | " + " | ".join(fmt(x) for x in v) + " |")
        L += ["", "> 1분위(원래 점수가 가장 낮음)만 크게 좋고 나머지가 평평하면 '뒤집어 사기'보다 '상위 빼기 필터'가 맞다."]
    L += ["", "## 3. 신호 사이 순위 상관", "", "| | " + " | ".join(label(k) for k in ck) + " |",
          "|---|" + "---:|" * len(ck)]
    for a in ck:
        L.append(f"| {label(a)} | " + " | ".join(
            "1.00" if a == b else fmt(corr.loc[a, b], pct=False) for b in ck) + " |")
    L += ["", "## 4. 복합안 비교 (신호를 고른 것은 전체 기간 결과를 보고 정함 — 후보 비교용)", "",
          "| 안 | n | 초과 | t | 3분할 | 최근5년 | 익일종가 초과(t) | 대형 초과(t) | 교체 | 순초과 0.3%(t) | 순초과 0.8% |",
          "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|"]
    for nm, r in prow.items():
        th = " / ".join(fmt(v) for v in r["thirds"])
        L.append(f"| {nm} | {r['n']} | {fmt(r['mean'])} | {fmt(r['t'], pct=False)} | {th} | {fmt(r['recent'])} | "
                 f"{fmt(r['lag1'][0])}({fmt(r['lag1'][1], pct=False)}) | {fmt(r['hi'][1])}({fmt(r['hi'][2], pct=False)}) | "
                 f"{pc(r['turnover'])} | {fmt(r['net0.3'][0])}({fmt(r['net0.3'][1], pct=False)}) | {fmt(r['net0.8'][0])} |")
    L += ["", "## 5. 앞날 안 보는 자동 선택 (지금 보고서 방식, 비용 0.3% 매회 차감)", "",
          "| 후보 풀 | n | 초과 | t | 3분할 | 마지막 선택 신호 |", "|---|---:|---:|---:|---|---|"]
    for nm, ((n, m, t), th, kl) in wf.items():
        sel = ", ".join(label(k) for k in kl.split(",") if k) or "-"
        L.append(f"| {nm} | {n} | {fmt(m)} | {fmt(t, pct=False)} | {' / '.join(fmt(v) for v in th)} | {sel} |")
    L += ["", "## 6. 한계", "",
          "- 현재 상장 종목 목록 기준(상장폐지 종목 없음) — 생존 편향 크기는 이 자료로 잴 수 없다. 대형·최근5년 열은 민감도 확인용.",
          "- 업종·상장주식수는 지금 한 장(과거 변화 없음). 시총은 근사.",
          "- 교체 비율은 상위 10% 구성 변화(동일가중 가정). 실제 체결 충격은 반영 안 함.",
          "- 뒤집음은 결과를 본 뒤 고른 4개 — 여러 번 시도한 것이므로 t 기준을 높게(>3) 보고 3분할이 모두 같은 부호인지 봐야 한다.",
          ""]
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description="신규 후보 재검증")
    p.add_argument("market", type=str.upper, choices=["KR", "US"])
    p.add_argument("--panel", required=True)
    p.add_argument("--info", required=True)
    p.add_argument("--fin", default=None)
    p.add_argument("--idx", default=None)
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    run(a.market, a.panel, a.info, a.fin, a.idx, a.out)


if __name__ == "__main__":
    main()
