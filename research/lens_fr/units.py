"""분할 실행 단위. 각 단위는 별도 프로세스로 돌고, 필요한 입력만 디스크에서 읽고, 결과를 디스크에 쓰고 끝난다.
단위: prep → ind_price / ind_flow / ind_fin → exist → screen → final → bands → outputs
저장 구조(로컬 work/): prep/(정제 입력) rows/(지표별 신호일 점수) out/<단위>/(결과)
"""
import glob
import gzip
import io
import json
import os
import pickle
import sys
import time

import numpy as np
import pandas as pd
import zstandard as zstd

sys.path.insert(0, os.getcwd())
from research.lens_fr import indicators as im  # noqa: E402
from research.lens_fr import lib, pricebands, study  # noqa: E402
from research.lens_fr.engine import Engine, compound, stats_of  # noqa: E402

WORK = os.environ.get("LENS_WORK", "work")
RAW = os.environ.get("LENS_RAW", "d")
PREP = f"{WORK}/prep"
ROWS = f"{WORK}/rows"


def out_dir(unit):
    d = f"{WORK}/out/{unit}"
    os.makedirs(d, exist_ok=True)
    return d


def log(*a):
    study.log(*a)


# ───────── 배열 저장(zstd) ─────────
def save_arr(name, arr):
    os.makedirs(PREP, exist_ok=True)
    with open(f"{PREP}/{name}.npy.zst", "wb") as f:
        with zstd.ZstdCompressor(level=3, threads=2).stream_writer(f) as w:
            np.lib.format.write_array(w, np.ascontiguousarray(arr), allow_pickle=False)


def load_arr(name):
    with open(f"{PREP}/{name}.npy.zst", "rb") as f:
        with zstd.ZstdDecompressor().stream_reader(f) as r:
            return np.lib.format.read_array(io.BytesIO(r.read()), allow_pickle=False)


def jload(name):
    return json.load(open(f"{PREP}/{name}", encoding="utf-8"))


def frame(name, dates=None, codes=None):
    dates = dates or jload("dates.json")
    codes = codes or jload("codes.json")
    return pd.DataFrame(load_arr(name), index=dates, columns=codes)


def grids(n):
    return {h: [i for i in range(lib.GRID0, n - h - 2, h)] for h in lib.HS}


