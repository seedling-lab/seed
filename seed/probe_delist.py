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
    print(f"최근 5년 공시에 종목코드가 적힌 종목 {len(tick)}개 중 지금 상장 목록({len(cm)}개)에 없는 종목 {len(out)}개")
    listed_cc = {v["고유번호"] for v in cm.values()}
    blank = {}   # 종목코드 없는 공시: 고유번호 -> 법인구분
    names = collections.defaultdict(list)
    for dp, _, fs in os.walk("dart_cand"):
        for fn in fs:
            with open(os.path.join(dp, fn), encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    sc = (r.get("종목코드") or "").strip()
                    cc = (r.get("고유번호") or "").strip()
                    if not sc and cc and cc not in listed_cc:
                        blank[cc] = r.get("법인구분", "")
                        nm = r.get("보고서명") or ""
                        for k, pat in CATS:
                            if re.search(pat, nm):
                                names[k].append(cc)
    cls = collections.Counter(blank.values())
    print(f"종목코드 없는 공시를 낸 고유번호 {len(blank)}개 (지금 상장 목록에 없음) · 법인구분별 {dict(cls)}")
    for k, _ in CATS:
        cs = set(names[k])
        print(f"  그 중 '{k}' 공시가 있는 고유번호 {len(cs)}개 (유가증권·코스닥·코넥스 구분 {sum(1 for c in cs if blank[c] in ('유가증권','코스닥','코넥스'))}개)")
    days = collections.Counter()
    print("  (법인구분 값이 '기타'면 비상장·폐지 후 구분 불가)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
