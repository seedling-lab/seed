"""신규 후보 신호 F01~F19 검증 및 판정 보고서 생성."""

import re
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from seed.finfactors import fin_codes_from_index, fin_factors, load_fin_long, pit_wide
from seed.newfactors import new_factors
from seed.quant import (
    COST,
    H,
    LIQ,
    TOP,
    backtest,
    candidate_inputs,
    load_info,
    load_panel,
    stats,
)

try:
    from seed.newfactors import NAME_NEW
except ImportError:
    from seed.quant import NAME_NEW

try:
    from seed.finfactors import NAME_FIN
except ImportError:
    from seed.quant import NAME_FIN


FACTOR_CODES = [
    ("F01", "resmom"),
    ("F02", "indmom"),
    ("F03", "amihud"),
    ("F04", "max_ret"),
    ("F05", "abn_vol"),
    ("F06", "fip"),
    ("F07", "ind_adj_mom"),
    ("F08", "down_beta"),
    ("F09", "skew60"),
    ("F10", "overnight_mom"),
    ("F11", "vol_cv"),
    ("F12", "ind_leadlag"),
    ("F13", "seasonality"),
    ("F14", "gpa"),
    ("F15", "accruals"),
    ("F16", "asset_growth"),
    ("F17", "cfo_ev"),
    ("F18", "sue"),
    ("F19", "f_score"),
]

NEW_KEYS = [k for _, k in FACTOR_CODES[:13]]
FIN_KEYS = [k for _, k in FACTOR_CODES[13:]]
KEY_TO_CODE = {k: code for code, k in FACTOR_CODES}

# 같은 모멘텀 계열 (F01, F02, F06, F07, F10)
MOMENTUM_KEYS = ["resmom", "indmom", "fip", "ind_adj_mom", "overnight_mom"]

KNOWN_LIMITS = [
    "업종·상장주식수는 지금 시점 한 장짜리라 과거 변화는 반영하지 못합니다.",
    'F01, F08, F12, F13은 식에 "확인 필요"로 남긴 변형입니다.',
    "US 재무는 없어서 F14~F19는 KR만 검증합니다.",
]
KNOWN_LIMITS_RUN = []   # 실행마다 채우는 한계(금융업 제외 개수 등)


def _get_liq_bounds(market):
    """LIQ[market]에서 (최소 20일 평균 거래대금, 최소 주가) 추출."""
    if market not in LIQ:
        raise ValueError(f"지원하지 않는 시장 코드입니다: {market}")
    spec = LIQ[market]
    if isinstance(spec, dict):
        min_val = next(
            (spec[k] for k in ("value", "val", "min_val", "turnover") if k in spec),
            None,
        )
        min_price = next(
            (spec[k] for k in ("price", "close", "min_price") if k in spec),
            None,
        )
        if min_val is None or min_price is None:
            raise KeyError(
                f"LIQ[{market!r}] 딕셔너리 키 형식을 확인해 주세요: {list(spec.keys())}"
            )
        return float(min_val), float(min_price)
    min_val, min_price = spec
    return float(min_val), float(min_price)


def _make_universe_and_fwd(C, V, market):
    """factors()와 같은 방식으로 유동성 통과 마스크 U와 보유기간 H 선행수익률 fwd 생성."""
    min_val, min_price = _get_liq_bounds(market)
    # d일 이전(d 포함) 20거래일 평균 거래대금 및 d일 종가 기준 필터 (미래정보 없음)
    v20 = V.rolling(20, min_periods=15).mean()
    U = ((v20 >= min_val) & (C >= min_price)).fillna(False)
    # 평가 전용 실현 선행수익률 (신호 계산 입력에는 절대 사용하지 않음)
    fwd = (C.shift(-H) / C.where(C > 0) - 1.0).replace([np.inf, -np.inf], np.nan)
    return U, fwd


