"""LENS-20261210-FR 실증연구 — 공용 함수(자료 읽기·시점자료·평가 엔진).

기존 운영 코드(seed/*)는 읽기·호출만 하고 고치지 않는다. 이 폴더는 별도 연구 경로다.
날짜는 'YYYY-MM-DD' 문자열(기존 패널과 같음). 종목코드는 6자리 문자열.
"""
import glob
import math
import os
import re
import time
from datetime import datetime

import numpy as np
import pandas as pd

GRID0 = 252            # 첫 신호일 위치(기존 검증과 같음)
HS = (5, 20, 60)       # 보유 거래일
LIQ_VALUE, LIQ_PRICE = 1e9, 1000.0   # 20일 평균 거래대금 10억원 이상, 가격 1,000원 이상(기존 기준)
PHASES = {             # 신호일 구간 / 청산 상한. 최종 표본외는 선택이 끝난 뒤 한 번만 쓴다.
    "DEV": ("2011-01-01", "2018-12-31"),
    "VAL": ("2019-01-01", "2022-12-31"),
    "FINAL": ("2023-01-01", "2099-12-31"),
    "RECENT": ("2023-12-01", "2099-12-31"),   # 실제 공시일·실제 상장주식수가 있는 기간(보조)
    "ALL": ("2011-01-01", "2099-12-31"),
}


def num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")


def nd(d):
    """날짜 문자열 정규화 → YYYY-MM-DD."""
    return pd.to_datetime(d, errors="coerce").dt.strftime("%Y-%m-%d")


# ───────────────────────── 일봉·수급 ─────────────────────────
def read_bars(path):
    try:
        d = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    except Exception:
        return None
    if "구분" not in d.columns:
        return None
    d = d[d["구분"] == "KRX·수정"]
    if d.empty:
        return None
    out = pd.DataFrame({"date": nd(d["일자"]), "O": num(d["시가"]), "H": num(d["고가"]), "L": num(d["저가"]),
                        "C": num(d["주식종가"]), "VOL": num(d["누적거래량"]), "VAL": num(d["누적거래대금"])})
    out = out[(out["date"] >= "2010-01-01") & (out["C"] > 0)].dropna(subset=["date"])
    return out.drop_duplicates("date")


FLOW_GROUPS = {"ind": "개인", "frg": "외국인", "ins": "기관", "pens": "기금", "insur": "보험", "bank": "은행",
               "trust": "투자신탁", "fin": "증권", "pef": "사모펀드", "corp": "기타법인"}


def read_flow(path):
    """수급. 개인·외국인·기관은 '투자자' 표(2005~, 실측)에서, 나머지 세부 주체는 '투자자상세' 표에서 읽는다.
    '투자자상세'는 2023-12 전까지 모든 주체가 0으로 채워진 빈 행이라, 전 주체가 0인 상세 행은 결측으로 본다(0과 결측 구분)."""
    try:
        d = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    except Exception:
        return None
    if "구분" not in d.columns:
        return None
    t = d[d["구분"] == "투자자"]
    x = d[d["구분"] == "투자자상세"]
    parts = []
    if not t.empty:
        o = {"date": nd(t["일자"])}
        for k, col in (("ind", "개인순매수거래량"), ("frg", "외국인순매수거래량"), ("ins", "기관순매수거래량")):
            o[k] = num(t[col]) if col in t.columns else np.nan
        o = pd.DataFrame(o)
        # 세 주체가 모두 0 또는 결측인 행은 빈 행
        v = o[["ind", "frg", "ins"]]
        o.loc[(v.fillna(0) == 0).all(axis=1), ["ind", "frg", "ins"]] = np.nan
        parts.append(o.drop_duplicates("date").set_index("date"))
    if not x.empty:
        o = {"date": nd(x["일자"])}
        for k, nm in FLOW_GROUPS.items():
            col = f"{nm}순매수거래량"
            o[k] = num(x[col]) if col in x.columns else np.nan
        o = pd.DataFrame(o)
        cols = list(FLOW_GROUPS)
        blank = (o[cols].fillna(0) == 0).all(axis=1)
        o.loc[blank, cols] = np.nan
        parts.append(o.drop_duplicates("date").set_index("date"))
    if not parts:
        return None
    out = parts[0]
    for p in parts[1:]:
        out = out.combine_first(p) if len(out) else p   # 같은 날 값이 있으면 '투자자' 표를 우선
    out = out.reindex(columns=list(FLOW_GROUPS)).reset_index()
    out = out[out["date"] >= "2010-01-01"].dropna(subset=["date"])
    return out if len(out) else None


