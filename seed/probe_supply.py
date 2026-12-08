"""요청서 검증용: 드라이브에 저장된 자료의 실제 모습을 모아서 센다(읽기만). 값은 찍지 않고 개수·열 이름·기간·비율만 찍는다.
실행: python3 -m seed.probe_supply   (rclone 설정과 DART_API_KEY 필요)
"""
import collections
import csv
import glob
import io
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request

R = "seed:seed자료"
T = "seed:리서치자료"
KEY = os.environ.get("DART_API_KEY", "").strip()


def sh(args, check=False):
    r = subprocess.run(args, capture_output=True)
    return r.stdout.decode("utf-8", "replace")


def lsf(path, *flags):
    return [x for x in sh(["rclone", "lsf", path, *flags]).split("\n") if x.strip()]


def head(path, n=200000):
    return sh(["rclone", "cat", path, "--count", str(n)])


def peek_csv(path, label):
    txt = head(path, 3_000_000)
    rows = list(csv.reader(io.StringIO(txt.lstrip("﻿"))))
    if not rows:
        print(f"[{label}] 빈 파일"); return
    h, body = rows[0], rows[1:]
    print(f"[{label}] 행 {len(body)} 열 {len(h)} | 열: {','.join(h[:40])}")


def a_daily():
    names = lsf(f"{R}/02_일봉/KR")
    print(f"A. 02_일봉/KR 파일 {len(names)}개, 예 {names[:2]}")
    if names:
        txt = head(f"{R}/02_일봉/KR/{names[0]}", 3_000_000)
        rows = list(csv.reader(io.StringIO(txt.lstrip("﻿"))))
        h = rows[0]
        print("A. 열:", ",".join(h))
        dc = next((i for i, c in enumerate(h) if "일자" in c or "날짜" in c), 0)
        ds = sorted(r[dc] for r in rows[1:] if len(r) > dc and r[dc])
        print("A. 기간", ds[0] if ds else "-", "~", ds[-1] if ds else "-", "행", len(rows) - 1)
    codes = {re.match(r"(\w+?)[_.]", n).group(1) for n in names if re.match(r"(\w+?)[_.]", n)}
    return codes


def b_market():
    files = lsf(f"{R}/05_시장", "-R", "--files-only")
    kinds = collections.Counter()
    sample = {}
    for f in files:
        d = f.rsplit("/", 1)[0] if "/" in f else ""
        base = f.rsplit("/", 1)[-1]
        k = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", base)
        key = f"{d.split('/')[0]}/{k}"
        kinds[key] += 1
        sample.setdefault(key, f)
    print("B. 05_시장 종류별 파일 수:")
    for k, n in sorted(kinds.items()):
        print(f"   {k} | {n}개")
    for k in sorted(sample)[:40]:
        peek_csv(f"{R}/05_시장/{sample[k]}", "B " + k)


