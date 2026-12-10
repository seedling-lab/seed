"""평가 엔진: 신호일 격자 → 선정 → 진입·청산 수익률 → 회차별 표.

규칙(보고서에 같은 말로 적는다)
- 신호일 i 의 종가까지의 자료로 점수를 만들고, 신호일 격자는 252번째 거래일부터 h 거래일마다(겹치지 않음).
- 선정은 신호일에 고정. 뒤 가격이 없어도 선정에서 빼지 않고 '미체결/결측'으로 센다(미래 수익률 결측 제거 후 선정 금지).
- 진입 방식: open1 = 다음 거래일 시가 → i+h 종가(h 거래일 보유) · close1 = 다음 거래일 종가 → i+1+h 종가(기존 검증 방식)
  · open1x = 다음 거래일 시가 → i+1+h 종가(기존 '익일 시가' 보조 방식).
- 미체결: 다음 거래일 거래량 0 또는 시가 결측(거래정지 등). 상한가 갭(시가/전일종가 ≥ +29%)은 민감도에서만 미체결로 본다.
- 비교군: 같은 신호일 유동성 통과 전체의 같은 방식 평균(동일 투자 가능 종목군).
"""
import math

import numpy as np
import pandas as pd

from .lib import GRID0, HS, PHASES, summarize


class Engine:
    def __init__(self, W, U, dates):
        """W: {'O','H','L','C','VOL','VAL'} 날짜×종목 표(float32), U: 유동성 통과 표(bool)."""
        self.dates = list(dates)
        self.n = len(self.dates)
        self.codes = list(W["C"].columns)
        self.N = len(self.codes)
        self.O = W["O"].reindex(index=self.dates, columns=self.codes).to_numpy(dtype="float64")
        self.C = W["C"].reindex(index=self.dates, columns=self.codes).to_numpy(dtype="float64")
        self.VOL = W["VOL"].reindex(index=self.dates, columns=self.codes).to_numpy(dtype="float64")
        self.U = U.reindex(index=self.dates, columns=self.codes).fillna(False).to_numpy(dtype=bool)
        self.rows5 = [i for i in range(GRID0, self.n - 62, 5)]          # 가장 촘촘한 격자(5일)
        self.grid = {h: [i for i in range(GRID0, self.n - h - 2, h)] for h in HS}
        self.pos5 = {i: k for k, i in enumerate(self.rows5)}
        self.ret = {}
        self._build_returns()

    def _build_returns(self):
        O, C, VOL = self.O, self.C, self.VOL
        for h in HS:
            for mode in ("open1", "close1", "open1x"):
                R = np.full((len(self.grid[h]), self.N), np.nan)
                for k, i in enumerate(self.grid[h]):
                    if mode == "open1":
                        ent, ex = O[i + 1], C[i + h]
                    elif mode == "close1":
                        ent, ex = C[i + 1], C[i + 1 + h]
                    else:
                        ent, ex = O[i + 1], C[i + 1 + h]
                    with np.errstate(divide="ignore", invalid="ignore"):
                        r = ex / ent - 1
                    halt = ~(VOL[i + 1] > 0) | ~(ent > 0)
                    r = np.where(halt | ~np.isfinite(r), np.nan, r)
                    R[k] = r * 100
                self.ret[(h, mode)] = R
        # 상한가 갭 미체결 표시(다음 날 시가/신호일 종가 ≥ 1.29)
        self.gapup = {}
        for h in HS:
            G = np.zeros((len(self.grid[h]), self.N), dtype=bool)
            for k, i in enumerate(self.grid[h]):
                with np.errstate(divide="ignore", invalid="ignore"):
                    G[k] = (O[i + 1] / C[i]) >= 1.29
            self.gapup[h] = G

    # ───────── 점수 표 → 격자 행 ─────────
    def rows_of(self, S, h):
        """S: 날짜×종목 점수(DataFrame, 높을수록 좋음) → h 격자 행의 배열."""
        A = S.reindex(index=self.dates, columns=self.codes).to_numpy(dtype="float32")
        return A[self.grid[h]]

    def phase_mask(self, h, phase):
        lo, hi = PHASES[phase]
        ks = []
        for k, i in enumerate(self.grid[h]):
            d = self.dates[i]
            if d < lo:
                continue
            last = self.dates[min(i + 1 + h, self.n - 1)]
            if last > hi and hi != "2099-12-31":
                continue
            ks.append(k)
        return np.array(ks, dtype=int)

    # ───────── 선정 ─────────
    @staticmethod
    def pick(s, el, spec):
        """s: 점수(N,), el: 후보 마스크. spec: ('pct', 0.1) 또는 ('n', 20). → 선정 위치 배열."""
        cand = np.where(el & np.isfinite(s))[0]
        if len(cand) < 30:
            return None
        order = cand[np.argsort(-s[cand], kind="stable")]
        k = max(1, int(math.ceil(spec[1] * len(cand)))) if spec[0] == "pct" else min(spec[1], len(cand))
        return order[:k]

    def run(self, Srows, h, mode, spec, ks, direction="high", extra_excl=None, gap_excl=False, Uover=None):
        """Srows: rows_of 결과(격자 행×종목). ks: 쓸 회차 위치. → 회차별 표(DataFrame)."""
        R = self.ret[(h, mode)]
        out = []
        prev = None
        for k in ks:
            i = self.grid[h][k]
            el = (self.U[i] if Uover is None else Uover[i])
            s = Srows[k].astype(float)
            if direction == "low":
                s = -s
            if extra_excl is not None:
                el = el & ~extra_excl[i]
            sel = self.pick(s, el, spec)
            bench_mask = self.U[i]
            r = R[k]
            if gap_excl:
                r = np.where(self.gapup[h][k], np.nan, r)
            rb = r[bench_mask]
            rec = {"k": k, "i": i, "신호일": self.dates[i], "진입일": self.dates[i + 1],
                   "종료일": self.dates[min(i + (h if mode == "open1" else 1 + h), self.n - 1)], "후보수": int((el & np.isfinite(s)).sum())}
            if sel is None:
                rec.update({"선정수": 0, "미체결결측": 0, "a": np.nan, "b": np.nan, "교체율": np.nan})
                out.append(rec)
                continue
            rs = r[sel]
            valid = np.isfinite(rs)
            cur = set(sel.tolist())
            to = np.nan if prev is None else len(cur - prev) / max(len(cur), 1)
            prev = cur
            rec.update({"선정수": len(sel), "미체결결측": int((~valid).sum()), "a": float(rs[valid].mean()) if valid.any() else np.nan,
                        "b": float(np.nanmean(rb)) if np.isfinite(rb).any() else np.nan, "교체율": to,
                        "sel": sel})
            out.append(rec)
        return pd.DataFrame(out)