def code_of(path):
    return os.path.basename(path)[:-4].split("_")[0]


def wide_from_parts(parts, cols, dtype="float32"):
    """parts: {code: DataFrame(date, cols...)} → {col: 날짜×종목 표}. 메모리 절약: 미리 잡은 float32 배열에 채운다."""
    dates = sorted(set().union(*[set(d["date"].tolist()) for d in parts.values()]))
    di = {d: i for i, d in enumerate(dates)}
    codes = sorted(parts)
    arr = {k: np.full((len(dates), len(codes)), np.nan, dtype=dtype) for k in cols}
    for j, c in enumerate(codes):
        d = parts[c]
        ix = np.fromiter((di[x] for x in d["date"]), dtype=np.int64, count=len(d))
        for k in cols:
            arr[k][ix, j] = np.asarray(d[k], dtype=dtype)
        parts[c] = None
    return {k: pd.DataFrame(v, index=dates, columns=codes) for k, v in arr.items()}


def load_bars(src, limit=0, only=None):
    files = sorted(glob.glob(os.path.join(src, "*.csv")))
    pick = {}
    for p in files:                       # 같은 코드 파일이 둘이면 가장 새 것
        c = code_of(p)
        if only is not None and c not in only:
            continue
        if c not in pick or os.path.getmtime(p) > os.path.getmtime(pick[c]):
            pick[c] = p
    parts = {}
    for i, (c, p) in enumerate(sorted(pick.items())):
        if limit and i >= limit:
            break
        d = read_bars(p)
        if d is not None and len(d):
            for k in d.columns:
                if k != "date":
                    d[k] = d[k].astype("float32")
            parts[c] = d
        if i % 500 == 0:
            print(f"  일봉 {i}/{len(pick)}", flush=True)
    return wide_from_parts(parts, ["O", "H", "L", "C", "VOL", "VAL"])


def load_flow(src, codes):
    parts = {}
    ks = set(codes)
    files = sorted(glob.glob(os.path.join(src, "*.csv")))
    pick = {}
    for p in files:
        c = code_of(p)
        if c in ks and (c not in pick or os.path.getmtime(p) > os.path.getmtime(pick[c])):
            pick[c] = p
    for i, (c, p) in enumerate(sorted(pick.items())):
        d = read_flow(p)
        if d is not None and len(d):
            for k in d.columns:
                if k != "date":
                    d[k] = d[k].astype("float32")
            parts[c] = d
        if i % 500 == 0:
            print(f"  수급 {i}/{len(pick)}", flush=True)
    return wide_from_parts(parts, list(FLOW_GROUPS))


# ───────────────────────── 재무(시점자료) ─────────────────────────
FIN_ITEMS = [("손익계산서", "매출액"), ("손익계산서", "영업이익"), ("손익계산서", "당기순이익"), ("손익계산서", "EPS"),
             ("손익계산서", "금융비용"), ("손익계산서", "매출총이익"),
             ("현금흐름", "영업활동현금흐름"), ("현금흐름", "유형자산감가상각비"), ("현금흐름", "무형자산감가상각비"),
             ("현금흐름", "CAPEX"),
             ("재무상태표", "자산총계"), ("재무상태표", "자본총계"), ("재무상태표", "부채총계"),
             ("재무상태표", "유동자산"), ("재무상태표", "유동부채"), ("현금흐름", "기말현금")]


