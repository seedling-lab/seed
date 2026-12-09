"""상장폐지 종목 점검(읽기만, DART 호출 1건): 최근 5년 공시에 나온 종목 중 지금 상장 목록에 없는 종목이 몇 개인지,
그 종목의 일봉이 우리 자료에 남아 있는지, 폐지 관련 공시 제목이 있는지. 로그에는 건수만.
실행: python3 -m seed.probe_delist
"""
import collections
import csv
import io
import os
import re
import sys

from seed.dart_data import Api, fetch_corpcodes, scan_disclosures, KST
from seed.probe_supply import R, lsf
from datetime import datetime

CATS = [("상장폐지결정·사유발생", r"상장폐지(결정|사유|실질심사|예정|확정)|상장폐지\s*사유"), ("관리종목 지정", r"관리종목"),
        ("상장적격성 실질심사", r"적격성\s*실질심사|실질심사"), ("매매거래정지", r"매매거래정지"),
        ("합병·분할로 소멸", r"합병|분할"), ("자진 상장폐지·공개매수", r"자진상장폐지|공개매수"), ("파산·회생", r"파산|회생")]


def main():
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=5)
    cm = fetch_corpcodes(api)
    today_d = datetime.now(KST).date()
    cand, tick = scan_disclosures("seed:seed자료", today_d)
    out = sorted(c for c in tick if c not in cm)
    print(f"최근 5년 공시에 나온 종목 {len(tick)}개 중 지금 상장 목록(DART 고유번호 기준 {len(cm)}개)에 없는 종목 {len(out)}개")
    cls = collections.Counter(tick[c][2] for c in out)
    print("  법인구분별:", dict(cls))
    daily = {n.split("_")[0] for n in lsf(f"{R}/02_일봉/KR")}
    have = [c for c in out if c in daily]
    print(f"  그 중 우리 일봉 파일이 있는 종목 {len(have)}개 · 없는 종목 {len(out) - len(have)}개")
    # 폐지 관련 공시 제목
    cat_codes = {k: set() for k, _ in CATS}
    for dp, _, fs in os.walk("dart_cand"):
        for fn in fs:
            with open(os.path.join(dp, fn), encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    sc = (r.get("종목코드") or "").strip()
                    if sc in out:
                        nm = r.get("보고서명") or ""
                        for k, pat in CATS:
                            if re.search(pat, nm):
                                cat_codes[k].add(sc)
    for k, v in cat_codes.items():
        print(f"  폐지·변경 종목 중 '{k}' 공시가 있는 종목 {len(v)}개")
    last = collections.Counter(tick[c][3][:4] for c in out)
    print("  마지막 공시 연도 분포:", dict(sorted(last.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
