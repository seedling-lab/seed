"""미국 1분봉의 날짜·시각 라벨 점검 (POSTBOX 업무 000007).

분봉 API 는 한국 기준 일자·시각(korea_date, korea_hour)만 준다. 서머타임 철에 00시대 줄의 날짜가
하루 어긋나 보인다는 의심을 두 가지로 확인한다.
 1) 줄 사이 이음매: 원래 순서(한국일자, 체결시간)로 이웃한 1분 줄의 '앞 종가 → 뒤 시가' 가격 차이(bp)를
    시각별·계절별 중앙값으로 본다. 어긋난 곳에서만 크게 튄다.
 2) 일봉 대조: 날짜 맞추기 규칙(k시 이전 줄은 하루 뒤로)을 바꿔 가며 정규장(미국 동부 09:30~15:59)
    하루치를 묶어, 미국 일봉(원주가)의 시가·고가·저가·종가·거래량과 맞는 비율을 본다.
로그에는 날짜·건수·비율·bp 만 찍는다(가격 값은 찍지 않음).

실행: python3 -m seed.minutes_dst --min 월파일폴더 --daily 일봉폴더 [--symbols A,B] [--out report.txt]
"""
import argparse
import glob
import os
import sys
from datetime import date

import numpy as np
import pandas as pd

KST, NY = "Asia/Seoul", "America/New_York"
SUMMER = (date(2026, 3, 10), date(2026, 10, 30))   # 서머타임이 확실한 날(전환 앞뒤 며칠은 뺀다)
WINTER_END, WINTER_START = date(2026, 3, 6), date(2026, 11, 4)
PRICE_TOL, VOL_TOL = 0.001, 0.02


def pick(cols, *names):
    for n in names:
        if n in cols:
            return n
    for n in names:
        for c in cols:
            if c.startswith(n):
                return c
    raise KeyError(f"열을 찾지 못함: {names} · 있는 열: {list(cols)}")


def season_of(d):
    if SUMMER[0] <= d <= SUMMER[1]:
        return "여름"
    if d <= WINTER_END or d >= WINTER_START:
        return "겨울"
    return "전환"


def shifted_ts(d, h, k):
    """한국일자(d)와 체결시간(h)을 시각으로. 0시 이상 k시 미만 줄은 날짜를 하루 뒤로(k=0 이면 그대로)."""
    ts = pd.to_datetime(d.str.replace("-", "") + h.str.zfill(6), format="%Y%m%d%H%M%S")
    if k:
        ts = ts + pd.to_timedelta((ts.dt.hour < k).astype(int), unit="D")
    return ts


def to_et(ts):
    return ts.dt.tz_localize(KST).dt.tz_convert(NY)


def load_minutes(files):
    out = []
    for f in files:
        df = pd.read_csv(f, dtype=str, encoding="utf-8-sig")
        c = df.columns
        m = {"d": pick(c, "한국일자"), "h": pick(c, "체결시간"), "o": pick(c, "시가"), "hi": pick(c, "고가"),
             "lo": pick(c, "저가"), "c": pick(c, "현재가"), "v": pick(c, "체결거래량")}
        x = pd.DataFrame({k: df[v] for k, v in m.items()})
        out.append(x)
    x = pd.concat(out, ignore_index=True).dropna(subset=["d", "h"])
    for k in ("o", "hi", "lo", "c", "v"):
        x[k] = pd.to_numeric(x[k], errors="coerce")
    x["d"], x["h"] = x["d"].str.strip(), x["h"].str.strip()
    return x.drop_duplicates(["d", "h"]).sort_values(["d", "h"]).reset_index(drop=True)