def c_inv_end():
    names = lsf(f"{R}/03_투자자·프로그램/KR")
    last = collections.Counter()
    step = max(1, len(names) // 40)
    for n in names[::step][:40]:
        rows = list(csv.reader(io.StringIO(head(f"{R}/03_투자자·프로그램/KR/{n}", 100_000_000).lstrip("﻿"))))
        if len(rows) < 2: last["빈"] += 1; continue
        h = rows[0]
        dc = h.index("일자") if "일자" in h else 1
        ds = [r[dc] for r in rows[1:] if len(r) > dc and r[dc]]
        last[max(ds) if ds else "-"] += 1
    print(f"C. 투자자 파일 {len(names)}개 중 표본 40개의 마지막 날짜 분포:", sorted(last.items())[-8:])


def d_disclosure():
    kws = ["사업보고서", "반기보고서", "분기보고서", "단일판매", "공급계약", "잠정", "소송", "전환사채", "신주인수권", "교환사채",
           "유상증자", "무상증자", "감자", "자기주식", "합병", "분할", "영업양수", "영업양도", "유형자산", "타법인", "최대주주",
           "대량보유", "임원ㆍ주요주주", "상장폐지", "관리종목", "회사명", "상호", "감사보고서", "투자판단관련", "연구개발", "시설투자", "신규시설"]
    yrs = ["2021", "2022", "2023", "2024", "2025", "2026"]
    cnt = {y: collections.Counter() for y in yrs}
    codes = {y: set() for y in yrs}
    tot = collections.Counter()
    os.makedirs("pub", exist_ok=True)
    for y in yrs:
        sh(["rclone", "copy", f"{R}/07_공시/KR/{y}", f"pub/{y}", "--transfers", "8"])
        for fn in glob.glob(f"pub/{y}/*.csv"):
            for r in csv.DictReader(open(fn, encoding="utf-8-sig")):
                nm = r.get("보고서명", "")
                tot[y] += 1
                if r.get("종목코드"): codes[y].add(r["종목코드"])
                for k in kws:
                    if k in nm: cnt[y][k] += 1
    print("D. 07_공시/KR 연도별 총 공시 수·종목 수:", {y: (tot[y], len(codes[y])) for y in yrs})
    for k in kws:
        print(f"D. 보고서명에 '{k}' 포함:", {y: cnt[y][k] for y in yrs})
    # 정기보고서 단위 용량 추정: 최근 사업보고서 5건 원문 크기
    return codes


def dart_get(path, **p):
    q = urllib.parse.urlencode(dict(p, crtfc_key=KEY))
    with urllib.request.urlopen("https://opendart.fss.or.kr/api/" + path + "?" + q, timeout=60) as r:
        return r.read()


def d2_doc_sizes():
    rows = []
    for fn in glob.glob("pub/2025/*.csv")[:200]:
        for r in csv.DictReader(open(fn, encoding="utf-8-sig")):
            if r.get("보고서명", "").startswith("사업보고서") and r.get("종목코드") and "정정" not in r["보고서명"]:
                rows.append(r)
    import random
    random.seed(7)
    pick = random.sample(rows, min(12, len(rows)))
    sizes = []
    for r in pick:
        try:
            b = dart_get("document.xml", rcept_no=r["접수번호"])
            sizes.append(len(b))
        except Exception:
            pass
    if sizes:
        print(f"D2. 사업보고서 원문(zip) 표본 {len(sizes)}건: 평균 {sum(sizes)//len(sizes)//1024}KB, 최소 {min(sizes)//1024}KB, 최대 {max(sizes)//1024}KB")


def e_fin_units():
    print("E. 메리츠 재무 vs DART 단위·예상치 점검")
    cmap = {}
    z = dart_get("corpCode.xml")
    import zipfile
    import xml.etree.ElementTree as ET
    root = ET.fromstring(zipfile.ZipFile(io.BytesIO(z)).read("CORPCODE.xml"))
    for x in root.findall("list"):
        sc = (x.findtext("stock_code") or "").strip()
        if sc: cmap[sc] = x.findtext("corp_code")
    names = lsf(f"{R}/04_재무/KR")
    byc = {n.split("_")[0]: n for n in names}
    kinds = collections.Counter(); zero = collections.Counter()
    for code in ("005930", "037440", "086520", "035420", "000660"):
        fn = byc.get(code)
        if not fn: print("   파일 없음", code); continue
        rows = list(csv.DictReader(io.StringIO(head(f"{R}/04_재무/KR/{fn}", 5_000_000).lstrip("﻿"))))
        if code == "005930":
            print("   구분 값:", sorted({r["구분"] for r in rows}), "| 예상치 구분 값:", sorted({r["예상치 구분"] for r in rows}))
            ym = sorted({r["재무 연월"] for r in rows})
            print("   재무 연월 범위:", ym[0], "~", ym[-1], "개수", len(ym))
        for r in rows:
            kinds[(r["구분"], r["예상치 구분"])] += 1
        # DART 2024 연결 매출액·영업이익
        try:
            d = json.loads(dart_get("fnlttSinglAcnt.json", corp_code=cmap[code], bsns_year="2024", reprt_code="11011"))
            def amt(nm):
                for x in d.get("list", []):
                    if x["fs_div"] == "CFS" and x["account_nm"] == nm:
                        return float(x["thstrm_amount"].replace(",", ""))
            sales, op = amt("매출액"), amt("영업이익")
            m = [r for r in rows if r["재무 연월"].startswith("2024") and r["재무 연월"].endswith("12") and r["구분"].startswith("연")]
            for r in m[:3]:
                def num(k):
                    try: return float(r[k].replace(",", ""))
                    except Exception: return None
                ms, mo = num("매출액"), num("영업이익")
                print(f"   {code} 2024연간 행 예상치구분={r['예상치 구분']} | 메리츠/DART 매출액 비율 {ms/sales if (ms and sales) else None} | 영업이익 비율 {mo/op if (mo and op) else None}")
        except Exception as e:
            print("   DART 비교 실패", code, type(e).__name__)
    print("   (구분, 예상치 구분)별 행 수(5개 종목 합):", dict(kinds))
    # 예상치 행에서 영업이익이 0/빈칸/값인 비율 (표본 종목 파일 60개)
    st = collections.Counter()
    for n in names[:: max(1, len(names)//60)][:60]:
        rows = list(csv.DictReader(io.StringIO(head(f"{R}/04_재무/KR/{n}", 5_000_000).lstrip("﻿"))))
        for r in rows:
            v = (r.get("영업이익") or "").strip()
            kind = "빈칸" if v == "" else ("0" if v in ("0", "0.0") else "값")
            st[(r["예상치 구분"], kind)] += 1
    print("   영업이익 칸 상태(예상치 구분별, 표본 60개 종목):", dict(st))


def f_telegram():
    files = lsf(T + "/증권사_텔레그램", "-R", "--files-only")
    ext = collections.Counter()
    per = collections.defaultdict(collections.Counter)
    for f in files:
        ch = f.split("/")[0]
        e = os.path.splitext(f)[1].lower() or "(없음)"
        ext[e] += 1; per[ch][e] += 1
    print("F. 텔레그램 확장자별 파일 수:", dict(ext))
    print("F. 채널 수:", len(per))
    for ch, c in sorted(per.items(), key=lambda x: -sum(x[1].values())):
        print(f"   {ch} | {dict(c)}")


def g_delisted(daily_codes):
    state = lsf(f"{R}/01_그날상태/KR/2026")
    last = sorted(x for x in state if x.endswith("_국내_상태.csv"))[-1]
    rows = list(csv.DictReader(io.StringIO(head(f"{R}/01_그날상태/KR/2026/{last}", 50_000_000).lstrip("﻿"))))
    cur = {r["종목코드"] for r in rows}
    print(f"G. 일봉 종목 {len(daily_codes)}개 중 오늘 상태 파일에 없는 종목(상장폐지 등) {len(daily_codes - cur)}개; 오늘 상태 {len(cur)}개 중 일봉 없는 종목 {len(cur - daily_codes)}개")
    if daily_codes - cur:
        print("   예(앞 5개 코드):", sorted(daily_codes - cur)[:5])


def main():
    if not KEY:
        print("DART_API_KEY 없음"); return 1
    for fn in (b_market, c_inv_end):
        try: fn()
        except Exception as e: print(fn.__name__, "실패", type(e).__name__, e)
    codes = set()
    try: codes = a_daily()
    except Exception as e: print("a 실패", type(e).__name__, e)
    try: g_delisted(codes)
    except Exception as e: print("g 실패", type(e).__name__, e)
    for fn in (d_disclosure, d2_doc_sizes, e_fin_units, f_telegram):
        try: fn()
        except Exception as e: print(fn.__name__, "실패", type(e).__name__, e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
