"""수치 분석(퀀트) — 모은 자료만으로 신호를 과거 검증하고, 검증을 통과한 신호로 오늘 순위를 낸다. AI 의견 없음.

패널  12_퀀트/패널_{KR|US}.parquet  — 종목×일자: 종가(수정)·거래대금·(국내)외국인·기관 순매수 수량
  build   02_일봉 종목 파일에서 처음 한 번 만든다(quant.yml build)
  update  매일 수집 뒤 메리츠 일봉 최근 45일을 받아 붙인다. 수정주가가 바뀐 종목(분할 등)은 옛 값을 비율로 맞춘다.
분석  analyze — 신호마다 20거래일 간격으로 '상위 10% 의 다음 20거래일 수익 − 전체 평균'을 잰다.
  복합 점수: 그 시점까지의 성적만 보고(앞날 안 봄) 평균 초과>0·t>1.5 인 신호만 골라 순위 평균.
  결과: 12_퀀트/{날짜}_{국내|미국}_수치.md · 오늘 순위 · 추천기록(실제 결과 추적)
실행: python3 -m seed.quant build KR --src 일봉폴더 --panel p.parquet
      python3 -m seed.quant update KR --panel p.parquet
      python3 -m seed.quant analyze KR --panel p.parquet --date 2026-12-02 --log 추천기록.csv --out out.md
"""
import argparse
import glob
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

KST = timezone(timedelta(hours=9))
H = 20            # 보유·검증 간격(거래일)
TOP = 0.10        # 상위 비율
COST = 0.3        # 한 번 사고팔기 비용(%) — 복합 점수 성적에서 뺌
MIN_PERIODS = 24  # 복합 점수에 넣기 전 필요한 과거 검증 횟수(약 2년)
START = {"KR": "2010-01-01", "US": "2016-01-01"}
LIQ = {"KR": (1e9, 1000), "US": (1e7, 5)}   # 20일 평균 거래대금 하한, 가격 하한
NAME = {"mom": "12-1개월 모멘텀", "hi52": "52주 고점 근접", "rev5": "5일 반전", "lowvol": "저변동성",
        "frg20": "외국인 20일 순매수", "ins20": "기관 20일 순매수", "trend": "120일선 위"}
EASY = {"mom": "1년 오름세(최근 한 달은 뺌)", "hi52": "1년 최고가에 가까운 정도", "rev5": "최근 5일 많이 내린 정도",
        "lowvol": "가격이 덜 흔들리는 정도", "frg20": "외국인이 20일간 산 정도", "ins20": "기관이 20일간 산 정도",
        "trend": "120일 평균선 위에 있는 정도"}
PICKS = 20


# ───────── 패널 만들기 ─────────
def _num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")


def read_bar_file(path, market):
    """종목 일봉 파일 → [일자, 종가, 거래대금, 외국인, 기관] (수정주가 구간만)"""
    want = "KRX·수정" if market == "KR" else "수정"
    try:
        df = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    except Exception:
        return None
    if "구분" not in df.columns:
        return None
    df = df[df["구분"] == want]
    if df.empty:
        return None
    if market == "KR":
        out = pd.DataFrame({"date": df["일자"], "close": _num(df["주식종가"]), "open": _num(df.get("시가", pd.Series(dtype=str))),
                            "value": _num(df.get("누적거래대금", pd.Series(dtype=str))),
                            "frg": _num(df.get("외국인순매수수량", pd.Series(dtype=str))),
                            "ins": _num(df.get("기관순매수거래량", pd.Series(dtype=str)))})
    else:
        c = _num(df["종가"])
        out = pd.DataFrame({"date": df["일자"], "close": c, "open": _num(df.get("시가", pd.Series(dtype=str))),
                            "value": c * _num(df["누적거래량"])})
    out = out[out["date"] >= START[market]].dropna(subset=["close"])
    out = out[out["close"] > 0]
    return out.drop_duplicates("date")


def code_of(path, market):
    b = os.path.basename(path)[:-4]
    return b.split("_")[0] if market == "KR" else b


def build(market, src, panel, keep=None):
    files = sorted(glob.glob(os.path.join(src, "*.csv")))
    parts = []
    for i, p in enumerate(files):
        c = code_of(p, market)
        if keep is not None and c not in keep:
            continue
        d = read_bar_file(p, market)
        if d is not None and market == "US" and len(d):  # 미국은 최근 60일 평균 거래대금 500만 달러 이상만(1만 종목 중 대부분은 거래가 적음)
            d = d if d.sort_values("date")["value"].tail(60).mean() >= 5e6 else None
        if d is not None and len(d):
            d.insert(0, "code", c)
            parts.append(d)
        if i % 500 == 0:
            print(f"  {i}/{len(files)}", flush=True)
    df = pd.concat(parts, ignore_index=True)
    save_panel(df, panel)
    print(f"패널 {market}: 종목 {df['code'].nunique()} · 행 {len(df):,} · {df['date'].min()}~{df['date'].max()}")
    return df


def save_panel(df, path):
    df = df.copy()
    for k in ("close", "open", "value", "frg", "ins"):
        if k in df:
            df[k] = df[k].astype("float64")
    df.sort_values(["code", "date"]).to_parquet(path, index=False)


def load_panel(path):
    return pd.read_parquet(path)


# ───────── 매일 붙이기 ─────────
def merge_recent(old, new):
    """old·new: 한 종목의 [date, close, ...]. 겹치는 첫날 종가 비율이 다르면(수정주가 변경) old 를 비율로 맞춘다."""
    if old is None or old.empty:
        return new
    if new is None or new.empty:
        return old
    both = old.merge(new[["date", "close"]], on="date", suffixes=("", "_n"))
    if len(both):
        r = both["close_n"].iloc[0] / both["close"].iloc[0]
        if np.isfinite(r) and r > 0 and abs(r - 1) > 0.002:
            old = old.copy()
            old["close"] *= r
            if "open" in old:
                old["open"] *= r      # 시가도 종가와 같은 수정 배수
            for k in ("frg", "ins"):
                if k in old:
                    old[k] /= r
    old = old[~old["date"].isin(new["date"])]
    return pd.concat([old, new], ignore_index=True).sort_values("date")


