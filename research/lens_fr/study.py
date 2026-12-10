"""LENS-20261210-FR 실증연구 — 본 실행. 실행: python3 -m research.lens_fr.study --src d --out out [--limit N]
구역별로 실패해도 다음 구역을 계속한다(실패는 run_log 와 summary 에 남긴다). 결과에는 종목코드·가격을 쓰지 않는다(개수·비율·통계만).
"""
import argparse
import glob
import gzip
import hashlib
import json
import math
import os
import sys
import time
import traceback

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
from research.lens_fr import indicators as ind_mod  # noqa: E402
from research.lens_fr import lib, pricebands  # noqa: E402
from research.lens_fr.engine import Engine, compound, stats_of  # noqa: E402

DATA_VERSION = "seed자료 2026-12-10 기준(일봉·투자자·재무·공시·KRX)"
COSTS = (0.0, 0.2, 0.5, 0.8)
LOG = []
T0 = time.time()


def rss_gb():
    try:
        for ln in open("/proc/self/status"):
            if ln.startswith("VmRSS"):
                return int(ln.split()[1]) / 1e6
    except Exception:  # noqa: BLE001
        pass
    return float("nan")


def log(*a):
    s = f"[{(time.time() - T0) / 60:5.1f}분 {rss_gb():.1f}GB] " + " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


def section(name, fn, *a, **k):
    t = time.time()
    try:
        r = fn(*a, **k)
        log(f"구역 완료: {name} ({time.time() - t:.0f}초)")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"구역 실패: {name} — {type(e).__name__}: {str(e)[:200]}")
        LOG.append(traceback.format_exc()[-1500:])
        return None


def fmt(x, d=2):
    return "—" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{d}f}"


