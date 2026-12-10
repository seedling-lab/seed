"""FR2 결과 요약 출력(통계량만). 체크포인트 ckpt_fr2 의 단위 산출물을 읽어 표로 찍는다."""
import os
import sys

import pandas as pd

sys.path.insert(0, os.getcwd())
from research.lens_fr import ckpt  # noqa: E402

ckpt.REMOTE_ROOT = "seed:리서치자료/LENS_FR/ckpt_fr2"
pd.set_option("display.width", 250, "display.max_rows", 2000, "display.max_columns", 50)
for u in ("fr2_cmp", "fr2_px"):
    ckpt.restore(u, f"w/{u}")
V = pd.read_csv("w/fr2_cmp/공통비교.csv")
print("FR2요약 열:", list(V.columns))
S = V[V["단계"].astype(str).str.startswith("S")].copy()
S["st"] = S["단계"].str[:2]
S["ph"] = S["표본 구분"]
cols = ["model_id", "ph", "회차수", "체결률(%)", "미체결 비중(%)", "비용 후 초과(%p)", "승률(%)", "t", "95%CI 하단", "95%CI 상단"]
f = lambda d, c: d[c].round(3)
for st in ("S0", "S1", "S2", "S3", "S4"):
    d = S[(S["st"] == st) & ((S["청산 결측 경계"].astype(str).str.startswith("낙관")) | (S["청산 결측 경계"].astype(str) == "해당 없음")) & (S["비용(왕복 %)"] == 0.3)]
    print(f"FR2요약 === {st} {d['단계'].iloc[0] if len(d) else ''}")
    c = [x for x in cols if x in d.columns]
    print(d[c].round(3).to_string(index=False))
d = S[S["st"] == "S0"]
if "03 대비 차이(%p)" in d:
    print("FR2요약 S0 vs 03 비교:", d[["model_id", "ph", "회차수", "03 회차수", "비용 후 초과(%p)", "03 비용 후 초과(%p)", "03 대비 차이(%p)"]].round(4).to_string(index=False))
d = S[(S["st"] == "S4")]
print("FR2요약 === S4 비용·경계 민감도(초과 %p)")
print(d.pivot_table(index=["model_id", "ph"], columns=["청산 결측 경계", "비용(왕복 %)"], values="비용 후 초과(%p)").round(3).to_string())
x = d[d["청산 결측 경계"].astype(str).str.startswith("낙관") & (d["비용(왕복 %)"] == 0.3)]
print("FR2요약 S4 위험·청산결측:", x[["model_id", "ph", "회차 표준편차(%p)", "연환산 변동성(%)", "최대낙폭(전략 복리, %)", "최악 회차 초과(%p)", "청산결측 종목수(재개 후 청산)", "청산결측 종목수(재개 없음)", "비용 후 초과(비교군도 같은 비용, %p)", "신호시점 지표 결측 제외(평균 종목수)", "NW t(lag2)"]].round(3).to_string(index=False))
E = V[V["단계"].astype(str).str.startswith("E ")]
print("FR2요약 === 국면")
print(E[["model_id", "표본 구분", "유니버스", "회차수", "비용 후 초과(%p)", "승률(%)"]].round(3).to_string(index=False))
for k in ("C ", "A "):
    Z = V[V["단계"].astype(str).str.startswith(k)]
    print(f"FR2요약 === {k}")
    print(Z[["단계", "model_id", "표본 구분", "회차수", "체결률(%)", "비용 후 초과(%p)", "승률(%)", "t"] + (["비고"] if "비고" in Z else [])].round(3).to_string(index=False))
R = V[V["단계"].astype(str).str.startswith("참고")]
print("FR2요약 === 5일 HAC 참고")
print(R.dropna(axis=1, how="all").head(40).round(3).to_string(index=False))
import json
print("FR2요약 요약.json:", open("w/fr2_cmp/요약.json", encoding="utf-8").read())
P = pd.read_csv("w/fr2_px/가격대비교.csv")
print("FR2요약 === 가격대")
print(P.drop(columns=["방식 설명"], errors="ignore").round(3).to_string(index=False))
