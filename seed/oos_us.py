"""미국 점수(12-1개월 모멘텀) 기간 나눠 검증 — POSTBOX 000013. 나루 설계서(2_결과-나루/01_검증설계.md)를 그대로 따른다.

앞 기간(2017~2021, 청산까지 2021-12-31 안)에서 18개 신호를 다시 판정하고, 뒤 기간(2022-01~2026-10, 청산까지 2026-10-31 안)에
지금 점수(mom 하나)를 그대로 대어 본다. 합격 기준(결과 보기 전 고정): 순초과 평균 ≥ +0.30%p · 이긴 회차 ≥ 55% · 최근 3년 순초과 > 0.

- 주 시험 A: mom 고정. 신호일 d 종가까지 정보로 고르고(뒤 수익 결측으로 후보를 줄이지 않음), d+1 종가에 사서 d+21 종가에 판다.
  비교군 = 그날 유동성 통과 전체. 회당 비용 0.3% 전액. e = 100×(a−b) − 0.30.
- 결측 규칙(12번 교훈): 선택군·전체군 중 한 종목이라도 진입/청산 가격이 없으면 그 회차는 공식 집계에서 뺀다(valid_complete).
  관측값만 평균한 결과(valid_observed)는 참고 열로만 둔다.
- 보조(참고): 관측 평균 · B 기존5 앞 고정 · B 확장18 앞 고정 · 기존 같은 날 종가 재현 · 익일 시가 · 교체비용 · 비용 0.5/0.8 · 대형 · walk_forward 전기간 재현.
- 운영 보고서·추천기록은 건드리지 않는다. 결과에는 종목 코드·가격을 쓰지 않는다(개수·비율·통계만).
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

from seed import quant as q
from seed.candidate_check import KEY_TO_CODE, NEW_KEYS, _judge, _momentum_rank_corr, _stability
from seed.newfactors import NAME_NEW, new_factors

FRONT_START, FRONT_END = "2017-01-01", "2021-12-31"
BACK_START, BACK_END = "2022-01-01", "2026-10-31"
RECENT_START = "2023-11-01"
COST = 0.30
PASS_MEAN, PASS_HIT = 0.30, 55.0
LIQ_HI = 5e7                 # 대형 보조: 20일 평균 거래대금 5,000만 달러 이상
BASE_KEYS = ["mom", "hi52", "rev5", "lowvol", "trend"]
ALL_KEYS = BASE_KEYS + NEW_KEYS
TOP = q.TOP


def _f(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if np.isfinite(x) else None


def tstat(e):
    e = pd.Series(e).dropna()
    return e.mean() / (e.std() + 1e-12) * np.sqrt(len(e)) if len(e) >= 2 else np.nan


def p_two(t, n):
    """양측 t 검정 p(참고). scipy 가 없으면 정규 근사."""
    if not (np.isfinite(t) and n >= 2):
        return 1.0
    try:
        from scipy import stats as ss
        return float(2 * ss.t.sf(abs(t), n - 1))
    except Exception:
        return float(math.erfc(abs(t) / math.sqrt(2)))


def holm(ps):
    """Holm 보정(18개를 한 가족으로). 입력 dict → dict."""
    items = sorted(ps.items(), key=lambda kv: kv[1])
    m, out, run = len(items), {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        out[k] = run
    return out


def wilson(k, n, z=1.96):
    if n <= 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (100 * (c - h), 100 * (c + h))


def name(k):
    if k in KEY_TO_CODE:
        return f"{KEY_TO_CODE[k]} " + NAME_NEW.get(k, k).split(" ", 1)[-1]
    return q.NAME.get(k, k) + "(기존)"


# ───────── 앞 기간 ─────────
def front_dates(dates):
    """앞 판정에 쓰는 신호일: 기존 격자(252번째부터 20일마다) 중 신호일 ≥ 앞 시작, 같은 날 종가 기준 청산(d+20) ≤ 앞 끝."""
    out = []
    for i in range(252, len(dates) - q.H, q.H):
        if dates[i] >= FRONT_START and dates[i + q.H] <= FRONT_END:
            out.append(dates[i])
    return out


def front_judge(f, U, fwd, dates):
    """앞 기간 신호 판정(기존 quant.backtest 그대로: 비용 전, 같은 날 종가→20거래일 뒤 종가, 미래 수익 있는 종목만)."""
    E, _, _ = q.backtest({k: f[k] for k in ALL_KEYS if k in f}, U, fwd)
    keep = front_dates(dates)
    E = E.loc[[d for d in E.index if d in set(keep)]]
    rows, ps = {}, {}
    for k in ALL_KEYS:
        if k not in E:
            rows[k] = {"n": 0, "예정": len(keep), "mean": None, "hit": None, "t": None, "h1": None, "h2": None,
                       "stab": "-", "verdict": "미계산"}
            ps[k] = 1.0
            continue
        s = E[k].dropna()
        st = q.stats(s)
        mid = len(s) // 2
        h1 = q.stats(s.iloc[:mid])["mean"] if mid >= 2 else np.nan
        h2 = q.stats(s.iloc[mid:])["mean"] if len(s) - mid >= 2 else np.nan
        v = _judge(st["mean"], st["t"]) if st["n"] >= 2 else "미판정"
        rows[k] = {"n": int(st["n"]), "예정": len(keep), "mean": _f(st["mean"]), "hit": _f(st["hit"]), "t": _f(st["t"]),
                   "h1": _f(h1), "h2": _f(h2), "stab": _stability(h1, h2), "verdict": v,
                   "first": s.index[0] if len(s) else None, "last": s.index[-1] if len(s) else None}
        ps[k] = p_two(st["t"], st["n"])
    hp = holm(ps)
    for k in rows:
        rows[k]["p"] = _f(ps[k])
        rows[k]["p_holm"] = _f(hp[k])
    span = (keep[0], keep[-1]) if keep else ("", "")
    return rows, span, E


def front_complete_diag(f, U, C, dates, keys):
    """앞 기간 진단(참고): 신호일 집합 고정, 같은 날 종가→20일 뒤 종가, 양군 결측 0 회차만. B 선택에는 안 씀."""
    out = {}
    for k in keys:
        if k not in f:
            continue
        es = []
        for i in range(252, len(dates) - q.H, q.H):
            d = dates[i]
            if d < FRONT_START or dates[i + q.H] > FRONT_END:
                continue
            u = U.loc[d]
            sc = f[k].loc[d][u].replace([np.inf, -np.inf], np.nan).dropna()
            bench = u[u].index
            if len(sc) < 50 or len(bench) < 50:
                continue
            top = sc[sc >= sc.quantile(1 - TOP)].index
            r = (C.iloc[i + q.H] / C.iloc[i] - 1).replace([np.inf, -np.inf], np.nan)
            ok = (C.iloc[i] > 0) & (C.iloc[i + q.H] > 0)
            r = r.where(ok)
            rt, rb = r.reindex(top), r.reindex(bench)
            if rt.isna().any() or rb.isna().any():
                continue
            es.append(rt.mean() - rb.mean())
        st = q.stats(es)
        out[k] = {"n": int(st["n"]), "mean": _f(st["mean"]), "t": _f(st["t"])}
    return out


# ───────── 뒤 기간 ─────────
def make_scorer(f, keys):
    """신호 목록 → 그날 점수 함수. 한 개면 그 신호 값, 여러 개면 quant.score(일자 백분위 순위 동일가중, 모두 유효한 종목만)."""
    if not keys:
        return None
    if len(keys) == 1:
        k = keys[0]
        return lambda U, d: f[k].loc[d][U.loc[d]].replace([np.inf, -np.inf], np.nan).dropna()
    return lambda U, d: q.score(f, U, d, keys)


def back_rounds(scorer, U, C, O, dates, *, entry="close1", cost=COST, Upick=None, turnover=False, label=""):
    """뒤 기간 회차별 결과. 선택은 신호일에 고정. 결측은 대체·재선정하지 않고 기록만 한다.
    공식 플래그 valid_complete = 후보·전체 50개 이상 & 선택결측 0 & 전체결측 0 & a,b,e 유한."""
    Upick = U if Upick is None else Upick
    rows, prev = [], None
    n = len(dates)
    for i in range(252, n - q.H, q.H):
        d = dates[i]
        if i + 1 + q.H >= n or d < BACK_START or dates[i + 1 + q.H] > BACK_END:
            continue
        rec = {"신호일": d, "진입일": dates[i + 1], "청산일": dates[i + 1 + q.H], "선택신호": label}
        bench = U.loc[d][U.loc[d]].index
        sc = scorer(Upick, d) if scorer is not None else pd.Series(dtype=float)
        rec.update({"후보수": len(sc), "전체수": len(bench)})
        if len(sc) < 50 or len(bench) < 50:
            rows.append({**rec, "valid_candidates": 0, "valid_complete": 0, "valid_observed": 0,
                         "제외이유": "후보·전체 50개 미만" if scorer is not None else "선택 신호 없음"})
            continue
        top = list(sc[sc >= sc.quantile(1 - TOP)].index)
        buy = C.iloc[i + 1] if entry == "close1" else O.iloc[i + 1]
        sell = C.iloc[i + 1 + q.H]
        ok = (buy > 0) & (sell > 0)
        r = (sell / buy - 1).where(ok).replace([np.inf, -np.inf], np.nan)
        rt, rb = r.reindex(top), r.reindex(bench)
        c = cost
        tr = None
        if turnover:
            tr = 1.0 if prev is None else len(set(top) - prev) / max(len(top), 1)
            c = cost * tr
        prev = set(top)
        sm, um = int(rt.isna().sum()), int(rb.isna().sum())
        ao, bo = rt.mean(), rb.mean()
        obs = bool(np.isfinite(ao) and np.isfinite(bo))
        comp = obs and sm == 0 and um == 0
        why = "" if comp else ("양군 결측" if sm and um else ("선택군 결측" if sm else ("전체군 결측" if um else "평균 불가")))
        row = {**rec, "선택수": len(top), "선택결측": sm, "전체결측": um, "valid_candidates": 1,
               "valid_complete": int(comp), "valid_observed": int(obs), "제외이유": why, "비용": c, "교체율": tr,
               "a_obs": ao * 100 if obs else np.nan, "b_obs": bo * 100 if obs else np.nan,
               "e_obs": (ao - bo) * 100 - c if obs else np.nan}
        if comp:
            row.update({"a": ao * 100, "b": bo * 100, "e": (ao - bo) * 100 - c})
        rows.append(row)
    return pd.DataFrame(rows)


def same_day_rounds(U, fwd, f, dates, key="mom", lo=None, hi=None):
    """기존 보고서 방식 재현(같은 날 종가, 20일 뒤 수익 있는 종목만 후보 — 판정에는 안 씀). 비용 0.3% 차감."""
    rows = []
    for i in range(252, len(dates) - q.H, q.H):
        d = dates[i]
        if (lo and d < lo) or (hi and dates[i + q.H] > hi):
            continue
        u = U.loc[d] & fwd.loc[d].notna()
        if u.sum() < 50:
            continue
        r = fwd.loc[d][u]
        s = f[key].loc[d][u].dropna()
        if len(s) < 50:
            continue
        top = s[s >= s.quantile(1 - TOP)].index
        a, b = r[top].mean(), r.mean()
        rows.append({"신호일": d, "청산일": dates[i + q.H], "valid_complete": 1, "a": a * 100, "b": b * 100,
                     "비용": COST, "e": (a - b) * 100 - COST})
    return pd.DataFrame(rows)


def wf_rounds(f, U, fwd, keys):
    """기존 walk_forward 그대로(전기간·같은 날 종가·비용 0.3% 차감 — 재현용)."""
    sub = {k: f[k] for k in keys if k in f}
    E, _, _ = q.backtest(sub, U, fwd)
    w = q.walk_forward(sub, U, fwd, E).dropna(subset=["top"])
    return pd.DataFrame({"신호일": w.index, "valid_complete": 1, "a": w["top"] + q.COST, "b": w["all"], "비용": q.COST,
                         "e": w["top"] - w["all"], "선택신호": w["keys"]})


def summarize(R, flag="valid_complete", col="e"):
    if R is None or not len(R):
        return {"n": 0, "예정": 0}
    v = R[R[flag] == 1] if flag in R else R
    if col not in v or not len(v):
        return {"n": 0, "예정": int(len(R)), "관측": int(R["valid_observed"].sum()) if "valid_observed" in R else 0}
    if flag == "valid_complete" and "선택결측" in v:
        assert (v["선택결측"] == 0).all() and (v["전체결측"] == 0).all(), "공식 집계에 결측 회차가 섞임"
    sfx = "_obs" if col == "e_obs" else ""
    a, b, e = v.get("a" + sfx), v.get("b" + sfx), v[col]
    e = e.astype(float)
    rec = e[v["신호일"] >= RECENT_START]
    wins = int((e > 0).sum())
    lo, hi = wilson(wins, len(e))
    return {"n": int(len(e)), "예정": int(len(R)), "관측": int(R["valid_observed"].sum()) if "valid_observed" in R else int(len(R)),
            "a": _f(a.mean()), "b": _f(b.mean()), "raw": _f((a - b).mean()), "비용": _f(v["비용"].mean()),
            "e": _f(e.mean()), "se": _f(e.std() / np.sqrt(len(e))) if len(e) >= 2 else None,
            "wins": wins, "hit": _f(wins / len(e) * 100) if len(e) else None, "wilson": [_f(lo), _f(hi)],
            "recent": _f(rec.mean()) if len(rec) else None, "recent_n": int(len(rec)),
            "recent_wins": int((rec > 0).sum()), "t": _f(tstat(e)),
            "first": v["신호일"].iloc[0] if len(v) else None, "last": v["신호일"].iloc[-1] if len(v) else None}


def verdict(s):
    if not s.get("n") or not s.get("recent_n"):
        return [None, None, None], "근거 부족"
    c1 = s.get("e") is not None and s["e"] >= PASS_MEAN
    c2 = s.get("hit") is not None and s["hit"] >= PASS_HIT
    c3 = s.get("recent") is not None and s["recent"] > 0
    ok = [None if s.get(k) is None else v for k, v in (("e", c1), ("hit", c2), ("recent", c3))]
    final = "쓸 만함(현재 자료·가정 범위)" if all(x is True for x in ok) else "근거 부족"
    return ok, final


def common(Ra, Rb):
    """두 시험의 공통 완전 관측 회차(같은 신호일)."""
    if Ra is None or Rb is None or not len(Ra) or not len(Rb) or "e" not in Ra or "e" not in Rb:
        return {"n": 0}
    a = Ra[Ra["valid_complete"] == 1].set_index("신호일")["e"]
    b = Rb[Rb["valid_complete"] == 1].set_index("신호일")["e"]
    ix = a.index.intersection(b.index)
    return {"n": int(len(ix)), "A": _f(a.loc[ix].mean()) if len(ix) else None, "이쪽": _f(b.loc[ix].mean()) if len(ix) else None}


def sg(x, nd=2, unit="%p"):
    if x is None or not np.isfinite(x):
        return "—"
    return ("0.00" if x == 0 else f"{'+' if x > 0 else '−'}{abs(x):.{nd}f}") + unit


# ───────── 실행 ─────────
def run(panel, info, out_dir, meta=None):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = dict(meta or {})
    notes = []
    df = q.load_panel(panel)
    dup = int(df.duplicated(["date", "code"]).sum())
    df = df[df["date"] >= q.START["US"]]
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]
    cut = n.index[n.index > full.index[-1]]
    df = df[df["date"] <= full.index[-1]]
    C, V, base_f, U, fwd = q.factors(df, "US")
    info_df = q.load_info(info)
    Cc, Vc, R, O, IND, IDXR, MCAP, diag = q.candidate_inputs(df, info_df)
    assert list(Cc.columns) == list(C.columns) and list(Cc.index) == list(C.index)
    U = U.fillna(False)
    dates = list(C.index)
    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update({k: v.reindex_like(C) for k, v in new_factors(Cc, Vc, R, O, IND, IDXR).items()})
    if "mom" not in f:
        raise SystemExit("mom 신호 없음")
    yr = pd.Series(dates).str[:4]
    q_info = {"패널_중복(date,code)": dup, "잘라낸_불완전일": [str(x) for x in cut], "종목수": int(C.shape[1]),
              "거래일수": len(dates), "첫날": dates[0], "끝날": dates[-1],
              "업종없는종목수": int(IND.reindex(C.columns).isna().sum()) if IND is not None else None,
              "연도별_거래일": {y: int(c) for y, c in yr.value_counts().sort_index().items()},
              "연도별_유동성통과_평균": {y: float(U.loc[[d for d in dates if d[:4] == y]].sum(axis=1).mean())
                                for y in sorted(set(yr))},
              "시가_이상비율": _f(diag.get("시가_이상비율"))}
    gaps = pd.to_datetime(pd.Series(dates)).diff().dt.days
    q_info["거래일_공백_최대(일)"] = int(gaps.max()) if len(gaps) > 1 else 0

    # ── 1) 앞 기간 판정 → B 선택 고정 → 저장한 뒤에 뒤 기간 계산 ──
    front, span, Ef = front_judge(f, U, fwd, dates)
    b5 = q.chosen(Ef[[k for k in BASE_KEYS if k in Ef]])
    b18 = q.chosen(Ef[[k for k in ALL_KEYS if k in Ef]])
    why = {}
    for k in ALL_KEYS:
        r = front[k]
        if r["n"] < q.MIN_PERIODS:
            why[k] = f"n {r['n']} < {q.MIN_PERIODS}"
        elif not (r["mean"] or 0) > 0:
            why[k] = "평균 ≤ 0"
        elif not (r["t"] or 0) > 1.5:
            why[k] = "t ≤ 1.5"
        else:
            why[k] = "선택"
    fr_rebal = [d for d in front_dates(dates)]
    corr = _momentum_rank_corr(f, U, fr_rebal, ["mom", "resmom", "ind_adj_mom"])
    cdiag = front_complete_diag(f, U, C, dates, ALL_KEYS)
    (out / "앞판정.json").write_text(json.dumps(
        {"기간": span, "판정": front, "B_기존5": b5, "B_확장18": b18, "B_이유": why,
         "순위상관": {"F01-mom": _f(corr.loc["resmom", "mom"]), "F07-mom": _f(corr.loc["ind_adj_mom", "mom"]),
                   "유효일": len(fr_rebal)},
         "앞_완전관측_진단": cdiag, "메타": meta}, ensure_ascii=False, indent=1), encoding="utf-8")

    # ── 2) 뒤 기간 ──
    Uhi = (U & (V.rolling(20, min_periods=15).mean() >= LIQ_HI)).fillna(False)
    sA = make_scorer(f, ["mom"])
    tests = {}
    tests["A 익일 종가 (공식)"] = back_rounds(sA, U, C, O, dates, label="mom")
    tests["B 기존5 앞 고정"] = back_rounds(make_scorer(f, b5), U, C, O, dates, label=",".join(b5))
    tests["B 확장18 앞 고정"] = back_rounds(make_scorer(f, b18), U, C, O, dates, label=",".join(b18))
    tests["A 기존 같은 날 종가(뒤 기간)"] = same_day_rounds(U, fwd, f, dates, lo=BACK_START, hi=BACK_END)
    tests["A 익일 시가"] = back_rounds(sA, U, C, O, dates, entry="open1", label="mom") if O is not None else None
    tests["A 교체비용"] = back_rounds(sA, U, C, O, dates, turnover=True, label="mom")
    tests["A 비용 0.5%"] = back_rounds(sA, U, C, O, dates, cost=0.5, label="mom")
    tests["A 비용 0.8%"] = back_rounds(sA, U, C, O, dates, cost=0.8, label="mom")
    tests["A 대형(5,000만 달러 이상)"] = back_rounds(sA, Uhi, C, O, dates, Upick=Uhi, label="mom")
    full = {"A 기존 같은 날 종가(전기간)": same_day_rounds(U, fwd, f, dates),
            "walk_forward 기존5(전기간)": wf_rounds(f, U, fwd, BASE_KEYS),
            "walk_forward 확장18(전기간)": wf_rounds(f, U, fwd, ALL_KEYS)}
    RA = tests["A 익일 종가 (공식)"]
    S = {k: summarize(v) for k, v in tests.items()}
    S_obs = summarize(RA, flag="valid_observed", col="e_obs")
    S_full = {k: summarize(v) for k, v in full.items()}
    C_common = {k: common(RA, v) for k, v in tests.items() if k != "A 익일 종가 (공식)"}
    ok, final = verdict(S["A 익일 종가 (공식)"])

    RA.to_csv(out / "회차별_A.csv", index=False, encoding="utf-8-sig")
    names = list(tests) + list(full)
    allt = {**tests, **full}
    for j, k in enumerate(names):
        if allt[k] is not None and k != "A 익일 종가 (공식)":
            allt[k].to_csv(out / f"회차별_보조{j:02d}.csv", index=False, encoding="utf-8-sig")
    (out / "보조목록.txt").write_text("\n".join(f"보조{j:02d} = {k}" for j, k in enumerate(names)), encoding="utf-8")
    json.dump({"요약": S, "A_관측평균": S_obs, "전기간재현": S_full, "공통회차": C_common, "자료품질": q_info,
               "판정": {"기준": ok, "결론": final}, "메타": meta},
              open(out / "요약.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    md = report(front, span, b5, b18, why, corr, len(fr_rebal), cdiag, S, S_obs, S_full, C_common, ok, final, RA,
                q_info, notes, meta)
    (out / "검증결과.md").write_text(md, encoding="utf-8")
    return {"front": front, "S": S, "obs": S_obs, "full": S_full, "final": final, "ok": ok, "md": md, "A": RA,
            "b5": b5, "b18": b18}


def report(front, span, b5, b18, why, corr, n_rebal, cdiag, S, S_obs, S_full, C_common, ok, final, RA, qi, notes, meta):
    mark = lambda x: "통과" if x is True else ("미달" if x is False else "판정불가")
    a = S["A 익일 종가 (공식)"]
    L = ["# POSTBOX 000013 — 미국 점수 기간 나눠 검증 결과 (벼리 계산)", "",
         f"계산: GitHub Actions · 커밋 {str(meta.get('commit', '?'))[:7]} · 패널 sha256 {str(meta.get('panel_sha', '?'))[:12]} · "
         f"종목정보 sha256 {str(meta.get('info_sha', '?'))[:12]} · 설계서 Drive id {meta.get('design', '?')}", "",
         "## 결론", "",
         f"**{final}.** 주 시험 A(12-1개월 모멘텀 고정, 익일 종가 체결, 비용 0.3%, 양군 완전 관측 회차만) 기준.", "",
         "| 기준 | 실제값 | 합격선 | 결과 |", "|---|---|---|---|",
         f"| ① 평균 순초과 | {sg(a.get('e'), 3)} ({a.get('n')}회) | +0.30%p 이상 | {mark(ok[0])} |",
         f"| ② 이긴 회차 비율 | {sg(a.get('hit'), 1, '%').lstrip('+')} ({a.get('wins')}/{a.get('n')}) | 55% 이상 | {mark(ok[1])} |",
         f"| ③ 최근 3년 순초과 | {sg(a.get('recent'), 3)} ({a.get('recent_n')}회, {RECENT_START}~) | 0 초과 | {mark(ok[2])} |", "",
         f"참고: 승률 95% Wilson 구간 {sg((a.get('wilson') or [None])[0], 1, '%').lstrip('+')}~{sg((a.get('wilson') or [None, None])[1], 1, '%').lstrip('+')} · "
         f"순초과 표준오차 {sg(a.get('se'), 3)} · t {sg(a.get('t'), 2, '')}. 회차: 예정 {a.get('예정')} / 관측 {a.get('관측')} / 완전 {a.get('n')}. "
         f"공식 첫·끝 신호일 {a.get('first')} ~ {a.get('last')}.", "",
         "> 이미 전체 기간 성적을 본 점수를 시간으로 나눠 다시 잰 것이라 완전히 새로운 자료 검증이 아니다. 판정은 나루가 02_판정.md 에서 한다.", ""]

    L += ["## 표 A — 앞 기간 18개 신호", "",
          f"신호일 {span[0]} ~ {span[1]} (같은 날 종가 기준 청산까지 {FRONT_END} 안). 기존 quant.backtest 그대로: 비용 전, 20일 뒤 수익 있는 종목만, 상위 10% − 유동성 통과 전체.", "",
          "| 신호 | n/예정 | 평균 초과 | 승률 | t | p | Holm p | 전반/후반 | 안정성 | 앞 판정 | B 운영기준 | 완전관측 진단 n·평균 |",
          "|---|---|---:|---:|---:|---:|---:|---|---|---|---|---|"]
    for k in ALL_KEYS:
        r = front[k]
        cd = cdiag.get(k, {})
        L.append(f"| {name(k)} | {r['n']}/{r['예정']} | {sg(r['mean'], 2, '%')} | {sg(r['hit'], 0, '%').lstrip('+')} | "
                 f"{sg(r['t'], 2, '')} | {r['p']:.3f} | {r['p_holm']:.3f} | {sg(r['h1'], 2, '')}/{sg(r['h2'], 2, '')} | {r['stab']} | "
                 f"{r['verdict']} | {why[k]} | {cd.get('n', 0)}·{sg(cd.get('mean'), 2, '%')} |")
    n_un = sum(1 for k in ALL_KEYS if front[k]["verdict"] in ("미계산", "미판정"))
    L += ["", f"미계산·미판정 {n_un}개. B 기존5 선택: {b5 or '없음'} · B 확장18 선택: {b18 or '없음'} "
              f"(운영 quant.chosen 기준: n≥{q.MIN_PERIODS}, 평균>0, t>1.5 — 분류표 '참고'의 t=1.5 포함과 다름).",
          f"앞 기간 순위상관(Spearman, 유효일 {n_rebal}): F01–mom {sg(_f(corr.loc['resmom', 'mom']), 2, '')} · "
          f"F07–mom {sg(_f(corr.loc['ind_adj_mom', 'mom']), 2, '')} — 서로 비슷한 신호라 독립 증거로 세지 않는다.",
          "p·Holm p 는 회차 독립·정규 가정의 참고값이며 판정 기준을 바꾸지 않는다. 완전관측 진단은 신호일 고정·양군 결측 0 회차만(B 선택에 안 씀).", ""]

    L += ["## 표 B — 뒤 기간 결과", "",
          f"신호일 {BACK_START} 이후, 청산일 {BACK_END} 이전. 회차 단순 평균(복리 아님). 수익률 %, 차이 %p. "
          "n = 양군 완전 관측 회차(공식 플래그).", "",
          "| 시험 | 예정/관측/완전 | 상위 평균 | 전체 평균 | 비용 전 초과 | 비용 | 순초과 | 승수/n·승률 | 최근3년 순초과/n | t | 결론 |",
          "|---|---|---:|---:|---:|---:|---:|---|---|---:|---|"]

    def row(k, s, concl):
        if not s.get("n"):
            return f"| {k} | {s.get('예정', 0)}/{s.get('관측', 0)}/0 | — | — | — | — | — | — | — | — | 계산 못 함 |"
        return (f"| {k} | {s['예정']}/{s['관측']}/{s['n']} | {sg(s['a'], 2, '%')} | {sg(s['b'], 2, '%')} | {sg(s['raw'])} | "
                f"{s['비용']:.2f} | {sg(s['e'])} | {s['wins']}/{s['n']}·{s['hit']:.1f}% | {sg(s['recent'])}/{s['recent_n']} | "
                f"{sg(s['t'], 2, '')} | {concl} |")
    for k, s in S.items():
        L.append(row(k, s, final if k.startswith("A 익일 종가") else "참고"))
    L.append(row("A 관측 평균(참고)", S_obs, "참고"))
    for k, s in S_full.items():
        L.append(row(k, s, "재현"))
    L += ["", "공통 회차 비교(A 완전 관측 ∩ 해당 시험 완전 관측, 같은 신호일):", "",
          "| 시험 | 공통 n | A 순초과 | 해당 시험 순초과 |", "|---|---:|---:|---:|"]
    for k, c in C_common.items():
        L.append(f"| {k} | {c['n']} | {sg(c.get('A'))} | {sg(c.get('이쪽'))} |")
    L += ["", "- 같은 날 종가·walk_forward 줄은 기존 보고서 방식(20일 뒤 수익 있는 종목만 후보) 재현이며 판정에 쓰지 않는다. "
              "기존 기록: 전기간 124회 mom +0.74%p(비용 전), walk_forward 기존5 89회 +0.20%p · 확장18 96회 +0.37%p(비용 후). "
              "차이가 있으면 그날 패널(날짜·자료 버전) 차이다.",
          "- 비용 0.5/0.8% 는 같은 회차·같은 선택에 비용만 바꾼 것. 교체비용 = 처음 100%, 이후 (새로 들어온 수 ÷ 지금 선택 수) × 0.3%. "
          "후보 50개 미만 회차는 선택이 없으므로 다음 회차는 직전 선택 회차와 비교한다.",
          "- 대형 줄은 선택군·비교군 모두 20일 평균 거래대금 5,000만 달러 이상. 생존편향 측정치가 아니다.", ""]

    v = RA.copy()
    L += ["## 표 D — 연도별(주 시험 A)과 자료 품질", "",
          "| 연도 | 예정 | 관측 | 완전 | 제외 | 순초과(완전) | 승수·승률 | 선택 평균 수 | 전체 평균 수 | 선택 결측 | 전체 결측 |",
          "|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|"]
    if len(v):
        v["연도"] = v["신호일"].str[:4]
        for y, g in v.groupby("연도"):
            c = g[g["valid_complete"] == 1]
            e = c["e"] if "e" in c else pd.Series(dtype=float)
            L.append(f"| {y} | {len(g)} | {int(g['valid_observed'].sum())} | {len(c)} | {len(g) - len(c)} | "
                     f"{sg(e.mean()) if len(e) else '—'} | {int((e > 0).sum())}·{(e > 0).mean() * 100:.0f}% | "
                     f"{g['선택수'].mean():.0f} | {g['전체수'].mean():.0f} | {int(g['선택결측'].sum())} | {int(g['전체결측'].sum())} |"
                     if len(e) else f"| {y} | {len(g)} | {int(g['valid_observed'].sum())} | 0 | {len(g)} | — | — | — | — | — | — |")
        ex = v[v["valid_complete"] != 1]
        L += ["", f"제외 회차 {len(ex)}개" + (": " + ", ".join(f"{r['신호일']}({r['제외이유']}, 선택결측 {int(r.get('선택결측') or 0)}·전체결측 {int(r.get('전체결측') or 0)})"
                                                for _, r in ex.iterrows()) if len(ex) else "") + ".",
              f"전체 예정 대비 제외 비율 {len(ex) / len(v) * 100:.1f}%. 관측 평균 결과와 완전 관측 결과를 표 B에서 함께 보라.", ""]
    L += ["자료 점검:", "",
          f"- 패널 {qi['첫날']} ~ {qi['끝날']}, 거래일 {qi['거래일수']}일, 종목 {qi['종목수']}개, (date,code) 중복 {qi['패널_중복(date,code)']}건, "
          f"거래일 사이 최대 공백 {qi['거래일_공백_최대(일)']}일, 잘라낸 불완전 마지막 날 {len(qi['잘라낸_불완전일'])}일.",
          f"- 업종 없는 종목 {qi['업종없는종목수']}개(ETF 등 포함 가능 — 패널 종목 범위는 기존 그대로, 결과 보고 바꾸지 않음). "
          f"시가 수정 이상 비율 {(qi['시가_이상비율'] or 0):.4%}.",
          "- 연도별 유동성 통과 평균 종목 수: " + ", ".join(f"{y} {c:.0f}" for y, c in qi["연도별_유동성통과_평균"].items()) + ".", ""]
    L += ["## 한계 (미확인은 0으로 보지 않음)", "",
          "- 생존편향: 패널은 지금 상장 종목만. 상폐 종목 수익 미포함, 크기 미확인.",
          "- 업종(F02·F07·F12)은 현재 분류. A(mom)는 가격과 거래대금만 써서 영향 없음.",
          "- 미국 재무 신호(F14~F19)는 쓰지 않았다(0점 대체 없음).",
          "- 수정주가 기준. 분할·배당 수정이 5달러 기준·거래대금에 주는 영향 크기 미확인.",
          "- 달러 수익 기준. 환전·세금·호가·슬리피지·거래정지·실체결은 재현하지 않았다. 비용 0.3% 는 국내와 같은 고정 가정.",
          "- 앞 기간 회차는 국내보다 적고(5년), 18개 신호를 함께 봤으므로 우연히 좋은 신호가 섞일 수 있다.",
          "- 개발·주문·원본 수정 없음."]
    L += [f"- {x}" for x in notes]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", required=True)
    ap.add_argument("--info", required=True)
    ap.add_argument("--out", default="oos_us")
    ap.add_argument("--design", default="")
    a = ap.parse_args(argv)
    sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
    meta = {"commit": os.environ.get("GITHUB_SHA", "local"), "panel_sha": sha(a.panel), "info_sha": sha(a.info),
            "design": a.design, "python": os.sys.version.split()[0], "pandas": pd.__version__}
    res = run(a.panel, a.info, a.out, meta)
    print(res["md"])


if __name__ == "__main__":
    main()