def load_fin_long(src, codes=None):
    """04_재무/KR/*.csv → 긴 표(code, 표, 주기, ym, 예상치, 항목, 값). 실적(B) 행만 쓴다."""
    parts, pick = [], {}
    for p in sorted(glob.glob(os.path.join(src, "*.csv"))):
        c = code_of(p)
        if c not in pick or os.path.getmtime(p) > os.path.getmtime(pick[c]):
            pick[c] = p
    for code, p in sorted(pick.items()):
        if codes is not None and code not in codes:
            continue
        try:
            d = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
        except Exception:
            continue
        ymc = "재무 연월" if "재무 연월" in d.columns else ("재무연월" if "재무연월" in d.columns else None)
        if ymc is None or "구분" not in d.columns or "예상치 구분" not in d.columns:
            continue
        d = d[d["예상치 구분"].astype(str).str.strip() == "B"]
        g = d["구분"].str.split("·", n=1, expand=True)
        if g.shape[1] < 2:
            continue
        d = d.assign(표=g[0].str.strip(), 주기=g[1].str.strip())
        for tbl, item in FIN_ITEMS:
            if item not in d.columns:
                continue
            s = d.loc[d["표"] == tbl, [ymc, "주기", item]]
            if s.empty:
                continue
            parts.append(pd.DataFrame({"code": code, "표": tbl, "주기": s["주기"].to_numpy(), "ym": s[ymc].to_numpy(),
                                       "항목": item, "값": num(s[item]).to_numpy()}))
    if not parts:
        return pd.DataFrame(columns=["code", "표", "주기", "ym", "항목", "값"])
    df = pd.concat(parts, ignore_index=True)
    df = df[df["ym"].astype(str).str.match(r"^\d{6}$", na=False)].copy()
    df["ym"] = df["ym"].astype(int)
    return df


def load_actual_release(src, y0=2009):
    """07_공시/KR/연/날짜_공시.csv 에서 정기보고서(사업·반기·분기) 최초 접수일·정정 접수일.
    → DataFrame[code, ym, first, corr_first, n_corr]. 접수일은 YYYY-MM-DD."""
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
            d = d[d["ym"].notna() & ~d["보고서명"].str.contains("연결|감사보고서|첨부추가|\\[발행조건확정\\]", na=False)]
            rows.append(pd.DataFrame({"code": d["종목코드"].str.strip().str.zfill(6), "ym": d["ym"].astype(int),
                                      "rdate": nd(d["접수일자"]), "corr": d["corr"].to_numpy()}))
    if not rows:
        return pd.DataFrame(columns=["code", "ym", "first", "corr_first", "n_corr"])
    a = pd.concat(rows, ignore_index=True)
    o = a[~a["corr"]].groupby(["code", "ym"])["rdate"].min().rename("first")
    c = a[a["corr"]].groupby(["code", "ym"])["rdate"].agg(["min", "count"]).rename(columns={"min": "corr_first", "count": "n_corr"})
    return pd.concat([o, c], axis=1).reset_index()