def stats_of(T, h, cost, ppy=None, with_ci=True):
    """회차 표 → summarize + 보조(선정수·미체결·교체율)."""
    ppy = ppy or 252.0 / h
    if T is None or len(T) == 0:
        return {"rounds": 0}
    v = T[(T["선정수"] > 0) & np.isfinite(T["a"]) & np.isfinite(T["b"])]
    r = summarize(v["a"].to_numpy(), v["b"].to_numpy(), cost, ppy, with_ci)
    if len(v):
        r["sel_mean"] = float(v["선정수"].mean())
        r["unfilled_pct"] = float(v["미체결결측"].sum() / max(v["선정수"].sum(), 1) * 100)
        r["turnover"] = float(v["교체율"].mean()) if v["교체율"].notna().any() else np.nan
        # 교체비용 반영: 새로 들어온 비율 × 비용(첫 회차는 전액)
        to = v["교체율"].fillna(1.0).to_numpy()
        e2 = (v["a"].to_numpy() - v["b"].to_numpy()) - cost * to
        r["excess_net_turnover_cost"] = float(e2.mean())
    r["coverage_pct"] = float(len(v) / max(len(T), 1) * 100)
    return r


def compound(T, cost, h):
    """회차별 선택 수익률을 복리로 이은 포트폴리오 지표(회차 평균과 구분). 비용은 회차마다 전액."""
    v = T[(T["선정수"] > 0) & np.isfinite(T["a"])]
    if len(v) < 3:
        return {}
    ra = (v["a"].to_numpy() - cost) / 100.0
    rb = v["b"].to_numpy() / 100.0
    na, nb = np.cumprod(1 + ra), np.cumprod(1 + rb)
    yrs = len(v) * h / 252.0
    peak = np.maximum.accumulate(np.concatenate([[1.0], na]))
    dd = (np.concatenate([[1.0], na]) / peak - 1).min() * 100
    vol = float(np.std(ra, ddof=1) * math.sqrt(252.0 / h) * 100)
    return {"cagr_net": float((na[-1] ** (1 / yrs) - 1) * 100), "cagr_bench": float((nb[-1] ** (1 / yrs) - 1) * 100),
            "vol_ann": vol, "mdd_round": float(dd), "years": float(yrs)}