def fetch_recent(client, market, item, days=45):
    from .history import rows_of
    code, exch = item
    to = datetime.now(KST)
    fr = (to - timedelta(days=days)).strftime("%Y%m%d")
    to = to.strftime("%Y%m%d")
    if market == "KR":
        d = client.request("GET", "/market/v1/candles/days",
                           {"mrkt_div_code": "J", "iscd": code, "mod_stpr_cls_code": "0", "from": fr, "to": to})
        rows = rows_of(d)
        out = pd.DataFrame([{"date": _d(r), "close": _f(r.get("stck_clpr")), "open": _f(r.get("oprc")), "value": _f(r.get("acml_tr_pbmn")),
                             "frg": _f(r.get("frgn_ntby_qty")), "ins": _f(r.get("orgn_ntby_vol"))} for r in rows])
    else:
        d = client.request("GET", "/market/v1/overseas/candles/days",
                           {"mrkt_div_code": "OV", "mrkt_cls_code": exch, "iscd": code, "dely_rltm_cls_code": "0",
                            "mod_stpr_cls_code": "0", "from": fr, "to": to})
        rows = rows_of(d)
        out = pd.DataFrame([{"date": _d(r), "close": _f(r.get("prpr")), "open": _f(r.get("oprc")),
                             "value": (_f(r.get("prpr")) or 0) * (_f(r.get("acml_vol")) or 0)} for r in rows])
    if out.empty:
        return out
    out = out[(out["date"] != "") & (out["close"] > 0)].dropna(subset=["close"])
    return out.drop_duplicates("date")