def _unpack_stats(res):
    """stats(x) 반환값(dict 또는 4-튜플)을 (n, mean, hit, t)로 통일."""
    if isinstance(res, dict):
        return (
            int(res.get("n", 0)),
            float(res.get("mean", np.nan)),
            float(res.get("hit", np.nan)),
            float(res.get("t", np.nan)),
        )
    n, mean, hit, t_val = res
    return int(n), float(mean), float(hit), float(t_val)


def _safe_stats(series):
    s = pd.Series(series).replace([np.inf, -np.inf], np.nan).dropna()
    if len(s) == 0:
        return 0, np.nan, np.nan, np.nan
    return _unpack_stats(stats(s))


def _judge(mean, t_val):
    """판정 기준: 평균>0 & t>3.0 -> 유력 / 평균>0 & 1.5<=t<=3.0 -> 참고 / 그 외 -> 탈락."""
    if not (np.isfinite(mean) and np.isfinite(t_val)):
        return "탈락"
    if mean > 0 and t_val > 3.0:
        return "유력"
    if mean > 0 and 1.5 <= t_val <= 3.0:
        return "참고"
    return "탈락"


def _stability(h1_mean, h2_mean):
    """전반부·후반부 평균의 부호가 다르면 '불안정'."""
    if not (np.isfinite(h1_mean) and np.isfinite(h2_mean)):
        return "-"
    if h1_mean * h2_mean < 0:
        return "불안정"
    return "안정"


def _fmt_signed_pct(val):
    if not np.isfinite(val):
        return "-"
    v = 0.0 if abs(val) < 1e-12 else val
    return f"{v:+.2f}%"


def _fmt_pct(val):
    if not np.isfinite(val):
        return "-"
    v = 0.0 if abs(val) < 1e-12 else val
    return f"{v:.1f}%"


def _fmt_signed_num(val, digits=2):
    if not np.isfinite(val):
        return "-"
    v = 0.0 if abs(val) < 1e-12 else val
    return f"{v:+.{digits}f}"


def _fmt_date(d):
    ts = pd.to_datetime(d, errors="coerce")
    return ts.strftime("%Y-%m-%d") if pd.notna(ts) else str(d)


def _momentum_rank_corr(f, U, rebal, keys, min_stocks=10):
    """리밸런스 일자별 유동성 통과 종목(U) 내 모멘텀 신호 간 교차단면 순위상관(Spearman)의 기간 평균."""
    corr = pd.DataFrame(np.nan, index=keys, columns=keys, dtype=float)
    rebal_idx = pd.Index(rebal)
    if len(rebal_idx) == 0:
        return corr

    if isinstance(U.index, pd.DatetimeIndex) and not isinstance(rebal_idx, pd.DatetimeIndex):
        rebal_idx = pd.to_datetime(rebal_idx)

    u_rebal = U.reindex(index=rebal_idx).fillna(False)
    sliced = {}
    for k in keys:
        if k in f and f[k] is not None:
            s = f[k].reindex(index=rebal_idx, columns=U.columns).replace([np.inf, -np.inf], np.nan)
            sliced[k] = s.where(u_rebal)

    for i, ka in enumerate(keys):
        if ka not in sliced:
            continue
        corr.loc[ka, ka] = 1.0
        sa = sliced[ka]
        for kb in keys[i + 1 :]:
            if kb not in sliced:
                continue
            sb = sliced[kb]
            both = sa.notna() & sb.notna()
            valid_dates = both.sum(axis=1) >= min_stocks
            if not valid_dates.any():
                continue
            # scipy 없이 공동 유효 표본의 평균순위 피어슨 상관(=정확한 Spearman 상관) 계산
            ra = sa.where(both).rank(axis=1, method="average")
            rb = sb.where(both).rank(axis=1, method="average")
            daily_rho = ra.corrwith(rb, axis=1).where(valid_dates)
            val = float(daily_rho.mean()) if daily_rho.notna().any() else np.nan
            corr.loc[ka, kb] = val
            corr.loc[kb, ka] = val

    return corr


