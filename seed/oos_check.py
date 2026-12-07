"""국내 점수(복합안2) 기간 나눠 검증 — POSTBOX 000012. 나루 설계서(01_검증설계.md)를 그대로 따른다.

앞 기간(2011~2018, 청산까지 2018 안)에서 신호를 다시 판정하고, 뒤 기간(2019-01~2026-10, 청산까지 2026-10-31 안)에
지금 점수를 그대로 대어 본다. 합격 기준(결과 보기 전 고정): 순초과 평균 ≥ +0.30%p · 이긴 회차 ≥ 55% · 최근 3년 순초과 > 0.

- 주 시험 A: 지금 점수 그대로. 신호일 d 에 고르고(뒤 수익 결측으로 후보를 줄이지 않음), d+1 종가에 사서 d+21 종가에 판다.
  비교군 = 그날 유동성 통과 전체(야간 수익률 빼기 전, 금융업 포함). 회당 비용 0.3% 전액. e = 100×(a−b) − 0.30.
- 보조(참고): B 앞 기간 선택 재현 · 기존 같은 날 종가 재현(plan_history 그대로) · 익일 시가 · 교체비용 · 대형 · 비용 0.5/0.8 · 재무 지연 +28일.
- 운영 보고서·추천기록은 건드리지 않는다. 결과에는 종목 코드·가격을 쓰지 않는다(개수·비율·통계만).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from seed import quant as q
from seed.candidate_check import FIN_KEYS, KEY_TO_CODE, NEW_KEYS, _judge, _stability
from seed.finfactors import NAME_FIN, fin_codes_from_index, fin_factors, load_fin_long, pit_wide
from seed.newfactors import NAME_NEW, new_factors

FRONT_START, FRONT_END = "2011-01-01", "2018-12-31"
BACK_START, BACK_END = "2019-01-01", "2026-10-31"
RECENT_START = "2023-11-01"
COST = 0.30
PASS_MEAN, PASS_HIT = 0.30, 55.0
LIQ_HI = 5e9                 # 대형 보조: 20일 평균 거래대금 50억원 이상
FIN_LAG_DAYS = 28            # 재무 지연 민감도: 약 20거래일
PLAN_KEYS = ["fip", "cfo_ev", "f_score", "sue"]


def pit_factors(fin_long, C, MCAP, IND, codes, extra=0):
    P = pit_wide(fin_long, C.index, lag_q=45 + extra, lag_y=90 + extra)
    ff = fin_factors(P, C, MCAP, IND, codes)
    if IND is not None and "sue" in ff:   # kr_plan_inputs 와 같게: 금융업은 F18 도 없음
        is_fin = IND.reindex(C.columns).isin(codes or set()).to_numpy()
        ff["sue"] = ff["sue"].loc[:, ~is_fin].reindex(columns=C.columns)
    return {k: v.reindex_like(C) for k, v in ff.items()}


def score_on(f, U, d, axes, overlay):
    """plan_score 와 같은 계산을 축 구성만 바꿔서. → (점수, 야간 빼기 종목, F18 적용 여부, F10 적용 여부)."""
    from seed.recheck import combo
    sc = combo(f, U, d, axes, overlay, q.PLAN_W)
    o = f["overnight_mom"].loc[d][U.loc[d]].dropna()
    f10 = len(o) >= 50
    ex = set(o[o >= o.quantile(1 - q.TOP)].index) if f10 else set()
    f18 = bool(overlay) and overlay in f and f[overlay].loc[d][U.loc[d]].notna().sum() >= 50
    return sc.drop(index=[c for c in sc.index if c in ex]), ex, f18, f10


def front_judge(f, U, fwd, dates, keys):
    """앞 기간 신호 판정(기존 candidate_check 기준: 비용 전, 같은 날 종가→20거래일 뒤 종가)."""
    E, _, _ = q.backtest({k: f[k] for k in keys if k in f}, U, fwd)
    pos = {d: i for i, d in enumerate(dates)}
    keep = [d for d in E.index if d >= FRONT_START and dates[pos[d] + q.H] <= FRONT_END]
    E = E.loc[keep]
    rows = {}
    for k in keys:
        if k not in E:
            rows[k] = {"n": 0, "mean": None, "hit": None, "t": None, "h1": None, "h2": None, "stab": "-", "verdict": "미계산"}
            continue
        s = E[k].dropna()
        st = q.stats(s)
        mid = len(s) // 2
        h1 = q.stats(s.iloc[:mid])["mean"] if mid >= 2 else np.nan
        h2 = q.stats(s.iloc[mid:])["mean"] if len(s) - mid >= 2 else np.nan
        rows[k] = {"n": int(st["n"]), "mean": _f(st["mean"]), "hit": _f(st["hit"]), "t": _f(st["t"]),
                   "h1": _f(h1), "h2": _f(h2), "stab": _stability(h1, h2), "verdict": _judge(st["mean"], st["t"])}
    span = (E.index[0], E.index[-1]) if len(E) else ("", "")
    return rows, span


def _f(x):
    return None if x is None or not np.isfinite(x) else float(x)


def back_rounds(f, U, C, O, dates, axes, overlay, *, entry="close1", cost=COST, Upick=None, turnover=False):
    """뒤 기간 회차별 결과(설계서 3절). 선택은 신호일에 고정, 뒤 가격 결측은 NA 로 둠(교체·재선정 안 함)."""
    Upick = U if Upick is None else Upick
    rows, prev = [], None
    n = len(dates)
    for i in range(252, n - q.H, q.H):
        d = dates[i]
        if i + 1 + q.H >= n or d < BACK_START or dates[i + 1 + q.H] > BACK_END:
            continue
        sc, ex, f18, f10 = score_on(f, Upick, d, axes, overlay)
        bench = U.loc[d][U.loc[d]].index
        rec = {"신호일": d, "진입일": dates[i + 1], "청산일": dates[i + 1 + q.H], "F18적용": int(f18), "F10적용": int(f10),
               "야간빼기수": len(ex), "후보수": len(sc), "전체수": len(bench)}
        if len(sc) < 50 or len(bench) < 50:
            rows.append({**rec, "유효": 0})
            continue
        top = list(sc[sc >= sc.quantile(1 - q.TOP)].index)
        buy = C.iloc[i + 1] if entry == "close1" else O.iloc[i + 1]
        r = (C.iloc[i + 1 + q.H] / buy - 1).replace([np.inf, -np.inf], np.nan)
        rt, rb = r.reindex(top), r.reindex(bench)
        c = cost
        if turnover:
            c = cost * (1.0 if prev is None else len(set(top) - prev) / max(len(top), 1))
        prev = set(top)
        a, b = rt.mean(), rb.mean()
        rows.append({**rec, "유효": int(np.isfinite(a) and np.isfinite(b)), "선택수": len(top),
                     "선택결측": int(rt.isna().sum()), "전체결측": int(rb.isna().sum()),
                     "a": a * 100, "b": b * 100, "비용": c, "e": (a - b) * 100 - c})
    return pd.DataFrame(rows)


def same_day_repro(f, U, fwd, dates, lo=None, hi=None):
    """기존 plan_history 그대로(같은 날 종가, 뒤 수익 있는 종목만 후보 — 판정에는 안 씀)."""
    pos = list(range(252, len(dates) - q.H, q.H))
    ds = [dates[i] for i in pos if (lo is None or dates[i] >= lo) and (hi is None or dates[i + q.H] <= hi)]
    w = q.plan_history(f, U, fwd, ds).dropna(subset=["top"])
    return pd.DataFrame({"신호일": w.index, "유효": 1, "a": w["top"] + q.COST, "b": w["all"], "비용": q.COST,
                         "e": w["top"] - w["all"]})


def summarize(R):
    if R is None or not len(R):
        return {"n": 0, "예정": 0}
    v = R[R["유효"] == 1]
    e = v["e"]
    rec = v[v["신호일"] >= RECENT_START]["e"]
    t = e.mean() / (e.std() + 1e-12) * np.sqrt(len(e)) if len(e) >= 2 else np.nan
    return {"n": int(len(v)), "예정": int(len(R)), "a": _f(v["a"].mean()), "b": _f(v["b"].mean()),
            "raw": _f((v["a"] - v["b"]).mean()), "비용": _f(v["비용"].mean()), "e": _f(e.mean()),
            "hit": _f((e > 0).mean() * 100) if len(e) else None, "recent": _f(rec.mean()) if len(rec) else None,
            "recent_n": int(len(rec)), "t": _f(t)}


def verdict(s):
    c1 = s.get("e") is not None and s["e"] >= PASS_MEAN
    c2 = s.get("hit") is not None and s["hit"] >= PASS_HIT
    c3 = s.get("recent") is not None and s["recent"] > 0
    ok = [None if s.get(k) is None else v for k, v in (("e", c1), ("hit", c2), ("recent", c3))]
    final = "쓸 만함(현재 자료·가정 범위)" if all(x is True for x in ok) else "근거 부족"
    return ok, final


def sg(x, nd=2, unit="%p"):
    if x is None or not np.isfinite(x):
        return "—"
    return ("0.00" if x == 0 else f"{'+' if x > 0 else '−'}{abs(x):.{nd}f}") + unit


def name(k):
    if k in KEY_TO_CODE:
        return f"{KEY_TO_CODE[k]} " + {**NAME_NEW, **NAME_FIN}.get(k, k).split(" ", 1)[-1]
    return q.NAME.get(k, k) + "(기존)"


def run(panel, info, fin_dir, idx, out_dir, meta=None):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    notes = []
    df = q.load_panel(panel)
    df = df[df["date"] >= q.START["KR"]]                      # analyze 와 같은 자료 범위
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]
    df = df[df["date"] <= full.index[-1]]
    C, V, base_f, U, fwd = q.factors(df, "KR")
    info_df = q.load_info(info)
    Cc, Vc, R, O, IND, IDXR, MCAP, diag = q.candidate_inputs(df, info_df)
    assert list(Cc.columns) == list(C.columns) and list(Cc.index) == list(C.index)
    U = U.fillna(False)
    dates = list(C.index)
    codes = fin_codes_from_index(idx)
    if not codes:
        raise SystemExit("업종지수 파일 없음 — 금융업 제외 불가, 고정 점수를 못 만듦(설계서: 실패로 보고)")
    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update({k: v.reindex_like(C) for k, v in new_factors(Cc, Vc, R, O, IND, IDXR).items()})
    fin_long = load_fin_long(fin_dir, C.columns)
    f.update(pit_factors(fin_long, C, MCAP, IND, codes))
    miss = [k for k in ["hi52", "overnight_mom"] + PLAN_KEYS if k not in f]
    if miss:
        raise SystemExit(f"고정 점수 신호 없음: {miss}")
    n_fin = int(IND.reindex(C.columns).isin(codes).sum())
    notes.append(f"금융업 업종코드 {len(codes)}개, 금융업 종목 {n_fin}개(F17·F18·F19 값 없음, 비교군에는 포함)")

    # ── 1) 앞 기간 판정 — 저장한 뒤에 뒤 기간 계산 ──
    keys = list(base_f) + NEW_KEYS + FIN_KEYS
    front, span = front_judge(f, U, fwd, dates, keys)
    keep_b = [k for k in ["fip", "cfo_ev", "f_score", "sue"] if front.get(k, {}).get("verdict") in ("유력", "참고")]
    axes_b = [["hi52"] + (["fip"] if "fip" in keep_b else [])]
    ax2 = [k for k in ["cfo_ev", "f_score"] if k in keep_b]
    if ax2:
        axes_b.append(ax2)
    over_b = "sue" if "sue" in keep_b else None
    (out / "앞판정.json").write_text(json.dumps({"기간": span, "판정": front, "B_사용": keep_b, "B_축": axes_b, "B_F18": over_b,
                                                 "메타": meta or {}}, ensure_ascii=False, indent=1), encoding="utf-8")

    # ── 2) 뒤 기간 ──
    A = q.PLAN_AXES
    Uhi = (U & (V.rolling(20, min_periods=15).mean() >= LIQ_HI)).fillna(False)
    tests = {}
    tests["A 주 시험 익일 종가"] = back_rounds(f, U, C, O, dates, A, "sue")
    tests["B 앞 선택 고정 익일 종가"] = back_rounds(f, U, C, O, dates, axes_b, over_b)
    tests["A 기존 같은 날 종가 재현(뒤 기간)"] = same_day_repro(f, U, fwd, dates, BACK_START, BACK_END)
    tests["A 익일 시가"] = back_rounds(f, U, C, O, dates, A, "sue", entry="open1") if O is not None else None
    tests["A 교체비용"] = back_rounds(f, U, C, O, dates, A, "sue", turnover=True)
    tests["A 대형(50억원 이상)"] = back_rounds(f, Uhi, C, O, dates, A, "sue", Upick=Uhi)
    tests["A 비용 0.5%"] = back_rounds(f, U, C, O, dates, A, "sue", cost=0.5)
    tests["A 비용 0.8%"] = back_rounds(f, U, C, O, dates, A, "sue", cost=0.8)
    try:
        f2 = {**f, **pit_factors(fin_long, C, MCAP, IND, codes, extra=FIN_LAG_DAYS)}
        tests[f"A 재무 지연 +{FIN_LAG_DAYS}일"] = back_rounds(f2, U, C, O, dates, A, "sue")
    except Exception as e:  # 민감도는 실패해도 주 시험은 냄
        notes.append(f"재무 지연 민감도 실패({type(e).__name__})")
        tests[f"A 재무 지연 +{FIN_LAG_DAYS}일"] = None
    full_repro = same_day_repro(f, U, fwd, dates)
    S = {k: summarize(v) for k, v in tests.items()}
    S_full = summarize(full_repro)
    ok, final = verdict(S["A 주 시험 익일 종가"])

    RA = tests["A 주 시험 익일 종가"]
    RA.to_csv(out / "회차별_A.csv", index=False, encoding="utf-8-sig")
    for j, (k, v) in enumerate(tests.items()):
        if v is not None and k != "A 주 시험 익일 종가":
            v.to_csv(out / f"회차별_보조{j:02d}.csv", index=False, encoding="utf-8-sig")
    (out / "보조목록.txt").write_text("\n".join(f"보조{j:02d} = {k}" for j, k in enumerate(tests)), encoding="utf-8")
    json.dump({"요약": S, "전기간재현": S_full, "판정": {"기준": ok, "결론": final}, "메타": meta or {}},
              open(out / "요약.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    md = report(front, span, keep_b, axes_b, over_b, S, S_full, ok, final, RA, notes, meta or {}, diag)
    (out / "검증결과.md").write_text(md, encoding="utf-8")
    return {"front": front, "S": S, "full": S_full, "final": final, "ok": ok, "md": md, "A": RA}


def report(front, span, keep_b, axes_b, over_b, S, S_full, ok, final, RA, notes, meta, diag):
    L = ["# POSTBOX 000012 — 국내 점수 기간 나눠 검증 결과 (벼리 계산)", "",
         f"계산: GitHub Actions · 커밋 {meta.get('commit', '?')[:7]} · 패널 sha256 {meta.get('panel_sha', '?')[:12]} · 재무 파일 {meta.get('fin_files', '?')}개 · "
         f"설계서 Drive id {meta.get('design', '?')}", "",
         "## 결론", ""]
    a = S["A 주 시험 익일 종가"]
    mark = lambda x: "통과" if x is True else ("미달" if x is False else "판정불가")
    L += [f"**{final}.** 주 시험 A(지금 점수 그대로, 익일 종가 체결, 비용 0.3%) 기준.", "",
          "| 기준 | 실제값 | 기준 | 결과 |", "|---|---|---|---|",
          f"| ① 평균 순초과 | {sg(a.get('e'), 3)} ({a.get('n')}회) | +0.30%p 이상 | {mark(ok[0])} |",
          f"| ② 이긴 회차 비율 | {sg(a.get('hit'), 1, '%').lstrip('+')} | 55% 이상 | {mark(ok[1])} |",
          f"| ③ 최근 3년 순초과 | {sg(a.get('recent'), 3)} ({a.get('recent_n')}회, {RECENT_START}~) | 0 초과 | {mark(ok[2])} |", "",
          "> 이 시험은 이미 전체 기간을 보고 만든 점수를 시간으로 나눠 다시 잰 것이라 완전히 새로운 자료 검증이 아니다. 판정은 나루가 02_판정.md 에서 한다.", ""]

    L += ["## 표 A — 앞 기간 신호 판정", "",
          f"기간: 신호일 {span[0]} ~ {span[1]} (청산까지 {FRONT_END} 안). 비용 전, 같은 날 종가→20거래일 뒤 종가, 상위 10% − 유동성 통과 전체.", "",
          "| 신호 | n | 평균 초과 | 적중률 | t | 전반/후반 | 안정성 | 앞 판정 | B 사용 |", "|---|---:|---:|---:|---:|---|---|---|---|"]
    for k, r in front.items():
        L.append(f"| {name(k)} | {r['n']} | {sg(r['mean'], 2, '%')} | {sg(r['hit'], 0, '%').lstrip('+')} | {sg(r['t'], 1, '')} | "
                 f"{sg(r['h1'], 2, '')}/{sg(r['h2'], 2, '')} | {r['stab']} | {r['verdict']} | "
                 f"{'예' if k in keep_b else ('—' if k not in PLAN_KEYS else '아니오')} |")
    L += ["", f"12-06 전기간 판정: F06·F18·F19 유력, F17 참고. B 축 구성: {axes_b} · F18 가산: {'예' if over_b else '아니오'}", ""]

    L += ["## 표 B — 뒤 기간 결과", "",
          f"뒤 기간: 신호일 {BACK_START} 이후, 청산일 {BACK_END} 이전. 회차별 단순 평균(복리 아님). 단위: 수익률 %, 차이 %p.", "",
          "| 시험 | n/예정 | 상위 평균 | 전체 평균 | 비용 전 초과 | 비용 | 순초과 | 승률 | 최근3년 순초과/n | t(순) | 결론 |",
          "|---|---|---:|---:|---:|---:|---:|---:|---|---:|---|"]
    for k, s in S.items():
        if not s.get("n"):
            L.append(f"| {k} | 0/{s.get('예정', 0)} | — | — | — | — | — | — | — | — | 계산 못 함 |")
            continue
        L.append(f"| {k} | {s['n']}/{s['예정']} | {sg(s['a'], 2, '%')} | {sg(s['b'], 2, '%')} | {sg(s['raw'])} | {s['비용']:.2f} | "
                 f"{sg(s['e'])} | {sg(s['hit'], 1, '%').lstrip('+')} | {sg(s['recent'])}/{s['recent_n']} | {sg(s['t'], 2, '')} | "
                 f"{final if k.startswith('A 주') else '참고'} |")
    L += ["", f"기존 보고서 성적 재현(같은 날 종가·전기간, plan_history 그대로): {S_full.get('n')}회, 상위 {sg(S_full.get('a'), 2, '%')}(비용 전) · "
          f"전체 {sg(S_full.get('b'), 2, '%')} · 비용 0.3% 뺀 초과 {sg(S_full.get('e'))} · 이긴 비율 {sg(S_full.get('hit'), 0, '%').lstrip('+')}. "
          "아침 보고서 4절 숫자와 같아야 한다(차이가 있으면 그날 패널 차이).", ""]

    v = RA[RA["유효"] == 1].copy() if len(RA) else RA
    L += ["## 표 D — 연도별(주 시험 A)과 자료 품질", "",
          "| 연도 | n | 순초과 | 승률 | F18 적용 | F10 적용 | 선택 평균 수 | 전체 평균 수 | 선택 결측 | 전체 결측 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    if len(v):
        v["연도"] = v["신호일"].str[:4]
        for y, g in v.groupby("연도"):
            L.append(f"| {y} | {len(g)} | {sg(g['e'].mean())} | {(g['e'] > 0).mean() * 100:.0f}% | {int(g['F18적용'].sum())} | "
                     f"{int(g['F10적용'].sum())} | {g['선택수'].mean():.0f} | {g['전체수'].mean():.0f} | {int(g['선택결측'].sum())} | {int(g['전체결측'].sum())} |")
        sel_miss = v["선택결측"].sum() / max(v["선택수"].sum(), 1) * 100
        ben_miss = v["전체결측"].sum() / max(v["전체수"].sum(), 1) * 100
        clean = v[v["선택결측"] == 0]
        L += ["", f"결측 비율: 선택군 {sel_miss:.2f}% · 전체군 {ben_miss:.2f}%. 선택군 결측 0인 회차만: {len(clean)}회, 순초과 {sg(clean['e'].mean())}, "
              f"승률 {(clean['e'] > 0).mean() * 100:.0f}%." if len(clean) else ""]
        on = v[v["F18적용"] == 1]["e"]
        off = v[v["F18적용"] == 0]["e"]
        L += [f"F18 적용 회차 {len(on)}회 순초과 {sg(on.mean()) if len(on) else '—'} / 미적용 {len(off)}회 {sg(off.mean()) if len(off) else '—'}.", ""]
    L += ["## 판정 방식과 기존 방식의 차이", "",
          "- 선택 집합은 신호일에 고정한다. 기존 plan_history 는 20거래일 뒤 가격이 있는 종목만 후보로 남긴 뒤 상위 10%를 뽑았다(미리 알 수 없는 정보). 주 시험은 결측을 NA 로 두고 관측값만 평균한다(0으로 채우지 않음).",
          "- 체결: 기존은 신호일 종가(같은 날), 주 시험은 다음 거래일 종가에 사서 그로부터 20거래일 뒤 종가에 판다.",
          "- 비용: 주 시험은 회당 0.3% 전액(교체가 적어도 같음). 교체비용 줄은 새로 들어온 비율 × 0.3%.",
          "- 회차 격자: 기존과 같다(거래일 252번째부터 20거래일마다). 뒤 기간에서 다시 시작하지 않는다.", "",
          "## 한계 (미확인은 0으로 보지 않음)", "",
          "- 생존편향: 패널은 지금 상장 종목만. 크기 미확인. 대형 보조 줄은 생존편향 추정치가 아니다.",
          "- 재무 공개 시점: 실제 공시일이 아니라 분기말+45일·결산기말+90일 추정. 재무 지연 +28일 줄은 늦은 공시 민감도일 뿐, 정정 이력(나중에 고친 값) 영향은 미확인.",
          "- 시총: 현재 상장주식수 × 수정종가 근사(당시 주식수 없음) — 크기 미확인.",
          "- F17·F19 는 간이 계산(변형), F18 은 컨센서스가 아닌 EPS 시계열 SUE.",
          f"- 시가 수정 이상 비율: {diag.get('시가_이상비율', float('nan')):.4%}." if diag else "",
          "- 실거래 수수료·세금·호가·거래정지·체결은 재현하지 않았다. 개발·주문·원본 수정 없음.", ""]
    L += [f"- {x}" for x in notes]
    return "\n".join(x for x in L if x is not None) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", required=True)
    ap.add_argument("--info", required=True)
    ap.add_argument("--fin", required=True)
    ap.add_argument("--idx", required=True)
    ap.add_argument("--out", default="oos")
    ap.add_argument("--design", default="")
    a = ap.parse_args(argv)
    h = hashlib.sha256(open(a.panel, "rb").read()).hexdigest()
    meta = {"commit": os.environ.get("GITHUB_SHA", "local"), "panel_sha": h, "design": a.design,
            "fin_files": len([x for x in os.listdir(a.fin) if x.endswith(".csv")])}
    res = run(a.panel, a.info, a.fin, a.idx, a.out, meta)
    print(res["md"])


if __name__ == "__main__":
    main()