class FinPIT:
    """분기 재무 → 월 격자(분기말 월 위치에만 값) → 날짜 격자(공개 가능일 이후 앞으로 채움).

    공개 가능일: 실제 정기보고서 접수일 다음 거래일(있으면), 없으면 추정(분기말 월말+45일, 결산월 +90일).
    예상치(A) 행은 쓰지 않는다. 최신 재무값만 있으므로 정정 반영분이 과거에 섞였을 수 있다(정정 이력 없음).
    """

    def __init__(self, fl, release=None):
        fq = fl[(fl["주기"] == "분기")]
        fy = fl[(fl["주기"] == "연간")]
        ym = fq["ym"]
        self.m0 = int((ym // 100).min() * 12 + (ym % 100).min() - 1)
        m = (fq["ym"] // 100) * 12 + (fq["ym"] % 100) - 1
        self.m1 = int(m.max())
        self.months = np.arange(int(m.min()), self.m1 + 1)
        self.codes = pd.Index(sorted(fq["code"].unique()))
        self.fq = fq.assign(m=m.to_numpy())
        ymy = fy["ym"]
        self.fy_pairs = set(zip(fy["code"], ((ymy // 100) * 12 + (ymy % 100) - 1).astype(int)))
        self.frames = {}
        for (tbl, item), g in self.fq.groupby(["표", "항목"]):
            g = g.drop_duplicates(["m", "code"], keep="last")
            self.frames[f"{tbl}.{item}"] = g.pivot(index="m", columns="code", values="값").reindex(
                index=self.months, columns=self.codes).astype(float)
        self._filler_mask()
        self._avail(release)

    def _filler_mask(self):
        """0으로 채워진 빈 행을 결측으로(자산총계 0 이하 → 재무상태표 항목, 손익 4개 항목이 전부 0 → 손익·현금흐름 항목)."""
        F = self.frames
        a = F.get("재무상태표.자산총계")
        self.stat = {}
        if a is not None:
            bad = (a <= 0)
            self.stat["bs_filler"] = int(bad.to_numpy().sum())
            for k in [k for k in F if k.startswith("재무상태표.")]:
                F[k] = F[k].mask(bad)
        keys = [f"손익계산서.{x}" for x in ("매출액", "영업이익", "당기순이익", "EPS") if f"손익계산서.{x}" in F]
        if keys:
            allzero = np.ones(F[keys[0]].shape, dtype=bool)
            anyval = np.zeros(F[keys[0]].shape, dtype=bool)
            for k in keys:
                allzero &= (F[k].fillna(0).to_numpy() == 0)
                anyval |= F[k].notna().to_numpy()
            bad = pd.DataFrame(allzero & anyval, index=self.months, columns=self.codes)
            self.stat["is_filler"] = int(bad.to_numpy().sum())
            for k in [k for k in F if k.startswith("손익계산서.") or k.startswith("현금흐름.")]:
                F[k] = F[k].mask(bad)

    def _avail(self, release):
        me = pd.to_datetime(pd.DataFrame({"year": self.months // 12, "month": (self.months % 12) + 1, "day": 1})) + pd.offsets.MonthEnd(0)
        me = me.to_numpy(dtype="datetime64[ns]")
        n_m, n_c = len(self.months), len(self.codes)
        is_q4 = np.zeros((n_m, n_c), dtype=bool)
        cpos = {c: j for j, c in enumerate(self.codes)}
        for c, mm in self.fy_pairs:
            j, i = cpos.get(c), mm - self.months[0]
            if j is not None and 0 <= i < n_m:
                is_q4[i, j] = True
        dec = ((self.months % 12) + 1 == 12)[:, None]
        is_q4 |= dec
        est = np.where(is_q4, me[:, None] + np.timedelta64(90, "D"), me[:, None] + np.timedelta64(45, "D"))
        self.est = est
        act = np.full((n_m, n_c), np.datetime64("NaT"), dtype="datetime64[ns]")
        self.corr = np.full((n_m, n_c), np.datetime64("NaT"), dtype="datetime64[ns]")
        self.stat["actual_found"] = 0
        if release is not None and len(release):
            r = release.copy()
            r["m"] = (r["ym"] // 100) * 12 + (r["ym"] % 100) - 1
            r = r[(r["m"] >= self.months[0]) & (r["m"] <= self.months[-1]) & r["code"].isin(self.codes)]
            ii = (r["m"] - self.months[0]).to_numpy(dtype=int)
            jj = self.codes.get_indexer(r["code"])
            ok = r["first"].notna().to_numpy()
            act[ii[ok], jj[ok]] = pd.to_datetime(r.loc[ok, "first"]).to_numpy(dtype="datetime64[ns]")
            ok2 = r["corr_first"].notna().to_numpy()
            self.corr[ii[ok2], jj[ok2]] = pd.to_datetime(r.loc[ok2, "corr_first"]).to_numpy(dtype="datetime64[ns]")
        self.act = act
        has = ~np.isnat(act)
        self.stat["actual_found"] = int(has.sum())
        self.avail_act = np.where(has, act, est)          # 실제 우선
        self.avail_est = est                              # 추정만

    # 월 격자 → 날짜 격자
    def daily(self, M, dates, mode="act"):
        A = self.avail_act if mode == "act" else self.avail_est
        dts = pd.to_datetime(pd.Index(dates)).to_numpy(dtype="datetime64[ns]")
        out = np.full((len(dates), M.shape[1]), np.nan, dtype="float32")
        vals = M.to_numpy(dtype="float32")
        valid = ~np.isnan(vals) & ~np.isnat(A)
        for j in range(M.shape[1]):
            v = valid[:, j]
            if not v.any():
                continue
            pos = np.searchsorted(dts, A[v, j], side="right")      # 접수일 다음 거래일부터
            ok = pos < len(dts)
            vv = vals[v, j][ok]
            pp = pos[ok]
            ordr = np.lexsort((np.arange(len(pp)), pp))              # 같은 날이면 뒤 분기 값이 남음
            col = out[:, j]
            col[pp[ordr]] = vv[ordr]
        df = pd.DataFrame(out, index=list(dates), columns=M.columns)
        return df.ffill()

    def scale(self, mult):
        """금액 항목을 원 단위로(EPS 는 주당 값이라 제외)."""
        for k in self.frames:
            if not k.endswith(".EPS"):
                self.frames[k] = self.frames[k] * mult

    # 분기 파생(월 격자 위에서)
    def f(self, key):
        return self.frames.get(key)

    @staticmethod
    def ttm(q):
        return (q + q.shift(3) + q.shift(6) + q.shift(9)).replace([np.inf, -np.inf], np.nan)


# ───────────────────────── 통계 ─────────────────────────
def pct_rank_rows(S):
    return S.rank(axis=1, pct=True)


def block_boot_ci(x, block=3, B=2000, seed=7):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 8:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    nb = int(math.ceil(n / block))
    starts = rng.integers(0, n, size=(B, nb))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    m = x[idx.reshape(B, -1)[:, :n]].mean(axis=1)
    return (float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5)))


def nw_t(x, lag):
    """뉴이-웨스트 t (겹치는 보유 구간용)."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 30:
        return np.nan
    e = x - x.mean()
    g0 = (e * e).sum() / n
    s = g0
    for k in range(1, min(lag, n - 1) + 1):
        w = 1 - k / (lag + 1)
        s += 2 * w * (e[k:] * e[:-k]).sum() / n
    se = math.sqrt(max(s, 1e-18) / n)
    return float(x.mean() / se)


def summarize(a, b, cost, ppy, with_ci=True):
    """a: 선택 평균 수익률(%) 배열, b: 비교군 평균(%) 배열(같은 길이), cost: 왕복 비용(%p).
    복리 지표는 회차별 단순 평균과 구분해 따로 계산한다."""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    n = len(a)
    r = {"rounds": n}
    if n == 0:
        return r
    raw = a - b
    e = raw - cost
    r.update({"mean_ret": a.mean(), "mean_bench": b.mean(), "median_ret": float(np.median(a)),
              "excess_raw": raw.mean(), "excess_net": e.mean(), "excess_net_median": float(np.median(e)),
              "hit": float((e > 0).mean() * 100), "std_excess": float(e.std(ddof=1)) if n > 1 else np.nan,
              "t_net": float(e.mean() / (e.std(ddof=1) / math.sqrt(n))) if n > 2 and e.std(ddof=1) > 0 else np.nan,
              "ratio_like": float(e.mean() / e.std(ddof=1) * math.sqrt(ppy)) if n > 2 and e.std(ddof=1) > 0 else np.nan})
    if with_ci:
        lo, hi = block_boot_ci(e)
        r["ci95_lo"], r["ci95_hi"] = lo, hi
    return r


def mdd(nav):
    nav = np.asarray(nav, dtype=float)
    peak = np.maximum.accumulate(nav)
    return float(((nav / peak) - 1).min() * 100)


def now_kst():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