def load_daily(path):
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    c = df.columns
    if any(n.startswith("구분") for n in c):
        t = pick(c, "구분")
        raw = df[t].str.contains("원주가", na=False)
        if raw.any():
            df = df[raw]
    x = pd.DataFrame({"date": pd.to_datetime(df[pick(c, "일자", "날짜", "기준일")], errors="coerce").dt.date,
                      "o": df[pick(c, "시가")], "hi": df[pick(c, "고가")], "lo": df[pick(c, "저가")],
                      "c": df[pick(c, "종가")], "v": df[pick(c, "거래량", "누적거래량")]})
    for k in ("o", "hi", "lo", "c", "v"):
        x[k] = pd.to_numeric(x[k].str.replace(",", ""), errors="coerce")
    return x.dropna(subset=["date"]).drop_duplicates("date").set_index("date")


def sessions(mins, k, label_end, hshift=0):
    """정규장(미국 동부) 하루치씩 묶는다. label_end=True 면 체결시간을 봉의 끝 시각으로 본다."""
    ts = shifted_ts(mins["d"], mins["h"], k) + pd.to_timedelta(hshift, unit="h")
    et = to_et(ts)
    m = et.dt.hour * 60 + et.dt.minute
    ok = (m >= 571) & (m <= 960) if label_end else (m >= 570) & (m < 960)
    x = mins[ok].assign(ts=ts[ok].values, ed=et[ok].dt.date.values).sort_values("ts")
    g = x.groupby("ed").agg(o=("o", "first"), c=("c", "last"), hi=("hi", "max"), lo=("lo", "min"),
                            v=("v", "sum"), n=("c", "size"))
    return g[g["n"] >= 380]


def match_rates(sess, daily):
    j = sess.join(daily, lsuffix="_m", rsuffix="_d", how="inner").dropna()
    rel = lambda a, b: (a - b).abs() / b.abs().clip(lower=1e-9)
    ok = {"시가": rel(j.o_m, j.o_d) < PRICE_TOL, "고가": rel(j.hi_m, j.hi_d) < PRICE_TOL,
          "저가": rel(j.lo_m, j.lo_d) < PRICE_TOL, "종가": rel(j.c_m, j.c_d) < PRICE_TOL,
          "거래량": rel(j.v_m, j.v_d) < VOL_TOL}
    ok["고저종"] = ok["고가"] & ok["저가"] & ok["종가"]
    return j, {k: float(v.mean()) * 100 if len(v) else float("nan") for k, v in ok.items()}


def offset_scan(sess, daily, offs=(-2, -1, 0, 1, 2), tol=0.003):
    """정규장 하루치(sess)의 종가·고가·저가를, 일봉의 '며칠 앞뒤' 날과 견줘 어느 쪽과 가장 잘 맞는지.
    off=0 이 가장 높으면 날짜가 맞고, off=±1 이 높으면 하루 어긋난 것. 돌려줌: {off: (종가 맞는 %, 고저종 맞는 %)}, 날수, 비율 중앙값."""
    days = list(daily.index)
    pos = {d: i for i, d in enumerate(days)}
    rel = lambda a, b: abs(a - b) / max(abs(b), 1e-9)
    res = {o: [0, 0] for o in offs}
    n = 0
    vr = []
    for d, r in sess.iterrows():
        if d not in pos:
            continue
        n += 1
        for o in offs:
            i = pos[d] + o
            if 0 <= i < len(days):
                q = daily.iloc[i]
                c_ok = rel(r.c, q.c) < tol
                res[o][0] += c_ok
                res[o][1] += c_ok and rel(r.hi, q.hi) < tol and rel(r.lo, q.lo) < tol
        q = daily.iloc[pos[d]]
        if q.v:
            vr.append(r.v / q.v)
    out = {o: (100 * a / n if n else float("nan"), 100 * b / n if n else float("nan")) for o, (a, b) in res.items()}
    return out, n, (float(np.median(vr)) if vr else float("nan"))