def _build_markdown(market, summary_df, corr_df, name_map, rebal, base_stats, skipped_keys):
    lines = []
    lines.append(f"# 신규 후보 신호 검증 보고서 ({market})")
    lines.append("")

    # 1. 검증 개요 표
    rebal_idx = pd.Index(rebal)
    if len(rebal_idx) > 0:
        period_str = f"{_fmt_date(rebal_idx[0])} ~ {_fmt_date(rebal_idx[-1])}"
    else:
        period_str = "-"

    base_n, base_mean, base_hit, _ = base_stats
    n_strong = int((summary_df["verdict"] == "유력").sum())
    n_ref = int((summary_df["verdict"] == "참고").sum())
    n_drop = int((summary_df["verdict"] == "탈락").sum())
    n_skip = int((summary_df["verdict"] == "미계산").sum())
    n_unstable_pass = int(
        (summary_df["verdict"].isin(["유력", "참고"]) & (summary_df["stability"] == "불안정")).sum()
    )

    lines.append("## 1. 검증 개요")
    lines.append("")
    lines.append("| 항목 | 내용 |")
    lines.append("|---|---|")
    lines.append(f"| 시장 | {market} |")
    lines.append(f"| 검증 범위 | {'F01~F19 (가격·업종·재무)' if market == 'KR' else 'F01~F13 (가격·업종)'} |")
    lines.append(f"| 리밸런스 기간 | {period_str} ({len(rebal_idx)}회) |")
    lines.append(
        f"| 백테스트 조건 | 보유 {H}거래일 / 상위 {TOP * 100:.0f}% / 시장별 유동성 필터 / 비용 {COST:.1f}%는 판정에 반영하지 않음(복합 점수에서만 차감) |"
    )
    lines.append(
        f"| 전체 평균({H}일 수익) | {_fmt_signed_pct(base_mean)} (적중률 {_fmt_pct(base_hit)}, n={base_n}) |"
    )
    lines.append(
        f"| 판정 집계 | 유력 {n_strong} / 참고 {n_ref} / 탈락 {n_drop}"
        + (f" / 미계산 {n_skip}" if n_skip > 0 else "")
        + f" (유력·참고 중 불안정 {n_unstable_pass}) |"
    )
    lines.append("")

    # 2. 신호별 검증 결과 표
    lines.append("## 2. 신호별 초과수익 검증 결과")
    lines.append("")
    lines.append(
        "| 코드 | 신호명 | 기간수(n) | 평균(%) | 적중률(%) | t값 | 전반부 평균(%) | 후반부 평균(%) | 안정성 | 판정 |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---|---|")

    for _, row in summary_df.iterrows():
        if row["verdict"] == "미계산":
            lines.append(
                f"| {row['code']} | {row['name']} | - | - | - | - | - | - | - | 미계산 |"
            )
            continue
        lines.append(
            f"| {row['code']} | {row['name']} | {int(row['n'])} | "
            f"{_fmt_signed_pct(row['mean'])} | {_fmt_pct(row['hit'])} | "
            f"{_fmt_signed_num(row['t'])} | {_fmt_signed_pct(row['h1_mean'])} | "
            f"{_fmt_signed_pct(row['h2_mean'])} | {row['stability']} | {row['verdict']} |"
        )

    lines.append("")
    lines.append(
        "> 기준: 초과수익 = 상위 10% 평균 − 전체 평균(비용 차감 전, 기존 검증 방식과 같음). "
        "전반부·후반부는 각 신호의 유효 리밸런스 기간을 시간순 절반으로 분할했으며, 부호가 다르면 `불안정`으로 표기했습니다. "
        "판정은 `평균 > 0`이고 `t > 3.0`이면 `유력`, `평균 > 0`이고 `1.5 ≤ t ≤ 3.0`이면 `참고`, 그 외는 `탈락`입니다."
    )
    if skipped_keys:
        skip_labels = ", ".join(
            f"{KEY_TO_CODE.get(k, k)}({name_map.get(k, k)})" for k in skipped_keys
        )
        lines.append(f"> 미계산 신호(선택 입력 부재): {skip_labels}")
    lines.append("")

    # 3. 모멘텀 계열 신호 간 순위 상관 표
    lines.append("## 3. 모멘텀 계열 신호 간 순위 상관 (F01, F02, F06, F07, F10)")
    lines.append("")
    mom_codes = [KEY_TO_CODE[k] for k in MOMENTUM_KEYS]
    header = "| 신호 | " + " | ".join(mom_codes) + " |"
    sep = "|---|" + "|".join(["---:"] * len(mom_codes)) + "|"
    lines.append(header)
    lines.append(sep)
    for ka, ca in zip(MOMENTUM_KEYS, mom_codes):
        cells = []
        for kb in MOMENTUM_KEYS:
            val = corr_df.loc[ka, kb]
            if not np.isfinite(val):
                cells.append("-")
            elif ka == kb:
                cells.append("1.00")
            else:
                cells.append(_fmt_signed_num(val, digits=2))
        lines.append(f"| {ca} | " + " | ".join(cells) + " |")

    lines.append("")
    legend = " / ".join(f"{KEY_TO_CODE[k]}: {name_map.get(k, k)}" for k in MOMENTUM_KEYS)
    lines.append(
        f"> 리밸런스 일자별 유동성 통과 종목 내 교차단면 Spearman 순위 상관의 기간 평균 ({legend})."
    )
    lines.append("")

    # 4. 알려진 한계
    lines.append("## 4. 알려진 한계")
    lines.append("")
    for item in KNOWN_LIMITS + KNOWN_LIMITS_RUN:
        lines.append(f"- {item}")
    lines.append("")

    return "\n".join(lines)