# ───────── prep ─────────
def unit_prep(limit=0):
    os.makedirs(PREP, exist_ok=True)
    src = RAW
    info_csv = f"{src}/12_퀀트/종목정보_KR.csv"
    idx_csv = f"{src}/idx/idx.csv"
    only = set(pd.read_csv(info_csv, dtype={"code": str})["code"])
    W = lib.load_bars(f"{src}/02_일봉/KR", limit, only)
    C = W["C"]
    dates, codes = list(C.index), list(C.columns)
    log("일봉", C.shape, dates[0], dates[-1])
    F = lib.load_flow(f"{src}/03_투자자·프로그램/KR", codes)
    for k in F:
        F[k] = F[k].reindex(index=dates, columns=codes)
    fl = lib.load_fin_long(f"{src}/04_재무/KR", set(codes))
    rel = lib.load_actual_release(f"{src}/07_공시/KR") if os.path.isdir(f"{src}/07_공시/KR") else None
    P = lib.FinPIT(fl, rel)
    del fl
    info = pd.read_csv(info_csv, dtype={"code": str, "ind": str}).drop_duplicates("code").set_index("code")
    shares = info["shares"].reindex(codes)
    IND = info["ind"].reindex(codes)
    mcap_proxy = C.mul(shares, axis=1)
    ast_last = P.frames["재무상태표.자산총계"].ffill().iloc[-1]
    ratio = (ast_last / mcap_proxy.iloc[-1]).replace([np.inf, -np.inf], np.nan)
    ratio = ratio[ratio > 0].dropna()
    lg = float(np.log10(ratio).median())
    cand = {0: 1.0, 3: 1e3, 6: 1e6, 8: 1e8}
    pw = min(cand, key=lambda k: abs((lg + k) - 0.2))
    fin_unit = {"log10(자산총계/시총 근사) 중앙값": round(lg, 2), "적용 배수(자료 값 × 배수 = 원)": cand[pw]}
    log("재무 단위 점검:", fin_unit)
    P.scale(cand[pw])
    mcap_act = None
    fs = sorted(glob.glob(f"{src}/15_KRX/상장주식수_시가총액/*/*.csv"))
    if fs:
        parts = [pd.read_csv(f, encoding="utf-8-sig", dtype=str, usecols=lambda c: c in ("기준일", "종목코드", "시가총액")) for f in fs]
        k = pd.concat(parts)
        k["date"] = lib.nd(k["기준일"])
        k["code"] = k["종목코드"].str.strip().str.zfill(6)
        k["m"] = lib.num(k["시가총액"])
        mcap_act = k.pivot_table(index="date", columns="code", values="m", aggfunc="last").reindex(index=dates, columns=codes)
        del parts, k
    V20 = W["VAL"].rolling(20, min_periods=15).mean()
    U = ((V20 >= lib.LIQ_VALUE) & (C >= lib.LIQ_PRICE)).fillna(False)
    from seed.finfactors import fin_codes_from_index
    fcodes = fin_codes_from_index(idx_csv) or set()
    isfin = IND.isin(fcodes).to_numpy()
    mk = None
    p = f"{src}/15_KRX/종목기본정보.csv"
    if os.path.exists(p):
        kb = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
        ccol = next((c for c in kb.columns if "종목코드" in c or c in ("code", "단축코드")), None)
        mcol = next((c for c in kb.columns if "시장" in c), None)
        if ccol and mcol:
            mk = pd.Series(kb[mcol].str.strip().to_numpy(), index=kb[ccol].str.strip().str.zfill(6)).reindex(codes)
    # 진단(읽기 전용)
    S = {"W": W, "F": F, "P": P, "rel": rel, "mcap_proxy": mcap_proxy, "mcap_act": mcap_act}
    D = study.section("자료 진단", study.diagnose, S, PREP)
    if D is not None:
        D["재무 단위 점검"] = fin_unit
        json.dump(D, open(f"{PREP}/자료진단.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    json.dump(dates, open(f"{PREP}/dates.json", "w"))
    json.dump(codes, open(f"{PREP}/codes.json", "w"))
    for k in ("O", "H", "L", "C", "VOL", "VAL"):
        save_arr(k, W[k].to_numpy(dtype="float32"))
    for g, df in F.items():
        save_arr(f"flow_{g}", df.to_numpy(dtype="float32"))
    json.dump(list(F.keys()), open(f"{PREP}/flow_groups.json", "w"))
    save_arr("U", U.to_numpy(dtype=bool))
    save_arr("shares", shares.to_numpy(dtype="float64"))
    save_arr("isfin", isfin)
    json.dump({c: (v if isinstance(v, str) else None) for c, v in IND.items()}, open(f"{PREP}/ind.json", "w"), ensure_ascii=False)
    json.dump({c: (v if isinstance(v, str) else None) for c, v in (mk.items() if mk is not None else [])}, open(f"{PREP}/market.json", "w"), ensure_ascii=False)
    if mcap_act is not None:
        save_arr("mcap_act", mcap_act.to_numpy(dtype="float64"))
    P.fq = None
    P.fy_pairs = None
    with open(f"{PREP}/fin.pkl.zst", "wb") as f:
        with zstd.ZstdCompressor(level=3).stream_writer(f) as w:
            pickle.dump(P, w, protocol=5)
    json.dump({"fin_unit": fin_unit, "n_dates": len(dates), "n_codes": len(codes), "limit": limit}, open(f"{PREP}/prep_info.json", "w"))
    # 진단 파일은 별도 결과로 둔다
    return {"rows": len(dates), "codes": len(codes)}


def load_fin():
    with open(f"{PREP}/fin.pkl.zst", "rb") as f:
        with zstd.ZstdDecompressor().stream_reader(f) as r:
            return pickle.load(r)


# ───────── 지표 단위 ─────────
def unit_ind(domain, only=None):
    dates, codes = jload("dates.json"), jload("codes.json")
    n = len(dates)
    gr = grids(n)
    U = load_arr("U")
    U20 = U[gr[20]]
    isfin = load_arr("isfin")
    os.makedirs(ROWS, exist_ok=True)
    os.makedirs(f"{WORK}/meta", exist_ok=True)
    done = []

    def sink(meta, S):
        iid = meta["indicator_id"]
        if only and iid not in only:
            return
        A = S.reindex(index=dates, columns=codes).to_numpy(dtype="float32", copy=True)
        A[~np.isfinite(A)] = np.nan
        rows = {f"h{h}": A[gr[h]].copy() for h in lib.HS}
        if iid[0] in "EVQ":
            for k in rows:
                rows[k][:, isfin] = np.nan
        np.savez_compressed(f"{ROWS}/{iid}.npz", **rows)
        r20 = rows["h20"]
        meta = dict(meta)
        meta["cov"] = float((np.isfinite(r20) & U20).sum() / max(U20.sum(), 1))
        meta["rows_h20"] = int(r20.shape[0])
        meta["domain"] = domain
        json.dump(meta, open(f"{WORK}/meta/{iid}.json", "w", encoding="utf-8"), ensure_ascii=False)
        done.append(iid)

    im.SINK = sink
    reg = []
    W = {}
    if domain == "price":
        for k in ("O", "H", "L", "C", "VOL", "VAL"):
            W[k] = frame(k, dates, codes)
        im.build_price(W, reg)
    elif domain == "flow":
        for k in ("C", "VOL"):
            W[k] = frame(k, dates, codes)
        F = {g: frame(f"flow_{g}", dates, codes) for g in jload("flow_groups.json")}
        IND = pd.Series(jload("ind.json")).reindex(codes)
        shares = pd.Series(load_arr("shares"), index=codes)
        im.build_flow(W, F, reg, IND, shares)
    elif domain == "fin":
        W["C"] = frame("C", dates, codes)
        P = load_fin()
        shares = pd.Series(load_arr("shares"), index=codes)
        mcap = W["C"].mul(shares, axis=1)
        if os.path.exists(f"{PREP}/mcap_act.npy.zst"):
            ma = frame("mcap_act", dates, codes)
            mcap = ma.where(ma.notna(), mcap)
        im.build_fin(W, P, reg, mcap)
    im.SINK = None
    log(f"지표 {domain}: {len(done)}개 저장")
    return {"indicators": done}


def list_meta():
    out = []
    for p in sorted(glob.glob(f"{WORK}/meta/*.json")):
        out.append(json.load(open(p, encoding="utf-8")))
    return out


class RS:
    def __init__(self, d=ROWS):
        self.d = d

    def get(self, iid, h):
        with np.load(f"{self.d}/{iid}.npz") as z:
            return z[f"h{h}"]


# ───────── 공통: 엔진 적재 ─────────
def make_engine():
    dates, codes = jload("dates.json"), jload("codes.json")
    W = {k: frame(k, dates, codes) for k in ("O", "C", "VOL")}
    U = frame("U", dates, codes)
    eng = Engine(W, U, dates)
    del W
    return eng


# ───────── 기존 모형 재현 ─────────
def unit_exist():
    out = out_dir("exist")
    dates, codes = jload("dates.json"), jload("codes.json")
    json.dump({"dates": dates, "codes": codes}, open(f"{out}/grid_info.json", "w"))
    import subprocess
    for ph in ("exist_repro", "exist_scores"):      # 두 경로를 서로 다른 프로세스로(메모리 피크 분리)
        r = subprocess.run([sys.executable, "-u", "-m", "research.lens_fr.study", "--src", RAW, "--out", out, "--phase", ph])
        log(f"기존 모형 {ph} 종료코드 {r.returncode}")
        if ph == "exist_scores" and r.returncode != 0:
            raise RuntimeError("기존 점수 이식 실패")
    # 키 일치 검증: 저장된 점수 표의 날짜가 격자 날짜와 정확히 같아야 한다
    pk = f"{out}/exist_rows.pkl"
    if not os.path.exists(pk):
        raise RuntimeError("exist_rows.pkl 없음")
    D = pd.read_pickle(pk)
    gdates = [dates[i] for i in grids(len(dates))[20]]
    for v, df in D.items():
        if list(df.index) != gdates:
            raise RuntimeError(f"기존 점수 날짜 불일치({v})")
        if list(df.columns) != codes:
            raise RuntimeError(f"기존 점수 종목 불일치({v})")
    os.remove(f"{out}/grid_info.json")
    return {"variants": list(D.keys()), "repro_ok": os.path.exists(f"{out}/재현_결과.json")}


# ───────── 단일 지표 선별 ─────────
def unit_screen():
    from scipy.stats import norm
    out = out_dir("screen")
    eng = make_engine()
    rs = RS()
    reg = list_meta()
    ks_d, ks_v = study.phase_ks(eng, 20, "DEV"), study.phase_ks(eng, 20, "VAL")
    ks_dv = np.union1d(ks_d, ks_v)
    rows, rounds = [], []
    for m in reg:
        Sr = rs.get(m["indicator_id"], 20)
        for direction in ("high", "low"):
            T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks_dv, direction)
            Tl = T.drop(columns=["sel"], errors="ignore").copy()
            Tl["indicator_id"], Tl["direction"] = m["indicator_id"], direction
            rounds.append(Tl)
            res = {}
            for ph, ks in (("DEV", ks_d), ("VAL", ks_v)):
                res[ph] = stats_of(T[T["k"].isin(ks)], 20, 0.3, with_ci=False)
            rows.append({"indicator_id": m["indicator_id"], "direction": direction, "DEV": res["DEV"], "VAL": res["VAL"]})
    pd.concat(rounds, ignore_index=True).to_csv(f"{out}/03_실증연구_회차별결과_단일지표선별.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
    recs = []
    for r in rows:
        d, v = r["DEV"], r["VAL"]
        t = d.get("t_net")
        p = 2 * (1 - norm.cdf(abs(t))) if t is not None and np.isfinite(t) else np.nan
        recs.append({"indicator_id": r["indicator_id"], "direction": r["direction"], "dev_n": d.get("rounds", 0), "dev_net": d.get("excess_net"), "dev_t": t,
                     "dev_hit": d.get("hit"), "dev_p": p, "val_n": v.get("rounds", 0), "val_net": v.get("excess_net"), "val_t": v.get("t_net"),
                     "val_hit": v.get("hit"), "dev_cov": d.get("coverage_pct"), "dev_sel": d.get("sel_mean")})
    Z = pd.DataFrame(recs)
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
    Z.to_csv(f"{out}/단일지표_선별.csv", index=False, encoding="utf-8-sig")
    json.dump(reg, open(f"{out}/지표메타.json", "w", encoding="utf-8"), ensure_ascii=False)
    log("단일 지표 선별:", Z["verdict"].value_counts().to_dict(), "검정 수", len(Z))
    return {"tests": len(Z), "verdicts": Z["verdict"].value_counts().to_dict()}


# ───────── 복합·최종 표본외·민감도 ─────────
def composite_rows(rs, comps, h, Uh, strict=True):
    R = []
    for c in comps:
        A = rs.get(c, h).astype("float32")
        A = np.where(Uh, A, np.nan)
        R.append(pd.DataFrame(A).rank(axis=1, pct=True).to_numpy(dtype="float32"))
    A = np.stack(R, axis=0)
    cnt = np.isfinite(A).sum(axis=0)
    with np.errstate(all="ignore"):
        m = np.nanmean(A, axis=0)
    import math
    need = len(comps) if strict else max(1, math.ceil(len(comps) * 0.5))
    return np.where(cnt >= need, m, np.nan).astype("float32")


def build_models(eng, rs, Z, reg, exist_rows):
    byid = {m["indicator_id"]: m for m in reg}
    chosen = {}
    for dom, prefixes in (("가격", ("P01", "P02", "P04", "P10")), ("추세", ("P05", "P06")), ("수급", ("F_frg", "F_ins", "F_cobuy", "F_pens", "F_trust", "F_fin")),
                          ("실적", ("E_",)), ("가치", ("V_", "Q_")), ("업종", ("S_", "F_indflow"))):
        z = Z[(Z["direction"] == "high") & Z["indicator_id"].str.startswith(prefixes)].copy()
        z = z[z["val_net"] > 0]
        chosen[dom] = z.sort_values("dev_t", ascending=False)["indicator_id"].iloc[0] if len(z) else None
    default = {k: v for k, v in study.DOMAIN_DEFAULT.items() if v in byid}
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
    models = []
    names = {"base": "", "strict": " · 두 축 모두 필요", "exfin": " · 금융업 제외 유니버스", "noover": " · 서프라이즈 가산 없음"}
    for v in ("base", "strict", "exfin", "noover"):
        if exist_rows and v in exist_rows:
            models.append({"id": f"EXIST_{v}", "area": "기존 모형(복합안2)" + names[v], "type": "exist", "variant": v, "dir": "high", "hs": [20]})
    adopt = Z[Z["verdict"] == "채택 후보"][["indicator_id", "direction"]].values.tolist()
    for iid, d in adopt:
        models.append({"id": f"IND_{iid}_{d}", "area": byid[iid]["영역"], "type": "ind", "iid": iid, "dir": d, "hs": list(lib.HS)})
    for c in combos:
        models.append({"id": c["model_id"], "area": "복합", "type": "combo", "comps": c["comps"], "dir": "high", "hs": list(lib.HS)})
    models.append({"id": "BENCH_RANDOM_TOP", "area": "무작위 대조", "type": "random", "dir": "high", "hs": list(lib.HS)})
    return models, chosen, adopt, combos


def rows_for(mod, h, eng, rs, exist_rows):
    if mod["type"] == "exist":
        return exist_rows[mod["variant"]].to_numpy(dtype="float32") if h == 20 else None
    if mod["type"] == "ind":
        return rs.get(mod["iid"], h)
    if mod["type"] == "combo":
        return composite_rows(rs, mod["comps"], h, eng.U[eng.grid[h]])
    if mod["type"] == "random":
        return np.random.default_rng(11 + h).random((len(eng.grid[h]), eng.N)).astype("float32")


def load_exist_rows():
    p = f"{WORK}/out/exist/exist_rows.pkl"
    return pd.read_pickle(p) if os.path.exists(p) else None


def unit_final():
    out = out_dir("final")
    eng = make_engine()
    rs = RS()
    reg = list_meta()
    Z = pd.read_csv(f"{WORK}/out/screen/단일지표_선별.csv")
    ex = load_exist_rows()
    models, chosen, adopt, combos = build_models(eng, rs, Z, reg, ex)
    lock = {"채택 후보(단일)": adopt, "복합": [{k: c[k] for k in ("model_id", "comps")} for c in combos], "고정 대표": study.DOMAIN_DEFAULT,
            "DEV·VAL 최선": chosen, "모델": [m["id"] for m in models], "시각": lib.now_kst()}
    import hashlib
    lock["sha256"] = hashlib.sha256(json.dumps(lock, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    json.dump(lock, open(f"{out}/잠금_최종표본외전.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(models, open(f"{out}/models.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("잠금:", lock["sha256"][:12], "단일 채택 후보", len(adopt), "복합", len(combos), "모델", len(models))
    specs = [("pct", 0.1), ("n", 5), ("n", 10), ("n", 20), ("n", 50)]
    phases = ["DEV", "VAL", "FINAL", "RECENT", "ALL"]
    rows, rounds, sens = [], [], []
    mk = jload("market.json")
    mkser = pd.Series(mk).reindex(eng.codes)
    isfin = load_arr("isfin")
    univs = {"유동성 통과 + 금융업 제외": ~isfin[None, :].repeat(eng.n, 0),
             "대형(20일 평균 거래대금 50억원 이상)": (frame("VAL").rolling(20, min_periods=15).mean() >= 5e9).fillna(False).to_numpy()}
    for nm, key in (("코스피", "유가증권"), ("코스닥", "코스닥")):
        msk = mkser.astype(str).str.contains(key, na=False).to_numpy()
        if msk.any():
            univs[f"{nm}만"] = np.broadcast_to(msk[None, :], (eng.n, eng.N))
    C = frame("C").to_numpy()
    Rr = pd.DataFrame(C).pct_change(fill_method=None)
    mk60 = ((1 + Rr.where(eng.U).mean(axis=1).fillna(0)).rolling(60).apply(np.prod, raw=True) - 1)
    for mod in models:
        t0 = time.time()
        for h in mod["hs"]:
            Sr = rows_for(mod, h, eng, rs, ex)
            if Sr is None:
                continue
            for entry in ("open1", "close1"):
                for spec in specs:
                    for ph in phases:
                        ks = study.phase_ks(eng, h, ph)
                        if len(ks) == 0:
                            continue
                        T, st = study.evaluate(eng, Sr, h, entry, spec, ks, ph, mod["dir"], with_comp=(h == 20 and spec[0] == "pct" and entry == "open1"), with_ci=(spec[0] == "pct"))
                        rows.append(study.mk_row(mod["id"], mod["area"], ph, "유동성 통과 전체(기존 기준)", study.spec_txt(spec), h, entry, st, {k: v for k, v in st.items() if k.startswith("excess_net_c")}))
                        if h == 20 and entry == "open1" and ph == "ALL" and spec in (("pct", 0.1), ("n", 20)):
                            Tl = T.drop(columns=["sel"], errors="ignore").copy()
                            Tl["model_id"], Tl["선정"], Tl["표본 구분"], Tl["비용"] = mod["id"], study.spec_txt(spec), "ALL", 0.3
                            Tl["순초과"] = Tl["a"] - Tl["b"] - 0.3
                            Tl["보유일"], Tl["진입 방식"] = h, entry
                            Tl["구간"] = Tl["신호일"].map(lambda d: "DEV" if d < "2019-01-01" else ("VAL" if d < "2023-01-01" else "FINAL"))
                            rounds.append(Tl)
        # 민감도(주 설정: 상위 10%·20일·익일 시가)
        Sr = rows_for(mod, 20, eng, rs, ex)
        for un, mask in univs.items():
            Uo = eng.U & mask
            for ph in ("DEV", "VAL", "FINAL"):
                ks = study.phase_ks(eng, 20, ph)
                T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks, mod["dir"], Uover=Uo)
                bm = []
                Rm = eng.ret[(20, "open1")]
                for k in ks:
                    i = eng.grid[20][k]
                    r = Rm[k][Uo[i]]
                    bm.append(np.nanmean(r) if np.isfinite(r).any() else np.nan)
                T = T.copy()
                T["b"] = np.array(bm)
                sens.append(study.mk_row(mod["id"], mod["area"], ph, un, "상위 10%", 20, "open1", stats_of(T, 20, 0.3, with_ci=False)))
        for ph in ("DEV", "VAL", "FINAL"):
            ks = study.phase_ks(eng, 20, ph)
            T, st = study.evaluate(eng, Sr, 20, "open1", ("pct", 0.1), ks, ph, mod["dir"], gap_excl=True, with_ci=False)
            sens.append(study.mk_row(mod["id"], mod["area"], ph, "유동성 통과 전체 · 상한가 갭(≥+29%) 미체결 처리", "상위 10%", 20, "open1", st))
        ks = study.phase_ks(eng, 20, "ALL")
        T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks, mod["dir"])
        T["mk60"] = [mk60.iloc[eng.grid[20][k]] * 100 for k in T["k"]]
        for lab, m in (("상승장(시장 60일 +5% 초과)", T["mk60"] > 5), ("하락장(−5% 미만)", T["mk60"] < -5), ("횡보장(±5% 이내)", (T["mk60"] >= -5) & (T["mk60"] <= 5))):
            sens.append(study.mk_row(mod["id"], mod["area"], "ALL", f"시장 국면: {lab}", "상위 10%", 20, "open1", stats_of(T[m], 20, 0.3, with_ci=False)))
        log(f"모델 {mod['id']} {time.time() - t0:.0f}초")
    V = pd.concat([pd.DataFrame(rows), pd.DataFrame(sens)], ignore_index=True)
    V.to_csv(f"{out}/검증결과_원본.csv", index=False, encoding="utf-8-sig")
    if rounds:
        pd.concat(rounds, ignore_index=True).drop(columns=["k", "i"], errors="ignore").to_csv(f"{out}/회차별결과_원본.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
    # 겹침 보유 HAC: 5일 격자 신호 + 20일 보유(겹침 4배) → NW lag 4
    hrows = []
    n = eng.n
    g5 = eng.grid[5]
    pos5 = [k for k, i in enumerate(g5) if i + 21 < n]
    Ret = np.full((len(pos5), eng.N), np.nan)
    for q, k in enumerate(pos5):
        i = g5[k]
        with np.errstate(all="ignore"):
            r = (eng.C[i + 20] / eng.O[i + 1] - 1) * 100
        Ret[q] = np.where((eng.VOL[i + 1] > 0) & np.isfinite(r), r, np.nan)
    for mod in models:
        if 5 not in mod["hs"]:
            continue
        Sr = rows_for(mod, 5, eng, rs, ex)
        ex_ = {"DEV": [], "VAL": [], "FINAL": []}
        for q, k in enumerate(pos5):
            i = g5[k]
            d = eng.dates[i]
            ph = "DEV" if "2011-01-01" <= d <= "2018-12-31" else ("VAL" if "2019-01-01" <= d <= "2022-12-31" else ("FINAL" if d >= "2023-01-01" else None))
            if ph is None:
                continue
            s = Sr[k].astype(float)
            if mod["dir"] == "low":
                s = -s
            sel = Engine.pick(s, eng.U[i], ("pct", 0.1))
            if sel is None:
                continue
            r = Ret[q]
            a = np.nanmean(r[sel]) if np.isfinite(r[sel]).any() else np.nan
            b = np.nanmean(r[eng.U[i]]) if np.isfinite(r[eng.U[i]]).any() else np.nan
            ex_[ph].append(a - b - 0.3)
        for ph, v in ex_.items():
            v = np.array(v)
            hrows.append({"model_id": mod["id"], "표본 구분": ph, "겹침 관측수(5일 간격)": int(np.isfinite(v).sum()), "비용 후 초과 평균(%p)": float(np.nanmean(v)) if len(v) else np.nan, "NW t(lag=4)": lib.nw_t(v, 4)})
    pd.DataFrame(hrows).to_csv(f"{out}/겹침HAC.csv", index=False, encoding="utf-8-sig")
    # 선정 지표 간 순위상관
    ms = [m for m in models if m["type"] in ("ind", "combo")][:14]
    if len(ms) >= 2:
        mats = {m["id"]: rows_for(m, 20, eng, rs, ex) for m in ms}
        ids = list(mats)
        ks = study.phase_ks(eng, 20, "ALL")
        Cm = np.full((len(ids), len(ids)), np.nan)
        for a in range(len(ids)):
            for b in range(a, len(ids)):
                cs = []
                for k in ks[::3]:
                    x, y = mats[ids[a]][k], mats[ids[b]][k]
                    ok = np.isfinite(x) & np.isfinite(y) & eng.U[eng.grid[20][k]]
                    if ok.sum() > 50:
                        cs.append(pd.Series(x[ok]).corr(pd.Series(y[ok]), method="spearman"))
                Cm[a, b] = Cm[b, a] = np.nanmean(cs) if cs else np.nan
        pd.DataFrame(Cm, index=ids, columns=ids).to_csv(f"{out}/지표상관.csv", encoding="utf-8-sig")
    return {"models": len(models), "rows": len(V)}


# ───────── 가격대 ─────────
def unit_bands():
    out = out_dir("bands")
    eng = make_engine()
    rs = RS()
    ex = load_exist_rows()
    models = json.load(open(f"{WORK}/out/final/models.json", encoding="utf-8"))
    dates, codes = eng.dates, eng.codes
    W = {k: frame(k, dates, codes) for k in ("H", "L", "C")}
    C, H, L = W["C"], W["H"], W["L"]
    pc = C.shift(1)
    tr = pd.DataFrame(np.fmax(np.fmax((H - L).to_numpy(), (H - pc).abs().to_numpy()), (L - pc).abs().to_numpy()), index=C.index, columns=C.columns)
    W["ATR14"] = tr.rolling(14, min_periods=10).mean().astype("float32")
    A = pricebands.prepare(eng, W, {})
    del W
    cand = []
    for m in models:
        if m["id"] == "EXIST_base" or (m["type"] == "combo" and m["id"].endswith("DEV·VAL 최선")):
            cand.append(m)
    cand = cand[:3]
    out_rows = []
    for mod in cand:
        Sr = rows_for(mod, 20, eng, rs, ex)
        for ph in ("DEV", "VAL", "FINAL"):
            ks = study.phase_ks(eng, 20, ph)
            T = eng.run(Sr, 20, "open1", ("pct", 0.1), ks)
            sel = {int(r.k): r.sel for r in T.itertuples() if isinstance(r.sel, np.ndarray)}
            D = pricebands.run_bands(eng, A, sel, list(sel))
            for r in pricebands.aggregate(D, T):
                r.update({"선정 모델": mod["id"], "표본 구분": ph})
                out_rows.append(r)
        log(f"가격대 {mod['id']} 완료")
    pd.DataFrame(out_rows).to_csv(f"{out}/가격대_상세.csv", index=False, encoding="utf-8-sig")
    gate = []
    meta_ids = {m["indicator_id"] for m in list_meta()}
    if "V_ey_rel" in meta_ids and ex is not None and "base" in ex:
        Er = rs.get("V_ey_rel", 20)
        Sb = ex["base"].to_numpy(dtype="float32")
        R = eng.ret[(20, "open1")]
        for ph in ("DEV", "VAL", "FINAL"):
            ks = study.phase_ks(eng, 20, ph)
            T = eng.run(Sb, 20, "open1", ("pct", 0.1), ks)
            ch_, ex_, bb = [], [], []
            for r in T.itertuples():
                if not isinstance(r.sel, np.ndarray):
                    continue
                e = Er[r.k][r.sel]
                rr = R[r.k][r.sel]
                c1, c2 = rr[e > 0], rr[e <= 0]
                if np.isfinite(c1).sum() >= 3 and np.isfinite(c2).sum() >= 3:
                    ch_.append(np.nanmean(c1)); ex_.append(np.nanmean(c2)); bb.append(r.b)
            gate.append({"표본 구분": ph, "회차수": len(bb), "역사적으로 싼 쪽(ey_rel>0) 평균(%)": float(np.mean(ch_)) if bb else np.nan,
                         "나머지 평균(%)": float(np.mean(ex_)) if bb else np.nan, "비교군(%)": float(np.mean(bb)) if bb else np.nan})
    pd.DataFrame(gate).to_csv(f"{out}/가치게이트.csv", index=False, encoding="utf-8-sig")
    return {"bands_rows": len(out_rows)}


# ───────── 산출물 작성(이미 저장된 결과만 읽는다) ─────────
def read_csv_safe(path, **kw):
    """비어 있는 결과 파일(해당 단계 결과 0건)은 빈 표로 읽는다. 파일이 아예 없으면 None."""
    if not os.path.exists(path):
        return None
    try:
        return pd.read_csv(path, **kw)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def unit_outputs():
    out = out_dir("outputs")
    reg = json.load(open(f"{WORK}/out/screen/지표메타.json", encoding="utf-8"))
    for m in reg:
        m["_cov"] = m.get("cov", np.nan)
    S = {"screen": pd.read_csv(f"{WORK}/out/screen/단일지표_선별.csv")}
    S["V"] = pd.read_csv(f"{WORK}/out/final/검증결과_원본.csv")
    p = f"{WORK}/out/final/회차별결과_원본.csv.gz"
    if os.path.exists(p):
        S["rounds"] = pd.read_csv(p)
    S["screen_rounds"] = pd.read_csv(f"{WORK}/out/screen/03_실증연구_회차별결과_단일지표선별.csv.gz")
    for k, f in (("bands", "bands/가격대_상세.csv"), ("gate", "bands/가치게이트.csv"), ("hac", "final/겹침HAC.csv")):
        d_ = read_csv_safe(f"{WORK}/out/{f}")
        if d_ is not None:
            S[k] = d_
    d_ = read_csv_safe(f"{WORK}/out/final/지표상관.csv", index_col=0)
    if d_ is not None:
        S["corr"] = d_
    meta = {"commit": os.environ.get("LENS_COMMIT", "local"), "start": lib.now_kst()}
    study.write_outputs(S, None, reg, out, meta)
    return {"files": sorted(os.listdir(out))}