def break_table(mins):
    """원래 순서에서 1분 간격으로 이어진 이웃 줄의 '앞 종가 → 뒤 시가' 차이(bp) 중앙값을 시각·계절별로."""
    ts = pd.to_datetime(mins["d"].str.replace("-", "") + mins["h"].str.zfill(6), format="%Y%m%d%H%M%S")
    gap = ts.diff().dt.total_seconds()
    bp = (np.log(mins["o"] / mins["c"].shift()).abs() * 1e4).where(gap == 60)
    seas = mins["d"].map(lambda s: season_of(date.fromisoformat(s)))
    t = pd.DataFrame({"s": seas, "hour": ts.dt.hour, "bp": bp}).dropna()
    return t.groupby(["s", "hour"])["bp"].agg(["median", "size"])


def run(min_dir, daily_dir, symbols, out):
    lines = []
    p = lambda s="": (print(s), lines.append(s))
    files = glob.glob(os.path.join(min_dir, "**", "*_1분봉.csv"), recursive=True)
    syms = symbols or sorted({os.path.basename(f).split("_")[0] for f in files})
    p(f"# 분봉 날짜 라벨 점검 — 종목 {len(syms)}개: {', '.join(syms)}")
    rows = {}
    brk = {}
    scan = {}
    hs = []
    for s in syms:
        fs = sorted(f for f in files if os.path.basename(f).startswith(s + "_"))
        if not fs:
            continue
        mins = load_minutes(fs)
        dpath = os.path.join(daily_dir, f"{s}.csv")
        p(f"- {s}: 월 파일 {len(fs)}개 · 줄 {len(mins):,} · 한국일자 {mins['d'].min()} ~ {mins['d'].max()}")
        if s in ("QQQ", "SOXL", "SOXS") and s not in brk:
            brk[s] = break_table(mins)
        if not os.path.exists(dpath):
            p(f"  일봉 파일 없음: {dpath}")
            continue
        daily = load_daily(dpath)
        for k in (0, 1, 2):
            for end in (False, True):
                sess = sessions(mins, k, end)
                j, _ = match_rates(sess, daily)
                j = j.assign(s=s, k=k, end=end, season=[season_of(d) for d in j.index])
                rows.setdefault((k, end), []).append(j)
                if not end:
                    scan.setdefault(k, []).append((s, sess.assign(season=[season_of(d) for d in sess.index]), daily))
        if s in ('QQQ', 'SOXL', 'SOXS'):  # 시각이 한 시간씩 어긋났는지(여름에 겨울 시차를 쓴 경우 등)
            for k in (0, 1):
                for h in (-2, -1, 1, 2):
                    se = sessions(mins, k, False, h)
                    hs.append((s, k, h, se.assign(season=[season_of(d) for d in se.index]), daily))
    p()
    p("## 1) 이음매 점검 — 이웃 1분 줄의 가격 차이 중앙값(bp), 시각은 뒤 줄 기준 한국 시각")
    for s, t in brk.items():
        for season in ("여름", "겨울"):
            if season in t.index.get_level_values(0):
                x = t.loc[season]
                x = x[x["size"] >= 30]
                p(f"{s} {season}: " + " ".join(f"{h:02d}시={r['median']:.1f}" for h, r in x.iterrows()))
    p()
    p("## 2) 일봉 대조 — 정규장 하루치가 일봉(원주가)과 맞는 비율(%)")
    p("규칙 k = 한국 0시~k시 미만 줄의 날짜를 하루 뒤로(k=0 은 원래 라벨 그대로). 봉 = 체결시간이 봉의 시작/끝")
    p("| 규칙 | 시각 | 계절 | 날수 | 시가 | 고저종 | 거래량 |")
    p("|---|---|---|---:|---:|---:|---:|")
    for (k, end), parts in sorted(rows.items()):
        j = pd.concat(parts)
        for season in ("여름", "겨울"):
            x = j[j["season"] == season]
            if not len(x):
                p(f"| k={k} | {'끝' if end else '시작'} | {season} | 0 | - | - | - |")
                continue
            rel = lambda a, b: (a - b).abs() / b.abs().clip(lower=1e-9)
            o = (rel(x.o_m, x.o_d) < PRICE_TOL).mean() * 100
            hlc = ((rel(x.hi_m, x.hi_d) < PRICE_TOL) & (rel(x.lo_m, x.lo_d) < PRICE_TOL)
                   & (rel(x.c_m, x.c_d) < PRICE_TOL)).mean() * 100
            v = (rel(x.v_m, x.v_d) < VOL_TOL).mean() * 100
            p(f"| k={k} | {'끝' if end else '시작'} | {season} | {len(x)} | {o:.0f} | {hlc:.0f} | {v:.0f} |")
    p()
    p("## 3) 날짜 어긋남 직접 확인 — 하루치 종가·고저종이 일봉의 '며칠 앞뒤' 날과 맞는 비율(%)")
    p("off=0 이 가장 높으면 그 규칙의 날짜가 맞다. off=-1/+1 이 높으면 하루 어긋남. 허용 오차 0.3%, 종목 합산")
    p("| 규칙 | 계절 | 날수 | 항목 | off=-2 | off=-1 | off=0 | off=+1 | off=+2 | 거래량(분봉합/일봉) 중앙값 |")
    p("|---|---|---:|---|---:|---:|---:|---:|---:|---:|")
    for k in sorted(scan):
        for season in ("여름", "겨울"):
            tot = {o: [0.0, 0.0] for o in (-2, -1, 0, 1, 2)}
            nn, vrs = 0, []
            for s, sess, daily in scan[k]:
                x = sess[sess["season"] == season]
                if not len(x):
                    continue
                res, n, vr = offset_scan(x, daily)
                nn += n
                vrs.append(vr)
                for o, (a, b) in res.items():
                    tot[o][0] += a * n / 100
                    tot[o][1] += b * n / 100
            if not nn:
                p(f"| k={k} | {season} | 0 | - | - | - | - | - | - | - |")
                continue
            vm = float(np.nanmedian(vrs)) if vrs else float("nan")
            p(f"| k={k} | {season} | {nn} | 종가 | " + " | ".join(f"{100 * tot[o][0] / nn:.0f}" for o in (-2, -1, 0, 1, 2)) + f" | {vm:.2f} |")
            p(f"| k={k} | {season} | {nn} | 고저종 | " + " | ".join(f"{100 * tot[o][1] / nn:.0f}" for o in (-2, -1, 0, 1, 2)) + " | |")
    p()
    p("## 4) 시각이 한 시간씩 어긋났는지 — 한국 시각을 h시간 밀고 정규장을 다시 묶었을 때 고저종·종가가 일봉 같은 날과 맞는 비율(%)")
    p("| 규칙 k | 밀기 h | 계절 | 날수 | 종가 | 고저종 |")
    p("|---|---:|---|---:|---:|---:|")
    for k in (0, 1):
        for h in (-2, -1, 1, 2):
            for season in ("여름", "겨울"):
                nn, c_ok, b_ok = 0, 0.0, 0.0
                for s_, k_, h_, sess, daily in hs:
                    if k_ != k or h_ != h:
                        continue
                    x = sess[sess["season"] == season]
                    if not len(x):
                        continue
                    res, n, _ = offset_scan(x, daily, offs=(0,))
                    nn += n
                    c_ok += res[0][0] * n / 100
                    b_ok += res[0][1] * n / 100
                if nn:
                    p(f"| k={k} | {h:+d} | {season} | {nn} | {100 * c_ok / nn:.0f} | {100 * b_ok / nn:.0f} |")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", required=True)
    ap.add_argument("--daily", required=True)
    ap.add_argument("--symbols", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    run(a.min, a.daily, [s for s in a.symbols.split(",") if s], a.out)


if __name__ == "__main__":
    sys.exit(main())