def run(market, panel, info, fin_dir=None, out_md=None, idx=None):
    """신규 후보 신호(KR: F01~F19, US: F01~F13)를 검증하고 마크다운 판정 보고서를 생성."""
    KNOWN_LIMITS_RUN.clear()
    mkt = str(market).strip().upper()
    if mkt not in ("KR", "US"):
        raise ValueError(f"market은 'KR' 또는 'US'여야 합니다: {market}")

    df = load_panel(panel)
    info_df = load_info(info)
    C, V, R, O, IND, IDXR, MCAP, _diag = candidate_inputs(df, info_df)

    # 유동성 통과 마스크(U)와 보유기간 H 선행수익률(fwd)
    U, fwd = _make_universe_and_fwd(C, V, mkt)

    # 1) 공통 후보 F01~F13 계산 (d일 이전 자료만 사용)
    f = dict(new_factors(C, V, R, O, IND, IDXR))

    # 2) KR 전용 재무 후보 F14~F19 계산 (pit_wide로 분기 +45일, 결산기말 +90일 시차 반영)
    if mkt == "KR" and fin_dir is not None:
        fin_long = load_fin_long(fin_dir, C.columns)
        P = pit_wide(fin_long, C.index, lag_q=45, lag_y=90)
        fin_codes = fin_codes_from_index(idx)
        f.update(fin_factors(P, C, MCAP, IND, fin_codes))
        if IND is not None:
            n_fin = int(IND.reindex(C.columns).isin(fin_codes or set()).sum())
            KNOWN_LIMITS_RUN.append(f"금융업 제외(F14·F15·F17·F19): 금융 업종코드 {len(fin_codes or [])}개, 제외 종목 {n_fin}개"
                                    + ("" if fin_codes else " — 업종지수 파일이 없어 금융업이 빠지지 않았음"))

    # 3) 기존 backtest로 기간별 초과수익 산출
    if len(f) > 0:
        E, base, _pos = backtest(f, U, fwd)
        rebal = E.index                      # 리밸런스 날짜(backtest 의 세 번째 반환값은 위치 번호라 쓰지 않음)
    else:
        E = pd.DataFrame()
        base = pd.Series(dtype=float)
        rebal = pd.Index([])

    # 4) 신호별 통계, 전반부·후반부 안정성, 판정 집계
    name_map = {}
    name_map.update(NAME_NEW)
    name_map.update(NAME_FIN)
    # 이름표 앞의 'F01 ' 같은 번호는 코드 칸에 따로 나오므로 겹치지 않게 뗀다
    name_map = {k: re.sub(r"^F\d+\s+", "", v) for k, v in name_map.items()}

    expected_keys = list(NEW_KEYS) + (list(FIN_KEYS) if mkt == "KR" else [])
    extra_keys = [k for k in f.keys() if k not in expected_keys]
    ordered_keys = expected_keys + extra_keys

    rows = []
    skipped_keys = []
    for key in ordered_keys:
        code = KEY_TO_CODE.get(key, key)
        name = name_map.get(key, key)
        if key not in f or key not in E.columns:
            skipped_keys.append(key)
            rows.append(
                {
                    "code": code,
                    "key": key,
                    "name": name,
                    "n": 0,
                    "mean": np.nan,
                    "hit": np.nan,
                    "t": np.nan,
                    "h1_mean": np.nan,
                    "h2_mean": np.nan,
                    "stability": "-",
                    "verdict": "미계산",
                }
            )
            continue

        s = E[key].replace([np.inf, -np.inf], np.nan).dropna()
        n, mean, hit, t_val = _safe_stats(s)
        if len(s) >= 2:
            mid = len(s) // 2
            _, h1_mean, _, _ = _safe_stats(s.iloc[:mid])
            _, h2_mean, _, _ = _safe_stats(s.iloc[mid:])
        else:
            h1_mean, h2_mean = np.nan, np.nan

        rows.append(
            {
                "code": code,
                "key": key,
                "name": name,
                "n": n,
                "mean": mean,
                "hit": hit,
                "t": t_val,
                "h1_mean": h1_mean,
                "h2_mean": h2_mean,
                "stability": _stability(h1_mean, h2_mean),
                "verdict": _judge(mean, t_val),
            }
        )

    summary_df = pd.DataFrame(rows)
    base_stats = _safe_stats(base) if base is not None else (0, np.nan, np.nan, np.nan)

    # 5) 모멘텀 계열(F01, F02, F06, F07, F10) 신호 간 순위 상관 표
    corr_df = _momentum_rank_corr(f, U, rebal, MOMENTUM_KEYS)

    # 6) 마크다운 보고서 생성 및 저장
    md = _build_markdown(mkt, summary_df, corr_df, name_map, rebal, base_stats, skipped_keys)
    if out_md is not None:
        out_path = Path(out_md)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")

    return {
        "summary": summary_df,
        "corr": corr_df,
        "E": E,
        "base": base,
        "rebal": rebal,
        "markdown": md,
    }


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="신규 후보 신호(F01~F19) 검증 실행")
    parser.add_argument(
        "market",
        type=str.upper,
        choices=["KR", "US"],
        help="검증 시장 (KR 또는 US)",
    )
    parser.add_argument("--panel", required=True, help="패널 parquet 파일 경로")
    parser.add_argument("--info", required=True, help="종목정보 csv 파일 경로")
    parser.add_argument("--fin", dest="fin_dir", default=None, help="재무 CSV 폴더 경로 (KR 전용)")
    parser.add_argument("--out", dest="out_md", required=True, help="결과 마크다운 출력 경로")
    parser.add_argument("--idx", default=None, help="국내 업종지수 csv(금융 업종코드 찾기, KR 재무용)")
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_args(argv)
    run(
        market=args.market,
        panel=args.panel,
        info=args.info,
        fin_dir=args.fin_dir,
        out_md=args.out_md,
        idx=args.idx,
    )


if __name__ == "__main__":
    main()