# ───────────────────────── 구역 1: 자료 진단 ─────────────────────────
def diagnose(S, out):
    D = {}
    W, F, P, rel = S["W"], S["F"], S["P"], S["rel"]
    C = W["C"]
    n_year = C.notna().groupby(C.index.str[:4]).any().sum(axis=1)
    D["연도별 종목수(일봉)"] = n_year.to_dict()
    D["일봉 행 수"] = int(C.notna().to_numpy().sum())
    D["일봉 종목수"] = int(C.shape[1])
    D["일봉 기간"] = f"{C.index[0]} ~ {C.index[-1]}"
    last = C.apply(lambda s: s.last_valid_index())
    D["마지막 거래일이 최종일보다 7일 넘게 빠른 종목수(상장폐지·정지 후보)"] = int((pd.to_datetime(last) < pd.to_datetime(C.index[-1]) - pd.Timedelta(days=7)).sum())
    D["거래량 0 또는 결측 행 비율(%)"] = float(((W["VOL"] == 0) | W["VOL"].isna()).to_numpy()[C.notna().to_numpy()].mean() * 100)
    D["시가 결측 행 비율(%)"] = float(W["O"].isna().to_numpy()[C.notna().to_numpy()].mean() * 100)
    g = (W["O"] / C.shift(1)).replace([np.inf, -np.inf], np.nan)
    D["시가/전일종가가 ±35% 밖인 행 비율(%)"] = float(((g < 0.65) | (g > 1.35)).to_numpy().sum() / max(g.notna().to_numpy().sum(), 1) * 100)
    # 수급
    fl = {}
    for k in lib.FLOW_GROUPS:
        fl[k] = float(F[k].notna().to_numpy()[C.notna().reindex_like(F[k]).fillna(False).to_numpy()].mean() * 100) if k in F else np.nan
    D["수급 자료 채워짐 비율(%, 일봉 있는 날 기준)"] = {k: round(v, 1) for k, v in fl.items()}
    parts = sum((F[k].reindex_like(F["ins"]).fillna(0) for k in ("pens", "insur", "bank", "trust", "fin", "pef")), 0)
    d = (F["ins"] - parts).abs()
    D["기관합계 - (연기금·보험·은행·투신·금융투자·사모) 합의 절대차가 거래량의 1% 이하인 비율(%)"] = float(((d <= 0.01 * W["VOL"].reindex_like(d)) & F["ins"].notna()).to_numpy().sum() / max(F["ins"].notna().to_numpy().sum(), 1) * 100)
    # 재무
    D["재무 필러(0으로 채워진 빈 행) 처리 건수"] = P.stat
    for k in ("손익계산서.매출액", "손익계산서.영업이익", "손익계산서.당기순이익", "현금흐름.영업활동현금흐름", "재무상태표.자산총계", "재무상태표.자본총계"):
        M = P.frames.get(k)
        if M is not None:
            v = M.to_numpy()
            D[f"재무 {k}: 값 있음 비율(%)/0값 비율(%)"] = [round(float(np.isfinite(v).mean() * 100), 1), round(float((v == 0).sum() / max(np.isfinite(v).sum(), 1) * 100), 2)]
    # 실제 공시일 vs 추정
    if rel is not None and len(rel):
        has = ~np.isnat(P.act)
        # 분기말 월말 = est - (45 or 90)일 → 실제 지연일 = act - month_end
        mend = pd.to_datetime(pd.DataFrame({"year": P.months // 12, "month": (P.months % 12) + 1, "day": 1})) + pd.offsets.MonthEnd(0)
        mend = mend.to_numpy(dtype="datetime64[ns]")[:, None]
        days = ((P.act - mend) / np.timedelta64(1, "D"))
        q4 = ((P.est - mend) / np.timedelta64(1, "D")) == 90
        dd = np.where(has, days, np.nan)
        for lab, m in (("분기(1·2·3분기)", ~q4), ("결산(사업보고서)", q4)):
            v = dd[m & has]
            if len(v):
                assume = 90 if lab.startswith("결산") else 45
                D[f"실제 접수일 지연(분기말~접수) {lab}"] = {"건수": int(len(v)), "중앙값": float(np.median(v)), "p10": float(np.percentile(v, 10)), "p90": float(np.percentile(v, 90)),
                                                 f"가정({assume}일)보다 늦게 접수된 비율(%)": float((v > assume).mean() * 100)}
        D["재무 분기 중 실제 접수일을 찾은 비율(%)"] = float(has.sum() / max(np.isfinite(P.frames["손익계산서.매출액"].to_numpy()).sum(), 1) * 100)
        hc = ~np.isnat(P.corr) & has
        D["정기보고서 정정 접수가 있었던 비율(%, 실제 접수일 있는 건 중)"] = float(hc.sum() / max(has.sum(), 1) * 100)
        cl = ((P.corr - P.act) / np.timedelta64(1, "D"))[hc]
        if len(cl):
            D["정정 접수까지 일수 중앙값/p90"] = [float(np.nanmedian(cl)), float(np.nanpercentile(cl, 90))]
    # 생존편향 근사: 연도별 정기보고서 제출 종목수 vs 일봉 종목수
    if rel is not None and len(rel):
        r = rel.copy()
        r["y"] = r["ym"] // 100
        cnt = r[r["ym"] % 100 == 12].groupby("y")["code"].nunique()
        both = {}
        for y, c in cnt.items():
            if 2010 <= y <= 2025:
                have = C.loc[f"{y}-12-01":f"{y}-12-31"].notna().any().sum()
                both[int(y)] = {"사업보고서 제출 종목수(공시)": int(c), "그 해 12월 일봉이 있는 종목수(패널)": int(have)}
        D["생존편향 근사: 사업보고서 제출 종목수 vs 일봉 종목수"] = both
    # 상장주식수 소급 오차(실제 15_KRX vs 현재 주식수 × 종가)
    ma = S.get("mcap_act")
    if ma is not None:
        proxy = S["mcap_proxy"].reindex_like(ma)
        ratio = (proxy / ma).replace([np.inf, -np.inf], np.nan)
        v = ratio.to_numpy().ravel()
        v = v[np.isfinite(v)]
        if len(v):
            D["시총 근사(현재 주식수×수정종가) / 실제 시총: 분위수(2023-12~)"] = {q: round(float(np.percentile(v, q)), 3) for q in (5, 25, 50, 75, 95)}
            D["시총 근사가 실제와 5% 이상 다른 종목-일 비율(%)"] = float((np.abs(v - 1) > 0.05).mean() * 100)
            # 수정종가는 배당·분할로 과거 실제 종가와 다르므로 '시총 근사'는 과거로 갈수록 실제와 멀어진다 → 최근 기간만 측정 가능
    json.dump(D, open(os.path.join(out, "자료진단.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    return D


# ───────────────────────── 보조: 평가·표 ─────────────────────────
def phase_ks(eng, h, phase):
    return eng.phase_mask(h, phase)


def mk_row(model_id, area, phase, univ, spec, h, entry, st, extra=None):
    lo, hi = lib.PHASES[phase]
    r = {"model_id": model_id, "영역": area, "데이터 버전": DATA_VERSION, "표본 구분": phase, "기간(신호일)": f"{lo}~{hi if hi != '2099-12-31' else '자료 끝'}",
         "유니버스": univ, "선정": spec, "보유일": h, "진입 방식": entry, "비용(왕복 %)": 0.3}
    r.update({"회차수": st.get("rounds"), "커버리지(%)": st.get("coverage_pct"), "평균 선정 종목수": st.get("sel_mean"), "미체결·결측(%)": st.get("unfilled_pct"),
              "선택 평균수익(%)": st.get("mean_ret"), "비교군 평균(%)": st.get("mean_bench"), "비용 전 초과(%p)": st.get("excess_raw"),
              "비용 후 초과(%p)": st.get("excess_net"), "비용 후 초과 중앙값(%p)": st.get("excess_net_median"), "승률(%)": st.get("hit"),
              "초과 표준편차": st.get("std_excess"), "t(비용 후)": st.get("t_net"), "연환산 비율(평균/표준편차)": st.get("ratio_like"),
              "95%CI 하단": st.get("ci95_lo"), "95%CI 상단": st.get("ci95_hi"), "교체율": st.get("turnover"),
              "비용 후 초과(교체비용 반영)": st.get("excess_net_turnover_cost"),
              "복리 연수익(비용 후, %)": st.get("cagr_net"), "복리 연수익(비교군, %)": st.get("cagr_bench"), "연 변동성(%)": st.get("vol_ann"),
              "최대낙폭(회차 복리, %)": st.get("mdd_round")})
    if extra:
        r.update(extra)
    return r


def evaluate(eng, Srows, h, entry, spec, ks, phase, direction="high", Uover=None, gap_excl=False, extra_excl=None, with_comp=False, with_ci=True, cost_list=COSTS):
    T = eng.run(Srows, h, entry, spec, ks, direction, extra_excl=extra_excl, gap_excl=gap_excl, Uover=Uover)
    st = stats_of(T, h, 0.3, with_ci=with_ci)
    for c in cost_list:
        st2 = stats_of(T, h, c, with_ci=False)
        st[f"excess_net_c{c}"] = st2.get("excess_net")
    if with_comp:
        st.update(compound(T, 0.3, h))
    return T, st


def spec_txt(spec):
    return f"상위 {int(spec[1] * 100)}%" if spec[0] == "pct" else f"상위 {spec[1]}종목"


# ───────────────────────── 구역 2: 기존 모형 재현 ─────────────────────────
def reproduce_existing(S, out):
    """seed.oos_check 를 그대로 실행해 기존 표본외 검증 수치를 다시 낸다(운영 코드는 호출만)."""
    from seed import oos_check as oc
    res = oc.run(S["panel"], S["info_csv"], S["fin_dir"], S["idx_csv"], os.path.join(out, "재현_oos"), {"commit": os.environ.get("GITHUB_SHA", "local")})
    S_ = {k: v for k, v in res["S"].items()}
    old = None
    p = S.get("old_summary")
    if p and os.path.exists(p):
        old = json.load(open(p, encoding="utf-8")).get("요약")
    rows = []
    for k, v in S_.items():
        o = (old or {}).get(k, {})
        for key in ("n", "a", "b", "raw", "비용", "e", "hit", "recent", "recent_n", "t"):
            rows.append({"시험": k, "항목": key, "이번 재계산": v.get(key), "기존 저장값(12-07)": o.get(key),
                         "차이": (v.get(key) - o.get(key)) if isinstance(v.get(key), (int, float)) and isinstance(o.get(key), (int, float)) else None})
    pd.DataFrame(rows).to_csv(os.path.join(out, "재현_기존대비.csv"), index=False, encoding="utf-8-sig")
    S["repro"] = {"S": S_, "front": res["front"], "full": res["full"], "final": res["final"], "ok": res["ok"], "old": old}
    log("재현 A 주 시험:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in S_["A 주 시험 익일 종가"].items()})
    return S["repro"]


class _G:  # 기존 점수 이식용 최소 격자 정보
    def __init__(self, dates, codes, grid20):
        self.dates, self.codes = dates, codes
        self.grid = {h: list(range(lib.GRID0, len(dates) - h - 2, h)) for h in lib.HS}


def existing_scores(S, eng, out):
    """기존 점수(복합안2)를 우리 회차 격자에 올린다 + 변형(결측 엄격, 금융업 제외)."""
    from seed import oos_check as oc
    from seed import quant as q
    from seed.finfactors import fin_codes_from_index, load_fin_long
    from seed.newfactors import new_factors
    from seed.recheck import combo

    df = q.load_panel(S["panel"])
    df = df[df["date"] >= q.START["KR"]]
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]
    df = df[df["date"] <= full.index[-1]]
    C, V, base_f, U, fwd = q.factors(df, "KR")
    info = q.load_info(S["info_csv"])
    Cc, Vc, R, O, IND, IDXR, MCAP, _ = q.candidate_inputs(df, info)
    U = U.fillna(False)
    codes = fin_codes_from_index(S["idx_csv"])
    f = {k: v.reindex_like(C) for k, v in base_f.items()}
    f.update({k: v.reindex_like(C) for k, v in new_factors(Cc, Vc, R, O, IND, IDXR).items()})
    fl = load_fin_long(S["fin_dir"], C.columns)
    f.update(oc.pit_factors(fl, C, MCAP, IND, codes))
    isfin = IND.reindex(C.columns).isin(codes or set()).to_numpy()
    S["seed_f"], S["seed_U"], S["seed_C"], S["seed_isfin"] = f, U, C, isfin
    dates = eng.dates
    cols = eng.codes
    cidx = {c: j for j, c in enumerate(cols)}
    A = q.PLAN_AXES

    def rows_for(variant):
        M = {}
        for h in lib.HS:
            M[h] = np.full((len(eng.grid[h]), len(cols)), np.nan, dtype="float32")
        for h in (20,):
            for k, i in enumerate(eng.grid[h]):
                d = dates[i]
                if d not in f["hi52"].index:
                    continue
                if variant == "base":
                    sc, _, _, _ = oc.score_on(f, U, d, A, "sue")
                elif variant == "strict":        # 두 축 모두 있어야 점수
                    u = U.loc[d]
                    axes = []
                    for g in A:
                        rk = [f[kk].loc[d][u].rank(pct=True) for kk in g if kk in f]
                        axes.append(pd.concat(rk, axis=1).mean(axis=1, skipna=True))
                    Ax = pd.concat(axes, axis=1)
                    sc = Ax.mean(axis=1).where(Ax.notna().sum(axis=1) == 2).dropna()
                    o = f["sue"].loc[d][u].dropna()
                    if len(o) >= 50:
                        orank = o.rank(pct=True).reindex(sc.index)
                        sc = sc.where(orank.isna(), 0.8 * sc + 0.2 * orank)
                    oo = f["overnight_mom"].loc[d][u].dropna()
                    if len(oo) >= 50:
                        sc = sc.drop(index=[c for c in oo[oo >= oo.quantile(0.9)].index if c in sc.index])
                elif variant == "exfin":
                    Uf = U.copy()
                    Uf.loc[d, isfin] = False
                    sc, _, _, _ = oc.score_on(f, Uf, d, A, "sue")
                elif variant == "noover":
                    sc, _, _, _ = oc.score_on(f, U, d, A, None)
                for c, v in sc.items():
                    j = cidx.get(c)
                    if j is not None:
                        M[20][k, j] = v
        return M

    res = {}
    for v in ("base", "strict", "exfin", "noover"):
        res[v] = section(f"기존 점수 {v}", rows_for, v)
    # 가벼운 형태(날짜×종목 DataFrame)로 저장 — 별도 프로세스에서 계산해 메인에 넘긴다
    pk = {}
    for v, M in res.items():
        if M:
            pk[v] = pd.DataFrame(M[20], index=[dates[i] for i in eng.grid[20]], columns=cols)
    pd.to_pickle(pk, os.path.join(out, "exist_rows.pkl"))
    S["base_rows"] = res
    return res


# ───────────────────────── 구역 3: 단일 지표 선별 ─────────────────────────
def screen(S, eng, reg, out):
    """DEV·VAL 만 본다(최종 표본외는 여기서 계산하지 않는다)."""
    ks_d, ks_v = phase_ks(eng, 20, "DEV"), phase_ks(eng, 20, "VAL")
    ks_dv = np.union1d(ks_d, ks_v)
    rows, rounds = [], []
    fin_mask = S["fin_mask"]
    for m in reg:
        Sdf = m["_S"]
        if m["indicator_id"][0] in "EVQ":
            Sdf = Sdf.mask(fin_mask.reindex(index=Sdf.index, columns=Sdf.columns))
        Sr = eng.rows_of(Sdf, 20)
        m["_cov"] = float(np.isfinite(Sr[ks_dv]).mean()) if len(ks_dv) else np.nan
        for direction in ("high", "low"):
            T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks_dv, direction)
            Tl = T.drop(columns=["sel"], errors="ignore").copy()
            Tl["indicator_id"], Tl["direction"] = m["indicator_id"], direction
            rounds.append(Tl)
            res = {}
            for ph, ks in (("DEV", ks_d), ("VAL", ks_v)):
                t = T[T["k"].isin(ks)]
                res[ph] = stats_of(t, 20, 0.3, with_ci=False)
            rows.append({"indicator_id": m["indicator_id"], "direction": direction, "DEV": res["DEV"], "VAL": res["VAL"],
                         "cov_sel": 1 - (T["선정수"] == 0).mean() if len(T) else np.nan})
    S["screen_rounds"] = pd.concat(rounds, ignore_index=True)
    # 판정(결과를 보기 전에 정한 규칙)
    from scipy.stats import norm
    recs = []
    for r in rows:
        d, v = r["DEV"], r["VAL"]
        t, n = d.get("t_net"), d.get("rounds", 0)
        p = 2 * (1 - norm.cdf(abs(t))) if t is not None and np.isfinite(t) else np.nan
        recs.append({"indicator_id": r["indicator_id"], "direction": r["direction"], "dev_n": n, "dev_net": d.get("excess_net"), "dev_t": t, "dev_hit": d.get("hit"),
                     "dev_p": p, "val_n": v.get("rounds", 0), "val_net": v.get("excess_net"), "val_t": v.get("t_net"), "val_hit": v.get("hit"),
                     "dev_cov": d.get("coverage_pct"), "dev_sel": d.get("sel_mean")})
    Z = pd.DataFrame(recs)
    # BH 보정(방향 포함 전체 검정 수 기준)
    pv = Z["dev_p"].fillna(1.0).to_numpy()
    order = np.argsort(pv)
    q = np.empty(len(pv))
    q[order] = np.minimum.accumulate((pv[order] * len(pv) / (np.arange(len(pv)) + 1))[::-1])[::-1]
    Z["dev_bh_q"] = np.minimum(q, 1.0)

    def verdict(r):
        if (r["dev_n"] or 0) < 30 or (r["val_n"] or 0) < 15:
            return "보류(표본 부족)"
        if r["dev_t"] >= 2.0 and r["val_net"] > 0 and r["val_hit"] >= 50:
            return "채택 후보"
        if r["dev_t"] >= 1.0 and r["val_net"] > 0:
            return "보류(약함)"
        return "제외"
    Z["verdict"] = Z.apply(verdict, axis=1)
    S["screen"] = Z
    Z.to_csv(os.path.join(out, "단일지표_선별.csv"), index=False, encoding="utf-8-sig")
    log("단일 지표 선별:", Z["verdict"].value_counts().to_dict(), "검정 수", len(Z))
    return Z


# ───────────────────────── 구역 4: 복합 ─────────────────────────
DOMAIN_DEFAULT = {"가격": "P01_hi52", "추세": "P05_ma60gap", "수급": "F_frg20", "실적": "E_op_yoy", "가치": "V_cfo_ev", "업종": "S_leader60"}


def composite(Sdict, comps, strict=True):
    R = [Sdict[c].rank(axis=1, pct=True) for c in comps]
    A = np.stack([r.to_numpy(dtype="float32") for r in R], axis=0)
    cnt = np.isfinite(A).sum(axis=0)
    m = np.nanmean(A, axis=0)
    need = len(comps) if strict else max(1, math.ceil(len(comps) * 0.5))
    m = np.where(cnt >= need, m, np.nan)
    return pd.DataFrame(m, index=R[0].index, columns=R[0].columns)


def build_combos(S, reg):
    byid = {m["indicator_id"]: m for m in reg}
    Z = S["screen"]
    chosen = {}
    for dom, prefixes in (("가격", ("P01", "P02", "P04", "P10")), ("추세", ("P05", "P06")), ("수급", ("F_frg", "F_ins", "F_cobuy", "F_pens", "F_trust", "F_fin")),
                          ("실적", ("E_",)), ("가치", ("V_", "Q_")), ("업종", ("S_", "F_indflow"))):
        z = Z[(Z["direction"] == "high") & Z["indicator_id"].str.startswith(prefixes)].copy()
        z = z[z["val_net"] > 0]
        chosen[dom] = z.sort_values("dev_t", ascending=False)["indicator_id"].iloc[0] if len(z) else None
    S["domain_best"] = chosen
    default = {k: v for k, v in DOMAIN_DEFAULT.items() if v in byid}
    pairs = [("실적+수급", ("실적", "수급")), ("가치+성장(실적)", ("가치", "실적")), ("가치+실적", ("가치", "실적")), ("추세+수급", ("추세", "수급")),
             ("실적+추세", ("실적", "추세")), ("업종+수급", ("업종", "수급")), ("가격+수급", ("가격", "수급")), ("다중영역", ("가격", "수급", "실적", "가치", "업종"))]
    seen, combos = set(), []
    for tag, doms in pairs:
        for src, mp in (("고정대표", default), ("DEV·VAL 최선", chosen)):
            comps = [mp.get(d) for d in doms]
            if any(c is None or c not in byid for c in comps):
                continue
            key = tuple(sorted(comps))
            if key in seen:
                continue
            seen.add(key)
            combos.append({"model_id": f"CMB_{tag}_{src}", "tag": tag, "src": src, "comps": comps})
    S["combos"] = combos
    return combos



# ───────────────────────── 구역 5: 잠금 → 복합 → 최종 표본외 → 민감도 → 가격대 → 산출물 ─────────────────────────
def finalize(S, eng, reg, out, meta):
    Z = S.get("screen")
    byid = {m["indicator_id"]: m for m in reg}
    Sd = {m["indicator_id"]: (m["_S"].mask(S["fin_mask"].reindex_like(m["_S"])) if m["indicator_id"][0] in "EVQ" else m["_S"]) for m in reg}
    S["Sd"] = Sd
    adopt = []
    if Z is not None:
        adopt = Z[Z["verdict"] == "채택 후보"][["indicator_id", "direction"]].values.tolist()
    combos = section("복합 정의", build_combos, S, reg) or []
    lock = {"채택 후보(단일)": adopt, "복합": [{k: c[k] for k in ("model_id", "comps")} for c in combos], "고정 대표": DOMAIN_DEFAULT,
            "DEV·VAL 최선": S.get("domain_best"), "기준 모형": "기존 복합안2(변형 포함)", "시각": lib.now_kst()}
    blob = json.dumps(lock, ensure_ascii=False, sort_keys=True, default=str)
    lock["sha256"] = hashlib.sha256(blob.encode()).hexdigest()
    json.dump(lock, open(os.path.join(out, "잠금_최종표본외전.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("최종 표본외 전 잠금:", lock["sha256"][:12], "단일 채택 후보", len(adopt), "복합", len(combos))

    # 모델 목록: (model_id, 영역, Srows 생성 함수, direction)
    models = []
    for m in ("base", "strict", "exfin", "noover"):
        M = (S.get("base_rows") or {}).get(m)
        if M:
            models.append({"id": f"EXIST_{m}", "area": "기존 모형(복합안2)" + {"base": "", "strict": " · 두 축 모두 필요", "exfin": " · 금융업 제외 유니버스", "noover": " · 서프라이즈 가산 없음"}[m],
                           "rows": {20: M[20]}, "dir": "high", "grid20_only": True})
    for iid, d in adopt:
        models.append({"id": f"IND_{iid}_{d}", "area": byid[iid]["영역"], "S": Sd[iid], "dir": d})
    for c in combos:
        models.append({"id": c["model_id"], "area": "복합", "S": composite(Sd, c["comps"], True), "dir": "high", "comps": c["comps"]})
    models.append({"id": "BENCH_RANDOM_TOP", "area": "무작위 대조", "S": pd.DataFrame(np.random.default_rng(11).random(Sd[next(iter(Sd))].shape).astype("float32"),
                                                                              index=Sd[next(iter(Sd))].index, columns=Sd[next(iter(Sd))].columns), "dir": "high"})
    S["models"] = models
    rows, rounds = [], []
    specs = [("pct", 0.1), ("n", 5), ("n", 10), ("n", 20), ("n", 50)]
    phases = ["DEV", "VAL", "FINAL", "RECENT", "ALL"]
    for mod in models:
        t0 = time.time()
        for h in lib.HS:
            if mod.get("grid20_only") and h != 20:
                continue
            Sr = mod["rows"][h] if "rows" in mod else eng.rows_of(mod["S"], h)
            for entry in ("open1", "close1"):
                for spec in specs:
                    for ph in phases:
                        ks = phase_ks(eng, h, ph)
                        if len(ks) == 0:
                            continue
                        T, st = evaluate(eng, Sr, h, entry, spec, ks, ph, mod["dir"], with_comp=(h == 20 and spec[0] == "pct" and entry == "open1"), with_ci=(spec[0] == "pct"))
                        rows.append(mk_row(mod["id"], mod["area"], ph, "유동성 통과 전체(기존 기준)", spec_txt(spec), h, entry, st, {k: v for k, v in st.items() if k.startswith("excess_net_c")}))
                        if h == 20 and entry == "open1" and spec in (("pct", 0.1), ("n", 20)):
                            Tl = T.drop(columns=["sel"], errors="ignore").copy()
                            if ph == "ALL":
                                Tl["model_id"], Tl["선정"], Tl["표본 구분"] = mod["id"], spec_txt(spec), "ALL"
                                Tl["비용"] = 0.3
                                Tl["순초과"] = Tl["a"] - Tl["b"] - 0.3
                                Tl["보유일"], Tl["진입 방식"] = h, entry
                                Tl["구간"] = Tl["신호일"].map(lambda d: "DEV" if d < "2019-01-01" else ("VAL" if d < "2023-01-01" else "FINAL"))
                                rounds.append(Tl)
        log(f"모델 {mod['id']} 평가 {time.time() - t0:.0f}초")
    V = pd.DataFrame(rows)
    S["V"] = V
    # 유니버스 민감도(주 설정 pct10·20일·open1) — 기존 모형·채택 후보·복합
    sens = []
    isfin = S["fin_mask"].iloc[0].to_numpy()
    mk = S.get("market")
    univs = {"유동성 통과 + 금융업 제외": ~isfin[None, :], "대형(20일 평균 거래대금 50억원 이상)": (S["W"]["VAL"].rolling(20, min_periods=15).mean() >= 5e9).reindex(index=eng.dates, columns=eng.codes).fillna(False).to_numpy()}
    if mk is not None:
        for nm, key in (("코스피", ("유가증권", "KOSPI", "STK", "코스피")), ("코스닥", ("코스닥", "KOSDAQ", "KSQ"))):
            msk = mk.astype(str).str.contains("|".join(key), na=False).to_numpy()
            univs[f"{nm}만"] = np.broadcast_to(msk[None, :], (eng.n, eng.N))
    for mod in models:
        Sr = mod["rows"][20] if "rows" in mod else eng.rows_of(mod["S"], 20)
        for un, mask in univs.items():
            Uo = eng.U & mask
            for ph in ("DEV", "VAL", "FINAL"):
                ks = phase_ks(eng, 20, ph)
                T, st = evaluate(eng, Sr, 20, "open1", ("pct", 0.1), ks, ph, mod["dir"], Uover=Uo, with_ci=False)
                # 비교군도 같은 유니버스로
                bm = []
                for k in ks:
                    i = eng.grid[20][k]
                    r = eng.ret[(20, "open1")][k][Uo[i]]
                    bm.append(np.nanmean(r) if np.isfinite(r).any() else np.nan)
                T = T.copy()
                T["b"] = np.array(bm)
                st = stats_of(T, 20, 0.3, with_ci=False)
                sens.append(mk_row(mod["id"], mod["area"], ph, un, "상위 10%", 20, "open1", st))
        # 상한가 갭 미체결, 겹침(체결 지연) 등
        for ph in ("DEV", "VAL", "FINAL"):
            ks = phase_ks(eng, 20, ph)
            T, st = evaluate(eng, Sr, 20, "open1", ("pct", 0.1), ks, ph, mod["dir"], gap_excl=True, with_ci=False)
            sens.append(mk_row(mod["id"], mod["area"], ph, "유동성 통과 전체 · 상한가 갭(≥+29%) 미체결 처리", "상위 10%", 20, "open1", st))
    S["V"] = pd.concat([V, pd.DataFrame(sens)], ignore_index=True)

    # 시장 국면별(신호일 시점 시장 60일 수익률) — 주 설정
    R = S["W"]["C"].pct_change(fill_method=None)
    mk60 = ((1 + R.where(eng.U).mean(axis=1).fillna(0)).rolling(60).apply(np.prod, raw=True) - 1)
    reg_rows = []
    for mod in models:
        Sr = mod["rows"][20] if "rows" in mod else eng.rows_of(mod["S"], 20)
        ks = phase_ks(eng, 20, "ALL")
        T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks, mod["dir"])
        T["mk60"] = [mk60.iloc[eng.grid[20][k]] * 100 for k in T["k"]]
        for lab, m in (("상승장(시장 60일 +5% 초과)", T["mk60"] > 5), ("하락장(−5% 미만)", T["mk60"] < -5), ("횡보장(±5% 이내)", (T["mk60"] >= -5) & (T["mk60"] <= 5))):
            st = stats_of(T[m], 20, 0.3, with_ci=False)
            reg_rows.append(mk_row(mod["id"], mod["area"], "ALL", f"시장 국면: {lab}", "상위 10%", 20, "open1", st))
    S["V"] = pd.concat([S["V"], pd.DataFrame(reg_rows)], ignore_index=True)

    if rounds:
        S["rounds"] = pd.concat(rounds, ignore_index=True)

    section("겹침 보유 HAC 확인", hac_check, S, eng, models)
    section("선정 지표 간 상관", corr_check, S, eng, models)
    section("가격대 검증", price_band_study, S, eng, reg, out)
    section("산출물 작성", write_outputs, S, eng, reg, out, meta)


def hac_check(S, eng, models):
    """겹치는 매일 시작 수익률(상위 10%, 20일, open1)에 뉴이-웨스트 t. 기존 모형·채택 후보·복합 중 일부."""
    rows = []
    n = eng.n
    for mod in models[:12]:
        if "rows" in mod:
            continue
        Sm = mod["S"].reindex(index=eng.dates, columns=eng.codes).to_numpy(dtype="float32")
        ex = {"DEV": [], "VAL": [], "FINAL": []}
        for i in range(lib.GRID0, n - 22):
            d = eng.dates[i]
            ph = "DEV" if "2011-01-01" <= d <= "2018-12-31" else ("VAL" if "2019-01-01" <= d <= "2022-12-31" else ("FINAL" if d >= "2023-01-01" else None))
            if ph is None or i + 20 >= n:
                continue
            s = Sm[i] if mod["dir"] == "high" else -Sm[i]
            sel = Engine.pick(s.astype(float), eng.U[i], ("pct", 0.1))
            if sel is None:
                continue
            ent, exi = eng.O[i + 1], eng.C[i + 20]
            with np.errstate(divide="ignore", invalid="ignore"):
                r = (exi / ent - 1) * 100
            r = np.where(eng.VOL[i + 1] > 0, r, np.nan)
            a = np.nanmean(r[sel]) if np.isfinite(r[sel]).any() else np.nan
            b = np.nanmean(r[eng.U[i]]) if np.isfinite(r[eng.U[i]]).any() else np.nan
            ex[ph].append(a - b - 0.3)
        for ph, v in ex.items():
            v = np.array(v)
            rows.append({"model_id": mod["id"], "표본 구분": ph, "겹침 관측수(일)": int(np.isfinite(v).sum()), "비용 후 초과 평균(%p)": float(np.nanmean(v)) if len(v) else np.nan,
                         "NW t(lag=20)": lib.nw_t(v, 20)})
    S["hac"] = pd.DataFrame(rows)


def corr_check(S, eng, models):
    """선정된 단일 지표·복합 점수들의 평균 교차 순위상관(20일 격자 날짜)."""
    ms = [m for m in models if "S" in m and m["id"] != "BENCH_RANDOM_TOP"][:14]
    if len(ms) < 2:
        return
    ks = phase_ks(eng, 20, "ALL")
    mats = {m["id"]: eng.rows_of(m["S"], 20) for m in ms}
    ids = list(mats)
    C = np.full((len(ids), len(ids)), np.nan)
    for a in range(len(ids)):
        for b in range(a, len(ids)):
            cs = []
            for k in ks[::3]:
                x, y = mats[ids[a]][k], mats[ids[b]][k]
                ok = np.isfinite(x) & np.isfinite(y) & eng.U[eng.grid[20][k]]
                if ok.sum() > 50:
                    cs.append(pd.Series(x[ok]).corr(pd.Series(y[ok]), method="spearman"))
            C[a, b] = C[b, a] = np.nanmean(cs) if cs else np.nan
    S["corr"] = pd.DataFrame(C, index=ids, columns=ids)


def price_band_study(S, eng, reg, out):
    W = S["W"]
    A = pricebands.prepare(eng, W, {})
    out_rows, defs = [], []
    # 입력 선정: 기존 모형 + 첫 채택 단일/복합(있으면)
    cand = [("EXIST_base", (S.get("base_rows") or {}).get("base"))]
    for mod in S["models"]:
        if mod["id"].startswith("CMB_") and mod["id"].endswith("DEV·VAL 최선") and len(cand) < 3:
            cand.append((mod["id"], {20: eng.rows_of(mod["S"], 20)}))
    for mid, rows in cand:
        if rows is None:
            continue
        Sr = rows[20]
        for ph in ("DEV", "VAL", "FINAL"):
            ks = phase_ks(eng, 20, ph)
            T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks)
            sel = {int(r.k): r.sel for r in T.itertuples() if isinstance(r.sel, np.ndarray)}
            D = pricebands.run_bands(eng, A, sel, list(sel))
            agg = pricebands.aggregate(D, T)
            for r in agg:
                r.update({"선정 모델": mid, "표본 구분": ph})
                out_rows.append(r)
    S["bands"] = pd.DataFrame(out_rows)
    # 가치 게이트(적정가 대비 싼 정도) — 기존 모형 선정 종목을 자기 역사 대비 이익수익률로 나눠 비교
    gate = []
    if "V_ey_rel" in S["Sd"]:
        Sr = (S.get("base_rows") or {}).get("base")
        Er = eng.rows_of(S["Sd"]["V_ey_rel"], 20)
        if Sr is not None:
            for ph in ("DEV", "VAL", "FINAL"):
                ks = phase_ks(eng, 20, ph)
                T = eng.run(Sr[20], 20, "open1", ("pct", 0.1), ks)
                R = eng.ret[(20, "open1")]
                a_cheap, a_exp, bb = [], [], []
                for r in T.itertuples():
                    if not isinstance(r.sel, np.ndarray):
                        continue
                    e = Er[r.k][r.sel]
                    rr = R[r.k][r.sel]
                    ch, ex = rr[e > 0], rr[e <= 0]
                    if np.isfinite(ch).sum() >= 3 and np.isfinite(ex).sum() >= 3:
                        a_cheap.append(np.nanmean(ch)); a_exp.append(np.nanmean(ex)); bb.append(r.b)
                gate.append({"표본 구분": ph, "회차수": len(bb), "역사적으로 싼 쪽(ey_rel>0) 평균(%)": float(np.mean(a_cheap)) if bb else np.nan,
                             "나머지 평균(%)": float(np.mean(a_exp)) if bb else np.nan, "비교군(%)": float(np.mean(bb)) if bb else np.nan})
    S["gate"] = pd.DataFrame(gate)


def write_outputs(S, eng, reg, out, meta):
    Z = S.get("screen")
    # 지표정의
    dfn = []
    zmap = {}
    if Z is not None:
        for r in Z.itertuples():
            zmap[(r.indicator_id, r.direction)] = r
    for m in reg:
        h, l = zmap.get((m["indicator_id"], "high")), zmap.get((m["indicator_id"], "low"))
        status, why = "미검증", ""
        if h is not None:
            status = h.verdict if h.verdict != "제외" else "제외"
            why = f"DEV({h.dev_n}회) 순초과 {fmt(h.dev_net)}%p t={fmt(h.dev_t, 1)} / VAL({h.val_n}회) {fmt(h.val_net)}%p 승률 {fmt(h.val_hit, 0)}% · 역방향 DEV {fmt(l.dev_net)}%p t={fmt(l.dev_t, 1)} / VAL {fmt(l.val_net)}%p, 커버리지(선정 가능 회차) {fmt(m.get('_cov', np.nan) * 100, 0)}%"
            if l is not None and l.verdict == "채택 후보":
                status = "역방향 채택 후보"
        row = {k: m[k] for k in ("indicator_id", "영역", "명칭", "계산식", "필요 컬럼", "단위", "최소 이력", "정보 이용 가능 시점", "결측 처리", "방향", "평가/검토 기준", "적용 대상")}
        row["상태"], row["근거"] = status, why
        dfn.append(row)
    held = [("G_forecast", "성장", "실적 전망치 수준·변화·중장기 성장률", "컨센서스/추정치 과거 이력 필요", "—", "—", "—", "—", "—", "—", "—", "보류",
             "메리츠 예상치(A) 행은 현재 시점 값만 있고 과거 이력이 없음 → 과거에 적용하지 않음(지시문 규칙). 영업이익 예상치는 전부 0(미제공)"),
            ("S_consensus", "실적", "실제 컨센서스 기반 서프라이즈", "발표 시점 컨센서스 이력 필요", "—", "—", "—", "—", "—", "—", "—", "보류", "컨센서스 과거 이력 없음. 통계적 SUE(E_sue/E_pead)로만 대체 검증, 둘을 구분"),
            ("F_program", "수급", "프로그램 매매 순매수", "03_투자자·프로그램 '프로그램' 구분의 순매수 열", "—", "—", "—", "—", "—", "—", "—", "보류", "프로그램 구분 행에서 순매수 값 열이 확인되지 않음(열 정의 불명) → 검증 보류"),
            ("T_target", "가격대", "목표주가", "발표일 이력 필요", "—", "—", "—", "—", "—", "—", "—", "보류", "목표주가 발표일 이력 자료 없음(텔레그램 최근 수집분은 기간이 짧아 통계 검증 불가)"),
            ("V_peer", "가치·건전성", "업종 상대 가치(업종 내 순위)", "업종 구분 현재값만 있음", "—", "—", "—", "—", "—", "—", "—", "보류", "업종 분류가 현재 한 장(과거 변화 미반영)이라 업종 상대 가치는 참고만"),
            ("G_growth_mid", "성장", "중장기 성장률(3~5년 CAGR)", "재무 3~5년 이력으로 계산 가능", "—", "—", "—", "—", "—", "—", "—", "미검증", "이번 시한 내 미실시(E_ 계열 전년비·지속성으로 대체 점검)")]
    for t in held:
        dfn.append(dict(zip(["indicator_id", "영역", "명칭", "계산식", "필요 컬럼", "단위", "최소 이력", "정보 이용 가능 시점", "결측 처리", "방향", "평가/검토 기준", "적용 대상", "상태", "근거"], list(t[:1]) + list(t[1:3]) + [t[3]] + ["—"] * 8 + [t[-2], t[-1]])))
    pd.DataFrame(dfn).to_csv(os.path.join(out, "03_실증연구_지표정의.csv"), index=False, encoding="utf-8-sig")
    # 검증결과
    V = S["V"].copy()
    for c in ("선택 평균수익(%)",):
        pass
    V.to_csv(os.path.join(out, "03_실증연구_검증결과.csv"), index=False, encoding="utf-8-sig")
    # 회차별
    if "rounds" in S:
        Rr = S["rounds"].rename(columns={"a": "수익률(선택, %)", "b": "벤치마크(비교군 평균, %)", "미체결결측": "미체결·결측수"})
        Rr = Rr.drop(columns=["k", "i"], errors="ignore")
        Rr.to_csv(os.path.join(out, "03_실증연구_회차별결과.csv.gz"), index=False, encoding="utf-8-sig", compression="gzip")
    if "screen_rounds" in S:
        S["screen_rounds"].to_csv(os.path.join(out, "03_실증연구_회차별결과_단일지표선별.csv.gz"), index=False, encoding="utf-8-sig", compression="gzip")
    # 가격대정의
    methods = pricebands.make_methods()
    forms = {"M0_market": ("다음 거래일 시가 체결", "—", "—", "—", "신호일 다음 날 시가(기준선)"),
             "PB1_atr05": ("매수 검토 상단 = C_t − 0.5×ATR14", "C_t, ATR14", "C_t−1.0×ATR14", "C_t−0.5×ATR14", "대기 5거래일 · 갱신: 다음 신호일마다 다시 계산"),
             "PB1_atr10": ("매수 검토 하단 = C_t − 1.0×ATR14", "C_t, ATR14", "C_t−1.0×ATR14", "C_t−0.5×ATR14", "대기 5거래일 · 갱신: 다음 신호일마다 다시 계산"),
             "PB2_ma20": ("이동평균 눌림 상단 = min(C_t, MA20_t)", "C_t, MA20", "MA60", "MA20", "대기 5거래일 · 갱신: 신호일마다"),
             "PB2_ma60": ("이동평균 눌림 하단 = min(C_t, MA60_t)", "C_t, MA60", "MA60", "MA20", "대기 5거래일 · 갱신: 신호일마다"),
             "BO1_hh20": ("돌파 매수 = 최근 20거래일 최고가", "H(20일)", "20일 최고가", "20일 최고가+0.5×ATR14", "대기 5거래일(스톱 주문 가정) · 갱신: 신호일마다"),
             "VP1_vwap60": ("거래량 가중 평균가(종가 기준 근사) = Σ(C×VOL)/ΣVOL (60일) — 매물대 대리지표", "C, VOL", "VWAP60−0.5×ATR14", "VWAP60", "대기 5거래일 · 일봉으론 실제 체결가·매물대를 알 수 없어 대리지표")}
    B = S.get("bands")
    prow = []
    for mid in methods:
        f = forms[mid]
        row = {"method_id": mid, "산식": f[0], "입력": f[1], "가격 하한": f[2], "가격 상한": f[3], "적정가": "별도(V_ 지표 기반 적정가는 아래 V1)", "위험 재점검 기준": "체결가 − 2×ATR14 하회",
               "산출 시점·유효기간·갱신 조건": f[4], "데이터 부족 상태": "ATR14·이동평균·VWAP60 결측 또는 거래정지·상한가 시초면 '지표 결측/체결 불가'로 출력", "한계": "일봉만 사용; 실제 호가·체결 순서 미확인; 같은 날 위험·체결 순서는 '불확실'로 분리"}
        if B is not None and len(B):
            for ph in ("DEV", "VAL", "FINAL"):
                g = B[(B["method_id"] == mid) & (B["표본 구분"] == ph) & (B["선정 모델"] == "EXIST_base")]
                if len(g):
                    r = g.iloc[0]
                    row[f"{ph} 진입가능률(%)"] = r.get("진입가능률(%)")
                    row[f"{ph} 20일 평균(%)"] = r.get("20일 평균(%)")
                    row[f"{ph} 같은 종목 시장가 대비(%p)"] = r.get("같은 종목 시장가 대비 20일 차이(%p)")
                    row[f"{ph} 체결분 초과(비용 후)"] = r.get("체결분 평균 초과(비용 후, %p)")
                    row[f"{ph} 미체결=현금 초과(비용 후)"] = r.get("미체결=현금 초과(비용 후, %p)")
                    row[f"{ph} MAE 평균(%)"] = r.get("MAE 평균(%)")
                    row[f"{ph} MFE 평균(%)"] = r.get("MFE 평균(%)")
                    row[f"{ph} 위험도달(%)"] = r.get("위험구간 도달(%)")
                    row[f"{ph} 위험 불확실(%)"] = r.get("위험 불확실(%)")
        prow.append(row)
    G = S.get("gate")
    prow.append({"method_id": "V1_value_gate", "산식": "적정가 대용: 이익수익률(흑자)이 자기 역사(750거래일) 중앙값보다 높으면 '싼 쪽' — 매수 검토 구간 필터", "입력": "TTM 순이익, 시총, 750일 중앙값",
                 "가격 하한": "미정의(가치 필터이므로 가격 하한 없음)", "가격 상한": "적정 시총 = TTM 순이익/자기역사 중앙 이익수익률 → 적정가 = 종가×적정 시총/현재 시총(시총 소급 오차 있음)", "적정가": "위 식(참고용 근사)",
                 "위험 재점검 기준": "다음 분기 공개로 TTM 순이익이 바뀌면 재계산", "산출 시점·유효기간·갱신 조건": "재무 공개 가능일마다 갱신, 이후 일 단위", "데이터 부족 상태": "흑자 8분기 이력·시총 없으면 '적정가 계산 불가'",
                 "한계": "상장주식수 소급 근사·정정 재무 미반영. 단기 매수 구간과 적정가는 별개"})
    if G is not None and len(G):
        for _, r in G.iterrows():
            prow[-1][f"{r['표본 구분']} 싼 쪽/나머지/비교군(%)"] = f"{fmt(r['역사적으로 싼 쪽(ey_rel>0) 평균(%)'])}/{fmt(r['나머지 평균(%)'])}/{fmt(r['비교군(%)'])} ({r['회차수']}회)"
    prow.append({"method_id": "T1_target_price", "산식": "목표주가 참고(보류)", "한계": "발표일 이력 없음 — 검증 못 함. 목표가는 확정 수익이 아님"})
    pd.DataFrame(prow).to_csv(os.path.join(out, "03_실증연구_가격대정의.csv"), index=False, encoding="utf-8-sig")
    if B is not None:
        B.to_csv(os.path.join(out, "가격대_상세.csv"), index=False, encoding="utf-8-sig")
    for k, nm in (("hac", "겹침HAC.csv"), ("corr", "지표상관.csv"), ("gate", "가치게이트.csv")):
        if k in S and S[k] is not None:
            S[k].to_csv(os.path.join(out, nm), encoding="utf-8-sig", index=(k == "corr"))
    json.dump({"meta": meta, "log_tail": LOG[-40:]}, open(os.path.join(out, "요약정보.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)


def exist_phase(src, out, do_repro=True, do_scores=True):
    S = {"panel": f"{src}/12_퀀트/패널_KR.parquet", "info_csv": f"{src}/12_퀀트/종목정보_KR.csv", "fin_dir": f"{src}/04_재무/KR",
         "idx_csv": f"{src}/idx/idx.csv", "old_summary": f"{src}/12_퀀트/표본외검증_KR/요약.json"}
    gi = json.load(open(os.path.join(out, "grid_info.json")))
    dates, codes = gi["dates"], gi["codes"]
    grid20 = list(range(lib.GRID0, len(dates), 20))
    if do_repro:
        section("기존 모형 재현(oos_check)", reproduce_existing, S, out)
    rp = S.get("repro")
    if rp:
        def clean(o):
            if isinstance(o, dict):
                return {str(k): clean(v) for k, v in o.items()}
            if isinstance(o, (list, tuple)):
                return [clean(x) for x in o]
            if isinstance(o, (np.floating, np.integer)):
                return o.item()
            if isinstance(o, (int, float, str, bool)) or o is None:
                return o
            return str(o)
        json.dump(clean({"S": rp["S"], "ok": rp["ok"], "old": rp["old"]}), open(os.path.join(out, "재현_결과.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    class E:
        pass
    e = _G(dates, codes, grid20)
    if do_scores:
        section("기존 점수 격자 이식", existing_scores, S, e, out)
    return S


# ───────────────────────── 메인 ─────────────────────────
def main():
    global T0
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip", default="")
    ap.add_argument("--phase", default="main")
    a = ap.parse_args()
    out = a.out
    os.makedirs(out, exist_ok=True)
    if a.phase == "exist":
        return exist_phase(a.src, out)
    if a.phase == "exist_repro":
        return exist_phase(a.src, out, True, False)
    if a.phase == "exist_scores":
        return exist_phase(a.src, out, False, True)
    skip = set(x for x in a.skip.split(",") if x)
    src = a.src
    S = {"panel": f"{src}/12_퀀트/패널_KR.parquet", "info_csv": f"{src}/12_퀀트/종목정보_KR.csv", "fin_dir": f"{src}/04_재무/KR",
         "idx_csv": f"{src}/idx/idx.csv", "old_summary": f"{src}/12_퀀트/표본외검증_KR/요약.json"}
    meta = {"commit": os.environ.get("GITHUB_SHA", "local"), "start": lib.now_kst(), "limit": a.limit}
    if os.path.exists(S["panel"]):
        meta["panel_sha256"] = hashlib.sha256(open(S["panel"], "rb").read()).hexdigest()
    log("일봉 읽기")
    only = set(pd.read_csv(S["info_csv"], dtype={"code": str})["code"]) if os.path.exists(S["info_csv"]) else None
    log("종목정보 기준 종목 수(ETF 등 제외):", len(only) if only else None)
    W = lib.load_bars(f"{src}/02_일봉/KR", a.limit, only)
    C = W["C"]
    log("일봉", C.shape, C.index[0], C.index[-1])
    dates = list(C.index)
    codes = list(C.columns)
    log("수급 읽기")
    F = lib.load_flow(f"{src}/03_투자자·프로그램/KR", codes)
    for k in F:
        F[k] = F[k].reindex(index=dates, columns=codes)
    log("재무·공시 읽기")
    fl = lib.load_fin_long(S["fin_dir"], set(codes))
    rel = lib.load_actual_release(f"{src}/07_공시/KR") if os.path.isdir(f"{src}/07_공시/KR") else None
    P = lib.FinPIT(fl, rel)
    log("재무 분기 항목", len(P.frames), "실제 접수일 찾음", P.stat.get("actual_found"))
    info = pd.read_csv(S["info_csv"], dtype={"code": str, "ind": str}).drop_duplicates("code").set_index("code")
    shares = info["shares"].reindex(codes)
    IND = info["ind"].dropna()
    mcap_proxy = C.mul(shares, axis=1)
    # 재무 금액 단위 점검: 최근 자산총계 / 시총(원) 의 로그 중앙값으로 단위 배수를 정한다(0·3·6·8 중 가까운 것)
    ast_last = P.frames["재무상태표.자산총계"].ffill().iloc[-1]
    ratio = (ast_last / mcap_proxy.iloc[-1]).replace([np.inf, -np.inf], np.nan)
    ratio = ratio[ratio > 0].dropna()
    lg = float(np.log10(ratio).median())
    cand = {0: 1.0, 3: 1e3, 6: 1e6, 8: 1e8}
    pw = min(cand, key=lambda k: abs((lg + k) - 0.2))
    S["fin_unit"] = {"log10(자산총계/시총 근사) 중앙값": round(lg, 2), "적용 배수(자료 값 × 배수 = 원)": cand[pw]}
    log("재무 단위 점검:", S["fin_unit"])
    P.scale(cand[pw])
    # 실제 시총(15_KRX, 2023-12~)
    mcap_act = None
    fs = sorted(glob.glob(f"{src}/15_KRX/상장주식수_시가총액/*/*.csv"))
    if fs:
        parts = [pd.read_csv(f, encoding="utf-8-sig", dtype=str, usecols=lambda c: c in ("기준일", "종목코드", "시가총액")) for f in fs]
        k = pd.concat(parts)
        k["date"] = lib.nd(k["기준일"])
        k["code"] = k["종목코드"].str.strip().str.zfill(6)
        k["m"] = lib.num(k["시가총액"])
        mcap_act = k.pivot_table(index="date", columns="code", values="m", aggfunc="last").reindex(index=dates, columns=codes)
        log("실제 시총", mcap_act.shape, int(mcap_act.notna().to_numpy().sum()))
    S.update({"W": W, "F": F, "P": P, "rel": rel, "mcap_proxy": mcap_proxy, "mcap_act": mcap_act})
    S["mcap_use"] = mcap_act.where(mcap_act.notna(), mcap_proxy) if mcap_act is not None else mcap_proxy
    # 유니버스
    V20 = W["VAL"].rolling(20, min_periods=15).mean()
    U = ((V20 >= lib.LIQ_VALUE) & (C >= lib.LIQ_PRICE)).fillna(False)
    from seed.finfactors import fin_codes_from_index
    fcodes = fin_codes_from_index(S["idx_csv"]) or set()
    isfin = IND.reindex(codes).isin(fcodes)
    S["fin_mask"] = pd.DataFrame(np.broadcast_to(isfin.to_numpy(), C.shape), index=C.index, columns=C.columns)
    log("금융업 종목", int(isfin.sum()), "업종 있는 종목", int(IND.reindex(codes).notna().sum()))
    # 시장 구분(15_KRX 종목기본정보)
    mk = None
    p = f"{src}/15_KRX/종목기본정보.csv"
    if os.path.exists(p):
        kb = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
        log("종목기본정보 열:", list(kb.columns))
        ccol = next((c for c in kb.columns if "종목코드" in c or c in ("code", "단축코드")), None)
        mcol = next((c for c in kb.columns if "시장" in c), None)
        if ccol and mcol:
            mk = pd.Series(kb[mcol].str.strip().to_numpy(), index=kb[ccol].str.strip().str.zfill(6)).reindex(codes)
            log("시장 구분", mk.value_counts().to_dict())
    S["market"] = mk

    section("자료 진단", diagnose, S, out)

    eng = Engine(W, U, dates)
    S["eng"] = eng
    log("엔진: 격자", {h: len(eng.grid[h]) for h in lib.HS})

    if "repro" not in skip and os.path.exists(S["panel"]):
        import subprocess
        json.dump({"dates": dates, "codes": codes}, open(os.path.join(out, "grid_info.json"), "w"))
        t = time.time()
        rc = subprocess.call([sys.executable, "-m", "research.lens_fr.study", "--src", src, "--out", out, "--phase", "exist"])
        log(f"기존 모형 재현·점수 이식(별도 프로세스) 종료코드 {rc} ({time.time() - t:.0f}초)")
        pk = os.path.join(out, "exist_rows.pkl")
        if os.path.exists(pk):
            D_ = pd.read_pickle(pk)
            res = {}
            for v, df_ in D_.items():
                M = {h: np.full((len(eng.grid[h]), len(codes)), np.nan, dtype="float32") for h in lib.HS}
                M[20] = df_.reindex(columns=codes).to_numpy(dtype="float32")
                res[v] = M
            S["base_rows"] = res
        rp = os.path.join(out, "재현_결과.json")
        if os.path.exists(rp):
            S["repro"] = json.load(open(rp, encoding="utf-8"))
    import gc
    gc.collect()
    reg = []
    section("가격·거래 지표", ind_mod.build_price, W, reg)
    section("수급 지표", ind_mod.build_flow, W, F, reg, IND.reindex(codes), shares)
    fin_aux = section("재무 지표", ind_mod.build_fin, W, P, reg, S["mcap_use"])
    S["reg"] = reg
    log("지표 수", len(reg))
    del_ids = [m["indicator_id"] for m in reg]
    json.dump(meta, open(os.path.join(out, "실행정보.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    section("단일 지표 선별(DEV·VAL)", screen, S, eng, reg, out)
    section("후속 단계(복합·최종 표본외·민감도·가격대·산출물)", finalize, S, eng, reg, out, meta)
    open(os.path.join(out, "run_log.txt"), "w", encoding="utf-8").write("\n".join(LOG))
    return S


if __name__ == "__main__":
    main()