def _d(r):
    s = str(r.get("date") or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.isdigit() and s != "00000000" else ""


def _f(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return np.nan


def update(market, panel, threads=8, limit=0):
    from .meritz import Meritz, MeritzError, TransportError
    from .snapshot import targets
    df = load_panel(panel)
    items = targets(market)
    if market == "KR":
        items = [(c, "") for c, _, kind, _ in items if kind == "ST"]
    else:  # 미국은 패널에 있는(거래가 되는) 주식만
        have = set(df["code"].unique())
        items = [(s, ex) for s, _, kind, ex in items if kind == "STOCK" and s in have]
        last = df[df["date"] >= (datetime.now(KST) - timedelta(days=60)).strftime("%Y-%m-%d")]
        liq = last.groupby("code")["value"].mean()
        ok = set(liq[liq >= LIQ["US"][0] / 2].index)
        items = [it for it in items if it[0] in ok]
    if limit:
        items = items[:limit]
    key, sec = os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", "")
    c = Meritz(key, sec, os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    t0 = time.time()
    got, err = {}, 0

    def one(it):
        nonlocal err
        try:
            got[it[0]] = fetch_recent(c, market, it)
        except (MeritzError, TransportError):
            err += 1

    with ThreadPoolExecutor(max_workers=threads) as ex:
        list(ex.map(one, items))
    groups = dict(tuple(df.groupby("code")))
    for code, new in got.items():
        if new is None or new.empty:
            continue
        new = new.assign(code=code)
        groups[code] = merge_recent(groups.get(code), new)
    out = pd.concat(groups.values(), ignore_index=True)
    save_panel(out, panel)
    print(f"패널 갱신 {market}: 받은 종목 {len(got)} · 오류 {err} · 마지막 일자 {out['date'].max()} · {time.time() - t0:.0f}초")
    return out


# ───────── 분석 ─────────
def wide(df, col):
    return df.pivot(index="date", columns="code", values=col).sort_index()


def factors(df, market):
    C = wide(df, "close")
    V = wide(df, "value").reindex_like(C)
    R = C.pct_change(fill_method=None)
    f = {
        "mom": C.shift(21) / C.shift(252) - 1,
        "hi52": C / C.rolling(252, min_periods=200).max(),
        "rev5": -(C / C.shift(5) - 1),
        "lowvol": -R.rolling(60, min_periods=50).std(),
        "trend": C / C.rolling(120, min_periods=100).mean() - 1,
    }
    if market == "KR" and "frg" in df:
        Vs = V.rolling(20, min_periods=15).sum()
        for k, col in (("frg20", "frg"), ("ins20", "ins")):
            Q = wide(df, col).reindex_like(C)
            Q = Q.where(~((wide(df, "frg").reindex_like(C) == 0) & (wide(df, "ins").reindex_like(C) == 0)))  # 둘 다 0 = 아직 집계 전
            f[k] = (Q * C).rolling(20, min_periods=15).sum() / Vs
    lo_v, lo_p = LIQ[market]
    U = (V.rolling(20, min_periods=15).mean() >= lo_v) & (C >= lo_p)
    fwd = C.shift(-H) / C - 1
    return C, V, f, U, fwd


# ───────── 신규 후보 검증용 입력(분석·보고서와 따로 — 기존 factors()/analyze() 는 그대로) ─────────
def build_info(market, status_csv, list_csv=None):
    """종목정보 [code, ind, shares] — 업종코드와 현재 상장주식수(시가총액 근사용).
    KR: 종목목록 파일의 업종코드(세분 업종 업종코드2 우선, 없음=999999) + 상태 파일의 상장주수.
    US: 상태 파일의 업종대분류명 + 상장주수. 지금 값 한 장이라 과거 업종·주식수 변화는 반영하지 못한다(근사)."""
    st = pd.read_csv(status_csv, encoding="utf-8-sig", dtype=str)
    out = pd.DataFrame({"code": st["종목코드"].str.strip(), "shares": _num(st["상장주수"])})
    if market == "KR":
        if list_csv:
            ls = pd.read_csv(list_csv, encoding="utf-8-sig", dtype=str)
            b = ls["업종코드2"].where(ls["업종코드2"].fillna("999999") != "999999", ls["업종코드1"])
            ind = pd.Series(b.where(b.fillna("999999") != "999999").to_numpy(), index=ls["종목코드"].str.strip())
            out["ind"] = out["code"].map(ind[~ind.index.duplicated()])
        else:
            out["ind"] = np.nan
    else:
        big = st["업종대분류명"].fillna("").str.strip()
        out["ind"] = big.where(~big.isin(["", "미분류"]))
    return out.drop_duplicates("code")


def load_info(path):
    d = pd.read_csv(path, dtype={"code": str, "ind": str})
    return d.drop_duplicates("code").set_index("code")


def candidate_inputs(df, info=None):
    """신규 후보 계산 입력 — C 종가, V 거래대금, R 수익률, O 시가(수정), IND 업종, IDXR 업종 수익률(종목 동일가중), MCAP 시총 근사.
    시가가 종가와 같은 수정 배수인지 점검: 시가/전일종가가 ±35% 를 벗어난 날의 비율을 diag 로 돌려준다(상하한 30% 라 정상이면 ~0)."""
    from .newfactors import industry_returns
    C = wide(df, "close")
    V = wide(df, "value").reindex_like(C)
    R = C.pct_change(fill_method=None)
    O = wide(df, "open").reindex_like(C) if "open" in df and df["open"].notna().any() else None
    diag = {}
    if O is not None:
        g = (O / C.shift(1)).replace([np.inf, -np.inf], np.nan)
        n = g.notna().to_numpy().sum()
        diag["시가_이상비율"] = float(((g < 0.65) | (g > 1.35)).to_numpy().sum() / n) if n else float("nan")
    IND = SH = None
    if info is not None:
        IND = info["ind"].dropna() if "ind" in info else None
        SH = info["shares"].dropna() if "shares" in info else None
    IDXR = industry_returns(R, IND) if IND is not None and len(IND) else None
    MCAP = C.mul(SH.reindex(C.columns), axis=1) if SH is not None and len(SH) else None
    return C, V, R, O, IND, IDXR, MCAP, diag


def check_inputs(df, info=None):
    """검증 전 입력 점검(가격·종목 코드 없이 비율·개수만): 시가 정합, 종목정보 채워짐 정도."""
    C, V, R, O, IND, IDXR, MCAP, diag = candidate_inputs(df, info)
    L = [f"종목 {C.shape[1]}개 · {C.shape[0]}거래일 ({C.index[0]} ~ {C.index[-1]})"]
    if O is None:
        L.append("시가: 패널에 없음 — 패널을 다시 만들어야 함")
    else:
        cov = float(O.notna().to_numpy().sum() / max(C.notna().to_numpy().sum(), 1))
        L.append(f"시가 채워짐 {cov:.1%} · 시가/전일종가가 ±35% 밖인 날 비율 {diag['시가_이상비율']:.4%}")
        g = (O / C.shift(1)).replace([np.inf, -np.inf], np.nan)
        bad = (g < 0.65) | (g > 1.35)
        per_day = bad.sum(axis=1)
        hot = per_day[per_day >= max(5, int(0.02 * C.shape[1]))]
        L.append(f"한 날 여러 종목이 한꺼번에 어긋난 날(수정 배수 불일치 의심) {len(hot)}일"
                 + (f" — 예: {', '.join(hot.index[:5])}" if len(hot) else ""))
        per_code = bad.sum(axis=0)
        L.append(f"어긋난 날이 있는 종목 {int((per_code > 0).sum())}개 (3일 넘는 종목 {int((per_code > 3).sum())}개)")
    if info is not None:
        L.append(f"종목정보 {len(info)}개 · 업종 있음 {int(info['ind'].notna().sum()) if 'ind' in info else 0}"
                 f" · 상장주식수 있음 {int(info['shares'].notna().sum()) if 'shares' in info else 0}")
        if IND is not None and len(IND):
            L.append(f"패널 종목 중 업종 있음 {int(C.columns.isin(IND.index).sum())}개 · 업종 수 {IND.nunique()}")
        if MCAP is not None:
            L.append(f"시총 근사 채워짐 {float(MCAP.notna().to_numpy().sum() / max(C.notna().to_numpy().sum(), 1)):.1%}")
    return L


def backtest(f, U, fwd):
    """→ (신호별 초과수익 표[기간×신호], 기간별 전체 평균, 리밸런스 일자들)"""
    dates = U.index
    idx = list(range(252, len(dates) - H, H))
    ex = {k: [] for k in f}
    base = []
    for i in idx:
        d = dates[i]
        u = U.loc[d] & fwd.loc[d].notna()
        if u.sum() < 50:
            ex = {k: v + [np.nan] for k, v in ex.items()}
            base.append(np.nan)
            continue
        r = fwd.loc[d][u]
        base.append(r.mean())
        for k, F in f.items():
            s = F.loc[d][u].dropna()
            if len(s) < 50:
                ex[k].append(np.nan)
                continue
            top = s[s >= s.quantile(1 - TOP)].index
            ex[k].append(r[top].mean() - r.mean())
    E = pd.DataFrame(ex, index=[dates[i] for i in idx])
    return E, pd.Series(base, index=E.index), idx


def stats(x):
    x = pd.Series(x).dropna()
    n = len(x)
    if n < 2:
        return {"n": n, "mean": np.nan, "hit": np.nan, "t": np.nan}
    return {"n": n, "mean": x.mean() * 100, "hit": (x > 0).mean() * 100, "t": x.mean() / (x.std() + 1e-12) * np.sqrt(n)}


def chosen(E_past):
    out = []
    for k in E_past:
        s = stats(E_past[k])
        if s["n"] >= MIN_PERIODS and s["mean"] > 0 and s["t"] > 1.5:
            out.append(k)
    return out


def score(f, U, d, keys):
    if not keys:
        return pd.Series(dtype=float)
    u = U.loc[d]
    ranks = [f[k].loc[d][u].rank(pct=True) for k in keys]
    return pd.concat(ranks, axis=1).mean(axis=1, skipna=False).dropna()


def walk_forward(f, U, fwd, E):
    """복합 점수: 그 시점까지 끝난 검증만으로 신호를 고른다(앞날 안 봄)."""
    rows = []
    for j, d in enumerate(E.index):
        keys = chosen(E.iloc[:j])
        sc = score(f, U, d, keys)
        r = fwd.loc[d][U.loc[d]].dropna()
        sc = sc[sc.index.isin(r.index)]
        if len(sc) < 50:
            rows.append((d, np.nan, np.nan, ",".join(keys)))
            continue
        top = sc[sc >= sc.quantile(1 - TOP)].index
        rows.append((d, r[top].mean() * 100 - COST, r.mean() * 100, ",".join(keys)))
    return pd.DataFrame(rows, columns=["date", "top", "all", "keys"]).set_index("date")


# ───────── 국내 점수 새 방식(12-06 사용자 결정, POSTBOX 000004) ─────────
# 복합안2 = (52주 고점+F06) / (F17+F19) 2축 균등 + F18 20%(그날 값 50개 이상일 때만), 그 뒤 야간 수익률(F10) 맨 위 10% 는 고르지 않음.
# 신호 구성은 과거 결과를 보고 정한 고정 방식(앞날 안 보는 자동 선택이 아님). 자료가 없거나 계산이 실패하면 예전 방식으로 돌아간다.
PLAN_AXES = [["hi52", "fip"], ["cfo_ev", "f_score"]]
PLAN_W = 0.2
PLAN_NAME = "국내 복합안2 — 52주 고점+F06 / F17+F19, F18 20% · 야간 수익률 상위 10% 제외"


def kr_plan_inputs(df, C, info_path, fin_dir, idx_path, rel_dir=None):
    """새 방식에 필요한 신호(F06·F10·F17·F18·F19). → (dict, '') 또는 (None, 이유)."""
    if not (info_path and os.path.exists(info_path)):
        return None, "종목정보 없음"
    if not (fin_dir and os.path.isdir(fin_dir)):
        return None, "재무 자료 없음"
    from .finfactors import fin_codes_from_index, fin_factors, load_fin_long, load_release, pit_wide
    from .newfactors import new_factors
    codes = fin_codes_from_index(idx_path)
    if not codes:
        return None, "업종지수 파일 없음(금융업 제외 불가)"
    info = load_info(info_path)
    Cc, V, R, O, IND, IDXR, MCAP, _ = candidate_inputs(df, info)
    if O is None or IND is None:
        return None, "시가·업종 자료 없음"
    nf = new_factors(Cc, V, R, O, IND, IDXR)
    # 12-11 사용자 결정: 재무 공개일은 정기보고서 실제 최초 접수일 우선(없으면 추정일). 접수 자료가 없으면 추정일만(기존 동작).
    rel = load_release(rel_dir) if rel_dir else None
    if rel is not None:
        print(f"재무 공개일: 실제 접수 기록 {len(rel):,}건" if len(rel) else "재무 공개일: 접수 기록 없음 — 추정일 사용")
    P = pit_wide(load_fin_long(fin_dir, Cc.columns), Cc.index, lag_q=45, lag_y=90,
                 release=rel if rel is not None and len(rel) else None, release_mode="act")
    ff = fin_factors(P, Cc, MCAP, IND, codes)
    is_fin = IND.reindex(Cc.columns).isin(codes).to_numpy()
    ff["sue"] = ff["sue"].loc[:, ~is_fin].reindex(columns=Cc.columns)      # 금융업은 F17·F19 처럼 F18 도 없음
    g = {"fip": nf["fip"], "overnight_mom": nf["overnight_mom"],
         "cfo_ev": ff["cfo_ev"], "f_score": ff["f_score"], "sue": ff["sue"]}
    return {k: v.reindex_like(C) for k, v in g.items()}, ""


def plan_score(f, U, d):
    """→ (점수, 뺀 종목 집합). 점수는 0~1(축 순위 평균)."""
    from .recheck import combo
    sc = combo(f, U, d, PLAN_AXES, "sue", PLAN_W)
    o = f["overnight_mom"].loc[d][U.loc[d]].dropna()
    ex = set(o[o >= o.quantile(1 - TOP)].index) if len(o) >= 50 else set()
    return sc.drop(index=[c for c in sc.index if c in ex]), ex


def plan_parts(f, U, d, groups=None, overlay="sue"):
    """새 방식 점수의 구성 요소(보고서 표시용, 점수 계산은 recheck.combo 그대로): 축별 백분위(0~1)와 실적(F18) 백분위.
    축에 쓸 값이 하나도 없으면 NaN. 실적 가산은 값이 50개 이상인 날만."""
    groups = groups or PLAN_AXES
    u = U.loc[d]
    cols = {}
    for i, g in enumerate(groups):
        rk = [f[k].loc[d][u].rank(pct=True) for k in g if k in f]
        cols[f"ax{i + 1}"] = pd.concat(rk, axis=1).mean(axis=1, skipna=True) if rk else pd.Series(dtype=float)
    out = pd.DataFrame(cols)
    o = f[overlay].loc[d][u].dropna() if overlay in f else pd.Series(dtype=float)
    out["bonus"] = o.rank(pct=True).reindex(out.index) if len(o) >= 50 else np.nan
    return out


def plan_history(f, U, fwd, dates):
    """새 방식 과거 성적(walk_forward 와 같은 모양, 비용 COST 매회 차감)."""
    rows = []
    for d in dates:
        sc, _ = plan_score(f, U, d)
        r = fwd.loc[d][U.loc[d]].dropna()
        sc = sc[sc.index.isin(r.index)]
        if len(sc) < 50:
            rows.append((d, np.nan, np.nan, ""))
            continue
        top = sc[sc >= sc.quantile(1 - TOP)].index
        rows.append((d, r[top].mean() * 100 - COST, r.mean() * 100, ""))
    return pd.DataFrame(rows, columns=["date", "top", "all", "keys"]).set_index("date")


def sg(x, nd=1, pct=True):
    if x is None or not np.isfinite(x):
        return "—"
    return f"{'+' if x > 0 else ('−' if x < 0 else '')}{abs(x):,.{nd}f}{'%' if pct else ''}"


def track(log, C, market, today):
    """지난 추천의 실제 결과: 추천일 종가 → 오늘 종가, 같은 기간 전체(유동성 통과) 평균과 비교"""
    if log is None or log.empty:
        return []
    if "kind" in log:
        log = log[log["kind"].fillna("pick") == "pick"]
    last = C.index[-1]
    out = []
    for d, g in log.groupby("date"):
        if d not in C.index or d >= last:
            continue
        p0, p1 = C.loc[d], C.loc[last]
        r = (p1 / p0 - 1).dropna()
        mine = r.reindex(g["code"].astype(str)).dropna()
        if mine.empty:
            continue
        n_days = C.index.get_loc(last) - C.index.get_loc(d)
        out.append((d, n_days, len(mine), mine.mean() * 100, r.mean() * 100, (mine > 0).mean() * 100))
    return sorted(out, reverse=True)


def track_trade(log, C, O, U, cost=COST):
    """보고서 개선(작업 브랜치): 관찰 성과 두 가지를 같은 비교 대상으로.
    관찰 = 선정일 종가 → 최근 종가. 매매 가능 = 선정 다음 거래일 시가 → 최근 종가, 비용 차감(보고서가 다음 날 아침 발송).
    비교 대상 = 선정일 유동성 통과 종목 평균(보고서 주석과 같은 정의). 매매 가능 쪽 비교 대상도 같은 시가 기준, 비용은 선정 종목에만."""
    if log is None or log.empty or O is None:
        return []
    if "kind" in log:
        log = log[log["kind"].fillna("pick") == "pick"]
    last = C.index[-1]
    out = []
    for d, g in log.groupby("date"):
        if d not in C.index or d >= last:
            continue
        i = C.index.get_loc(d)
        u = U.loc[d].fillna(False) if d in U.index else None
        bench = list(u[u].index) if u is not None else []
        codes = list(g["code"].astype(str))
        p1 = C.loc[last]
        r_obs = (p1 / C.loc[d] - 1).replace([np.inf, -np.inf], np.nan)
        mine_o = r_obs.reindex(codes).dropna()
        if mine_o.empty or len(bench) < 50:
            continue
        row = {"date": str(d), "days": int(C.index.get_loc(last) - i), "n": int(len(mine_o)),
               "obs_mine": mine_o.mean() * 100, "obs_all": r_obs.reindex(bench).mean() * 100, "obs_up": (mine_o > 0).mean() * 100,
               "trd_days": None, "trd_n": 0, "trd_mine": None, "trd_all": None, "trd_miss": 0}
        if i + 1 < len(C.index) and C.index[i + 1] <= last:
            o1 = O.iloc[i + 1]
            r_trd = (p1 / o1 - 1).replace([np.inf, -np.inf], np.nan)
            mt = r_trd.reindex(codes)
            row.update({"trd_days": int(C.index.get_loc(last) - i - 1), "trd_n": int(mt.notna().sum()), "trd_miss": int(mt.isna().sum()),
                        "trd_mine": mt.mean() * 100 - cost if mt.notna().any() else None, "trd_all": r_trd.reindex(bench).mean() * 100})
        out.append(row)
    return sorted(out, key=lambda x: x["date"], reverse=True)


def holdings(log, C, sc, d, picks, excluded=()):
    """보유 장부를 기록에서 되살린다. 진입=상위 20 첫 등장, 청산=20거래일 경과 또는 상위 20% 밖."""
    held = {}
    prior = log[log["date"] < d].copy()
    if "kind" not in prior:
        prior["kind"] = "pick"
    prior["kind"] = prior["kind"].fillna("pick")
    for _, r in prior.sort_values("date", kind="stable").iterrows():
        c = str(r["code"])
        if r["kind"] == "exit":
            held.pop(c, None)
        else:
            held.setdefault(c, r["date"])
    cut = sc.quantile(0.8) if len(sc) else np.nan
    pos = {x: i for i, x in enumerate(C.index)}
    last = len(C.index) - 1
    out = []
    for c, ed in held.items():
        n = last - pos[ed] if ed in pos else H
        why = ""
        if c in excluded:
            why = "밤사이 너무 많이 오름"
        elif c not in sc.index:
            why = "거래가 너무 적어짐"
        elif n >= H:
            why = f"{H}거래일 경과"
        elif sc[c] < cut:
            why = "점수가 아래 20% 쪽으로 밀림"
        ret = (C[c].iloc[-1] / C[c].loc[ed] - 1) * 100 if c in C and ed in pos and np.isfinite(C[c].loc[ed]) else np.nan
        out.append((c, ed, n, ret, why))
    exits = [x for x in out if x[4]]
    keep = [x for x in out if not x[4]]
    new = [c for c in picks.index if c not in held]
    return new, exits, keep


def analyze(market, panel, date, log_path, out_md, names=None, info=None, fin=None, idx=None, rel=None):
    df = load_panel(panel)
    df = df[df["date"] >= START[market]]
    n = df.groupby("date")["code"].count().sort_index()
    full = n[n >= 0.8 * n.tail(30).median()]          # 일부 종목만 있는 날(과거분이 늦게 받은 날 등)은 기준일로 안 씀
    df = df[df["date"] <= full.index[-1]]
    C, V, f, U, fwd = factors(df, market)
    E, base, _ = backtest(f, U, fwd)
    wf = walk_forward(f, U, fwd, E)
    keys = chosen(E)
    weak = False
    if not keys:  # 통과한 신호가 없으면 t 가 가장 높은 신호 하나(양수일 때만)로 — 약한 신호라고 표시
        ts = {k: stats(E[k])["t"] for k in E}
        best = max(ts, key=lambda k: ts[k] if np.isfinite(ts[k]) else -9)
        if np.isfinite(ts[best]) and ts[best] > 0:
            keys, weak = [best], True
    d = C.index[-1]
    plan, why_not, excl = None, "", set()
    if market == "KR":
        try:
            pf, why_not = kr_plan_inputs(df, C, info, fin, idx, rel)
            if pf is not None:
                plan = {**f, **pf}
        except Exception as e:  # 새 방식이 깨져도 보고서는 나가야 함
            why_not = f"계산 실패({type(e).__name__})"
    if plan is not None:
        sc, excl = plan_score(plan, U, d)
        sc = sc.sort_values(ascending=False)
        wf = plan_history(plan, U, fwd, list(E.index))
        keys, weak = ["hi52"], False
    else:
        sc = score(f, U, d, keys).sort_values(ascending=False)
    names = names or {}
    kn = "국내" if market == "KR" else "미국"
    L = [f"# {kn} 수치 보고 — 자료 {d}", ""]
    L += [f"> **오늘 한 줄:** {kn} 점수 상위 20개를 뽑았습니다. 이 보고서는 보기용 기록이며 주문은 내지 않습니다. "
          "점수가 높을수록 위쪽에 있습니다.", ""]
    log = pd.read_csv(log_path, dtype={"code": str}) if log_path and os.path.exists(log_path) else pd.DataFrame(columns=["date", "code"])

    # 1. 오늘 순위
    L += [f"## 1. 오늘 살펴볼 종목 {PICKS}개 (점수 높은 순)", ""]
    if plan is not None:
        L += ["**점수는 이렇게 매깁니다** (종목마다 0~100점, 높을수록 위)", "",
              "- **가격 힘 (절반):** 1년 최고가에 가까운가 + 지난 1년 동안 오른 날이 내린 날보다 꾸준히 많았나 (F06)",
              "- **회사 체력 (절반):** 번 현금이 회사 값어치에 비해 큰가 (F17) + 재무 상태 8가지 점검 (F19)",
              "- **실적 보너스 (20%):** 최근 실적이 좋아졌으면 점수를 더함 (F18). 실적을 발표한 뒤 20거래일 동안만",
              f"- **뺀 종목:** 최근 20일간 밤사이(전날 종가→다음날 시가) 가격이 너무 많이 오른 위쪽 10%({len(excl)}종목)는 이미 늦었다고 보고 뺌", "",
              f"점수 이름: {PLAN_NAME}", ""]
    else:
        easy = ", ".join(EASY[k] for k in keys) or "쓸 기준 없음"
        L += [f"**점수는 이렇게 매깁니다:** {easy}. 아래 3절에서 과거에 잘 맞은 기준만 골라 썼고, 종목 순위를 평균 내어 0~100점으로 만듭니다."
              + (" 이번에는 기준을 통과한 것이 없어 가장 나았던 하나만 썼습니다(약한 기준)." if weak else ""), ""]
        if market == "KR" and why_not:
            L += [f"> 국내 새 방식을 못 써서 예전 방식으로 냄: {why_not}", ""]
    picks = sc.head(PICKS)
    # 보고서 v2 용 구조화 값(마크다운과 같은 문자열을 그대로 담는다 — 숫자는 한 곳에서만 계산)
    prev_pick, prev_date = {}, ""
    if len(log) and "date" in log:
        lp = log[log["date"] < d]
        if "kind" in lp:
            lp = lp[lp["kind"].fillna("pick") == "pick"]
        if len(lp) and "rank" in lp and "score" in lp:
            prev_date = str(lp["date"].max())
            prev_pick = {str(r.code): (r.rank, r.score) for r in lp[lp["date"] == lp["date"].max()].itertuples() if pd.notna(r.rank)}
    parts = plan_parts(plan, U, d) if plan is not None else None
    D = {"asof": str(d), "market": market, "plan": plan is not None, "plan_name": PLAN_NAME if plan is not None else "",
         "keys": list(keys), "weak": bool(weak), "cost": COST, "H": H, "top_pct": int(TOP * 100), "n_universe": int(U.loc[d].sum()),
         "n_scored": int(len(sc)), "n_excluded": int(len(excl)), "picks": [], "prev_date": prev_date}
    if len(picks):
        cols = ["순위", "종목", "코드", "종가", "5일 등락", "20일 등락", "1년 등락", "1년 최고가 대비"] + (["외국인 순매수", "기관 순매수"] if market == "KR" else []) + ["점수"]
        L += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        for i, (code, s) in enumerate(picks.items(), 1):
            c = C[code]
            row = [str(i), names.get(code, code), code, f"{c.iloc[-1]:,.{0 if market == 'KR' else 2}f}",
                   sg((c.iloc[-1] / c.iloc[-6] - 1) * 100), sg((c.iloc[-1] / c.iloc[-21] - 1) * 100),
                   sg(f["mom"][code].iloc[-1] * 100), sg((f["hi52"][code].iloc[-1] - 1) * 100)]
            if market == "KR":
                row += [sg(f["frg20"][code].iloc[-1] * 100), sg(f["ins20"][code].iloc[-1] * 100)]
            row.append(f"{s * 100:.0f}")
            L.append("| " + " | ".join(row) + " |")
            pk = {"rank": i, "name": names.get(code, code), "code": code, "cells": row[3:], "score": f"{s * 100:.0f}",
                  "days": int(C[code].notna().sum())}
            # 보고서 v3 용: 종가 숫자·52주 고점·최근 20일 일간 변동성(%) — 기존 칸·계산은 그대로, 키만 추가
            try:
                px, hr = float(c.iloc[-1]), float(f["hi52"][code].iloc[-1])
                vol = float(c.pct_change().iloc[-20:].std() * 100)
                if np.isfinite(px) and np.isfinite(hr) and hr > 0 and np.isfinite(vol):
                    pk.update(px=px, hi52_px=px / hr, vol20=round(vol, 3))
            except (KeyError, ValueError, IndexError):
                pass
            if parts is not None and code in parts.index:
                a1, a2, bn = parts.loc[code, "ax1"], parts.loc[code, "ax2"], parts.loc[code, "bonus"]
                pk.update(ax1=None if not np.isfinite(a1) else round(float(a1) * 100), ax2=None if not np.isfinite(a2) else round(float(a2) * 100),
                          bonus=None if not np.isfinite(bn) else round(float(bn) * 100))
            if code in prev_pick:
                pk["prev"] = {"rank": int(prev_pick[code][0]), "score": float(prev_pick[code][1])}
            D["picks"].append(pk)
    else:
        L.append("통과한 신호가 없어 순위 없음.")
    L += ["", "**표 읽는 법:** +는 올랐다, −는 내렸다는 뜻입니다. 5일 등락은 5거래일 전보다, 20일 등락은 20거래일 전보다 얼마나 올랐나입니다. "
          "1년 등락은 1년 전부터 한 달 전까지 얼마나 올랐나, 1년 최고가 대비는 지난 1년 최고가보다 지금 몇 % 낮은가입니다.",
          ("외국인·기관 순매수 = 20일 동안 산 금액에서 판 금액을 뺀 값을 20일 거래대금으로 나눈 비율(+는 샀다, −는 팔았다)." if market == "KR" else ""),
          f"거래가 너무 적은 종목은 처음부터 뺐습니다: 20일 평균 거래대금 {'10억원' if market == 'KR' else '1,000만 달러'} 이상, 가격 {'1,000원' if market == 'KR' else '5달러'} 이상만 봅니다.", ""]
    if plan is not None:
        L += ["이 점수 구성은 12-06에 과거 성적을 보고 고른 것이라, 실제로는 과거 성적보다 낮을 수 있습니다.", ""]


    # 2. 진입 / 청산
    new, exits, keep = holdings(log, C, sc, d, sc.head(PICKS), excl)
    dec = 0 if market == "KR" else 2
    L += [f"## 2. 새로 들어온 종목 / 빠진 종목", "",
          f"기록용 약속입니다(주문은 내지 않음). 상위 {PICKS}에 **처음 들어오면 '들어옴'**, {H}거래일이 지났거나 순위가 아래 20% 밖으로 밀리면 **'빠짐'**으로 적습니다.", "",
          f"오늘 결과: **그대로 있는 종목 {len(keep)}개 · 새로 들어옴 {len(new)}개 · 빠짐 {len(exits)}개**", ""]
    D["keep_n"], D["new"], D["exits"] = len(keep), [], []
    if new:
        L += ["| 들어옴 | 종목 | 코드 | 종가 | 오늘 순위 |", "|---|---|---|---|---|"]
        rk = {c: i for i, c in enumerate(sc.head(PICKS).index, 1)}
        for c in new:
            L.append(f"| ▲ | {names.get(c, c)} | {c} | {C[c].iloc[-1]:,.{dec}f} | {rk[c]} |")
            D["new"].append({"name": names.get(c, c), "code": c, "close": f"{C[c].iloc[-1]:,.{dec}f}", "rank": rk[c]})
        L.append("")
    if exits:
        L += ["| 빠짐 | 종목 | 코드 | 들어온 날 | 지난 기간 | 그동안 등락 | 이유 |", "|---|---|---|---|---|---|---|"]
        for c, ed, n, ret, why in sorted(exits, key=lambda x: -x[2]):
            L.append(f"| ▼ | {names.get(c, c)} | {c} | {ed} | {n}일 | {sg(ret)} | {why} |")
            D["exits"].append({"name": names.get(c, c), "code": c, "since": str(ed), "days": int(n), "ret": sg(ret), "why": why})
        L.append("")

    # 3. 신호 성적
    L += [f"## 3. 기준 하나씩 따로 본 과거 성적 (참고표)", "",
          f"{E.index[0]}부터 {E.index[-1]}까지 {H}거래일마다 한 번씩, 그 기준으로 점수 상위 {int(TOP * 100)}% 종목을 골랐다면 전체 종목 평균보다 얼마나 더 올랐는지 쟀습니다.", ""]
    if plan is not None:
        L += ["> **주의:** 이 표는 옛 기준 7개만 따로 잰 참고표입니다. 오늘 순위는 1절의 새 점수로 매겼고, 새 점수에 쓰인 F06·F17·F18·F19는 이 표에 없습니다. "
              "새 점수의 성적은 바로 아래 4절에 있습니다.", ""]
    L += ["| 기준 | 쓰임 | 횟수 | 평균 더 번 정도 | 이긴 비율 | 우연이 아닐 정도(t) | 최근 1년 | 최근 3년 |", "|---|---|---|---|---|---|---|---|"]
    D["signals"], D["sig_period"] = [], f"{E.index[0]} ~ {E.index[-1]}"
    for k in E:
        s, s1, s3 = stats(E[k]), stats(E[k].iloc[-13:]), stats(E[k].iloc[-38:])
        L.append(f"| {NAME[k]} | {('● 새 점수의 일부' if plan is not None else ('△ 씀(약함)' if weak else '● 씀')) if k in keys else ''} | {s['n']} | {sg(s['mean'], 2)} | "
                 f"{(str(round(s['hit'])) + '%') if np.isfinite(s['hit']) else '—'} | {sg(s['t'], 1, pct=False)} | "
                 f"{sg(s1['mean'], 2)} | {sg(s3['mean'], 2)} |")
        D["signals"].append({"name": NAME[k], "used": k in keys, "n": int(s["n"]), "mean": sg(s["mean"], 2),
                             "hit": (str(round(s["hit"])) + "%") if np.isfinite(s["hit"]) else "—", "t": sg(s["t"], 1, pct=False),
                             "r1": sg(s1["mean"], 2), "r3": sg(s3["mean"], 2)})
    L += ["", "**읽는 법:** '평균 더 번 정도'는 한 번(20거래일)당 전체 평균보다 몇 %p 더 올랐나(+면 더 올랐다), '이긴 비율'은 전체 평균을 이긴 횟수의 비율(50%면 동전 던지기 수준), "
          "'우연이 아닐 정도(t)'는 클수록 우연이 아닐 가능성이 큽니다(2 이상이면 우연일 가능성이 낮음). "
          + ("● 표시는 새 점수 안에 이 기준이 들어 있다는 뜻입니다." if plan is not None
             else f"'씀' 표시는 평균이 +이고 t가 1.5보다 크며 과거 {MIN_PERIODS}회 이상 쟀을 때 붙습니다."), ""]

    # 4. 복합 점수 성적
    w = wf.dropna(subset=["top"])
    if len(w):
        exc = w["top"] - w["all"]
        cum_t, cum_a = (1 + w["top"] / 100).prod(), (1 + w["all"] / 100).prod()
        yrs = len(w) * H / 250
        s = stats(exc / 100)
        title = ("## 4. 오늘의 점수로 과거에 골랐다면 (새 점수 성적)" if plan is not None else "## 4. 오늘의 점수로 과거에 골랐다면 (점수 성적)")
        how = ("이 점수 구성은 과거 성적을 보고 정한 것이라 실제는 이보다 낮을 수 있습니다." if plan is not None
               else "과거 시점마다 그때까지의 성적만 보고 기준을 골랐습니다(앞날은 안 봄).")
        L += [title, "",
              f"{H}거래일마다 점수 상위 10% 종목을 샀다 판다고 가정하고, 사고팔 때 드는 비용 {COST}%를 뺀 성적입니다. {how}", "",
              "| 항목 | 점수 상위 10% 종목 | 전체 종목 평균 |", "|---|---|---|",
              f"| 쟀던 기간 | {w.index[0]} ~ {w.index[-1]} ({len(w)}번) | |",
              f"| 1년으로 바꾸면 | {sg((cum_t ** (1 / yrs) - 1) * 100)} | {sg((cum_a ** (1 / yrs) - 1) * 100)} |",
              f"| 한 번(20거래일)당 평균 | {sg(w['top'].mean(), 2)} | {sg(w['all'].mean(), 2)} |",
              f"| 전체 평균을 이긴 횟수 비율 | {s['hit']:.0f}% | |",
              f"| 가장 나빴던 한 번 | {sg(w['top'].min())} | {sg(w['all'].min())} |",
              f"| 최근 1년, 한 번당 전체 평균보다 더 번 정도 | {sg(exc.iloc[-13:].mean(), 2)} | |", ""]
        D["perf"] = {"first": str(w.index[0]), "last": str(w.index[-1]), "n": int(len(w)),
                     "annual_top": sg((cum_t ** (1 / yrs) - 1) * 100), "annual_all": sg((cum_a ** (1 / yrs) - 1) * 100),
                     "per_top": sg(w["top"].mean(), 2), "per_all": sg(w["all"].mean(), 2), "per_exc": sg(exc.mean(), 2),
                     "hit": f"{s['hit']:.0f}%", "worst_top": sg(w["top"].min()), "worst_all": sg(w["all"].min()),
                     "recent_exc": sg(exc.iloc[-13:].mean(), 2), "recent_n": int(min(13, len(exc)))}

    # 5. 실전 기록
    tr = track(log, C, market, d)
    L += ["## 5. 지난번에 뽑은 종목은 그 뒤 어떻게 됐나 (실제 기록)", "",
          f"예전에 보고서에서 뽑은 상위 {PICKS}개가 오늘 종가까지 얼마나 올랐는지를 전체 종목 평균과 견준 표입니다.", ""]
    if tr:
        L += ["| 뽑은 날 | 그 뒤 지난 거래일 | 종목 수 | 뽑은 종목 평균 | 전체 종목 평균 | 차이 | 오른 종목 비율 |", "|---|---|---|---|---|---|---|"]
        D["track"] = []
        for dd, n, m, a, b, h in tr[:15]:
            L.append(f"| {dd} | {n} | {m} | {sg(a)} | {sg(b)} | {sg(a - b)} | {h:.0f}% |")
            D["track"].append({"date": str(dd), "days": int(n), "n": int(m), "mine": sg(a), "all": sg(b), "diff": sg(a - b), "up": f"{h:.0f}%"})
        most = max(x[1] for x in tr)
        D["track_most"] = int(most)
        if most < H:
            L += ["", f"> **아직 판단하기 이릅니다.** 가장 오래된 기록도 {most}거래일뿐이고, 점수는 {H}거래일 단위로 쟀습니다. {H}거래일 넘게 쌓일 때까지 이 표로 점수가 맞다 틀리다를 말할 수 없습니다."]
    else:
        L.append("아직 없음(오늘부터 쌓임).")
    L.append("")
    try:  # 보고서 개선(작업 브랜치): 같은 비교 대상(유동성 통과)·매매 가능 성과. JSON 에만 더하고 기존 값은 그대로.
        O_ = wide(df, "open").reindex_like(C) if "open" in df and df["open"].notna().any() else None
        D["track2"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in x.items()} for x in track_trade(log, C, O_, U)[:15]]
        D["track2_cost"] = COST
    except Exception as e:  # noqa: BLE001
        print("매매 가능 성과 계산 실패(무시):", repr(e))

    log = log[log["date"] != d]   # 같은 날 다시 돌리면 그날 추천은 새것으로
    parts = [log]
    if len(picks):
        parts.append(pd.DataFrame({"date": d, "code": picks.index, "rank": range(1, len(picks) + 1),
                                   "close": [C[c].iloc[-1] for c in picks.index], "score": (picks.values * 100).round(1), "kind": "pick"}))
    if exits:
        parts.append(pd.DataFrame({"date": d, "code": [x[0] for x in exits], "close": [C[x[0]].iloc[-1] for x in exits], "kind": "exit"}))
    if len(parts) > 1 or d in set(log["date"]):
        log = pd.concat(parts, ignore_index=True)
    if log_path and len(parts) > 1:
        log.to_csv(log_path, index=False)
    with open(out_md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    try:  # 보고서 v2 용 구조화 값(마크다운 옆에 .json). 실패해도 기존 흐름은 그대로.
        import json as _json
        D.setdefault("track", [])
        with open(os.path.splitext(out_md)[0] + ".json", "w", encoding="utf-8") as fh:
            _json.dump(D, fh, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        print("구조화 값 저장 실패(무시):", repr(e))
    print(f"분석 {market}: 자료 {d} · {'새 방식' if plan is not None else '신호 ' + str(keys)} · 상위 {len(picks)}"
          + (f" · 새 방식 못 씀: {why_not}" if market == "KR" and plan is None and why_not else ""))
    return "\n".join(L)


def names_of(market):
    try:
        from .snapshot import targets
        return {c: n for c, n, _, _ in targets(market)}
    except Exception:
        return {}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "update", "analyze", "info", "check"])
    ap.add_argument("market", choices=["KR", "US"])
    ap.add_argument("--src", default="")
    ap.add_argument("--panel", required=True)
    ap.add_argument("--date", default=datetime.now(KST).strftime("%Y-%m-%d"))
    ap.add_argument("--log", default="")
    ap.add_argument("--out", default="수치.md")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--status", default="")
    ap.add_argument("--list", default="")
    ap.add_argument("--info", default="")
    ap.add_argument("--fin", default="")
    ap.add_argument("--idx", default="")
    ap.add_argument("--rel", default="", help="07_공시/KR 사본(있으면 재무 공개일을 실제 접수일로)")
    a = ap.parse_args(argv)
    if a.mode == "build":
        keep = None
        from .snapshot import targets
        want = "ST" if a.market == "KR" else "STOCK"
        keep = {c for c, _, kind, _ in targets(a.market) if kind == want}
        build(a.market, a.src, a.panel, keep)
    elif a.mode == "update":
        update(a.market, a.panel, limit=a.limit)
    elif a.mode == "info":
        build_info(a.market, a.status, a.list or None).to_csv(a.out, index=False, encoding="utf-8")
    elif a.mode == "check":
        info = load_info(a.info) if a.info and os.path.exists(a.info) else None
        text = "\n".join(check_inputs(load_panel(a.panel), info))
        print(text)
        open(a.out, "w", encoding="utf-8").write(text + "\n")
    else:
        analyze(a.market, a.panel, a.date, a.log, a.out, names_of(a.market), a.info or None, a.fin or None, a.idx or None, a.rel or None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
