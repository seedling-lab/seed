"""FR2 입력 점검(개수·열 이름만 출력). 손으로만 실행."""
import json, os, subprocess, glob
import pandas as pd

SRC = "seed:seed자료"
def sh(a):
    return subprocess.run(a, capture_output=True, text=True, check=True).stdout

os.makedirs("probe", exist_ok=True)
# 공시 코드 vs 일봉 코드
os.makedirs("probe/rel", exist_ok=True)
sh(["rclone", "copy", f"{SRC}/07_공시/KR", "probe/rel", "--transfers", "16"])
bars = json.loads(sh(["rclone", "lsjson", "--files-only", f"{SRC}/02_일봉/KR"]))
bc = {os.path.basename(x["Path"])[:-4].split("_")[0] for x in bars}
rc = {}
for p in glob.glob("probe/rel/*/*.csv"):
    try:
        d = pd.read_csv(p, encoding="utf-8-sig", dtype=str, usecols=["접수일자", "종목코드", "보고서명"])
    except Exception:
        continue
    d = d[d["종목코드"].notna() & d["보고서명"].str.contains("사업보고서|반기보고서|분기보고서", na=False)]
    for c, g in d.groupby(d["종목코드"].str.strip().str.zfill(6)):
        a = rc.setdefault(c, [g["접수일자"].min(), g["접수일자"].max()])
        a[0] = min(a[0], g["접수일자"].min()); a[1] = max(a[1], g["접수일자"].max())
print("정기보고서 제출 코드", len(rc), "일봉 파일에 없는 코드", len(set(rc) - bc))
gone = {c: v for c, v in rc.items() if c not in bc}
ends = pd.Series([v[1][:4] for v in gone.values()]).value_counts().sort_index().to_dict()
print("일봉에 없는 제출 코드의 마지막 제출 연도 분포", ends)
last = pd.Series([v[1] for c, v in rc.items() if c in bc])
print("일봉 있는 제출 코드 중 마지막 제출이 2025-12 이전", int((last < "2025-12-01").sum()), "전체", len(last))
