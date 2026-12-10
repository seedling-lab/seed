"""KRX Open API 실호출 시험 — 승인 범위·과거 조회 범위·상장주식수/시총·상장폐지 종목·종목기본정보·지수.
공개 저장소 로그이므로 가격·종목명·키는 찍지 않고 상태·건수·항목 이름·날짜만 찍는다."""
import json, os, sys, time, urllib.request, urllib.error
from collections import Counter

BASE = "https://data-dbg.krx.co.kr/svc/apis/"
KEY = os.environ.get("KRX_API_KEY", "").strip()
CALLS = 0


def call(path, bas):
    global CALLS
    CALLS += 1
    time.sleep(0.3)
    for base in (BASE, BASE.replace("https", "http")):
        req = urllib.request.Request(f"{base}{path}?basDd={bas}", headers={"AUTH_KEY": KEY, "User-Agent": "seed"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                try:
                    return r.status, json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    return r.status, None
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", "replace")[:120]
            except Exception:
                body = ""
            return e.code, body.replace(KEY, "***")
        except Exception as e:
            last = f"{type(e).__name__}"
    return 0, last


def rows(js):
    if not isinstance(js, dict):
        return []
    for k, v in js.items():
        if isinstance(v, list):
            return v
    return []


def weekdays_back(n, start="20261209"):
    import datetime as dt
    d = dt.datetime.strptime(start, "%Y%m%d")
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d -= dt.timedelta(days=1)
    return out


def main():
    if not KEY:
        print("KRX_API_KEY 없음"); return 1
    if "early" in sys.argv:
        print("[이른 날짜 확인] 유가증권·코스닥 일별매매 행 수")
        for d in ["20261210", "20261208", "20080102", "20081201", "20090102", "20090601", "20091201", "20100104", "20080630", "20071228", "20070629"]:
            out = []
            for pth in ("sto/stk_bydd_trd", "sto/ksq_bydd_trd"):
                st, js = call(pth, d)
                out.append(f"상태{st} 행{len(rows(js)) if st == 200 else 0}")
            print(f"  {d}: " + " | ".join(out))
        print("호출", CALLS); return 0
    print("[1] 서비스별 이용 승인 확인 — 최근 거래일 호출 결과(상태·건수)")
    svc = {
        "유가증권 일별매매": "sto/stk_bydd_trd", "코스닥 일별매매": "sto/ksq_bydd_trd", "코넥스 일별매매": "sto/knx_bydd_trd",
        "신주인수권증권 일별매매": "sto/sw_bydd_trd", "신주인수권증서 일별매매": "sto/sr_bydd_trd",
        "유가증권 종목기본": "sto/stk_isu_base_info", "코스닥 종목기본": "sto/ksq_isu_base_info", "코넥스 종목기본": "sto/knx_isu_base_info",
        "KRX 지수": "idx/krx_dd_trd", "KOSPI 지수": "idx/kospi_dd_trd", "KOSDAQ 지수": "idx/kosdaq_dd_trd",
        "ETF 일별매매": "etp/etf_bydd_trd", "ETN 일별매매": "etp/etn_bydd_trd", "ELW 일별매매": "etp/elw_bydd_trd",
    }
    latest = {}
    for name, path in svc.items():
        res = None
        for d in weekdays_back(4):
            st, js = call(path, d)
            rr = rows(js) if st == 200 else []
            res = (st, d, len(rr), (js if st != 200 and isinstance(js, str) else ""))
            if st == 200 and rr:
                latest[path] = (d, rr); break
            if st in (401, 403, 404, 0):
                break
        print(f"  {name} · {path} · 상태 {res[0]} · 기준일 {res[1]} · 행 {res[2]} {res[3]}")
    if "sto/stk_bydd_trd" not in latest:
        print("일별매매 호출 실패 → 이후 시험 중단"); print("호출", CALLS); return 0

    d0, rr = latest["sto/stk_bydd_trd"]
    print(f"\n[2] 유가증권 일별매매 항목 이름(기준일 {d0}): {sorted(rr[0].keys())}")
    d1, rr1 = latest.get("sto/ksq_bydd_trd", ("", []))
    if rr1:
        print(f"    코스닥 항목 이름: {sorted(rr1[0].keys())}")
    def codes(rs):
        return {r.get("ISU_CD") for r in rs}
    cur = codes(rr) | codes(rr1)
    print(f"    현재 상장 행: 유가증권 {len(rr)} · 코스닥 {len(rr1)} (주식·ETF 등 포함 전 증권)")

    print("\n[3] 과거 조회 범위 — 날짜별 유가증권·코스닥 행 수, 상장주식수(LIST_SHRS)·시가총액(MKTCAP) 비어있지 않은 행 수")
    hist_codes = {}
    dates = ["20000104", "20050103", "20070102", "20100104", "20120102", "20150102", "20180102", "20200102", "20220103", "20240102"]
    for d in dates:
        out = []
        allc = set()
        for p in ("sto/stk_bydd_trd", "sto/ksq_bydd_trd"):
            st, js = call(p, d)
            r = rows(js) if st == 200 else []
            ls = sum(1 for x in r if str(x.get("LIST_SHRS", "")).replace(",", "").strip() not in ("", "0", "-"))
            mc = sum(1 for x in r if str(x.get("MKTCAP", "")).replace(",", "").strip() not in ("", "0", "-"))
            out.append(f"{p.split('/')[1][:3]} 상태{st} 행{len(r)} 주식수{ls} 시총{mc}")
            allc |= codes(r)
        hist_codes[d] = allc
        print(f"  {d}: " + " | ".join(out))

    print("\n[4] 상장폐지 종목 확인 — 과거 날짜에 있던 종목코드 중 오늘 파일에 없는 비율(코드 변경 포함)")
    for d, cs in hist_codes.items():
        if cs:
            gone = len(cs - cur)
            print(f"  {d}: 종목 {len(cs)} · 오늘 없음 {gone} ({gone*100//len(cs)}%)")

    print("\n[5] 상장주식수 변동 확인 — 표본 코드 6개의 날짜별 서로 다른 값 수(값은 찍지 않음)")
    sample = sorted(cur & hist_codes.get("20150102", set()))[:: max(1, len(cur & hist_codes.get("20150102", set())) // 6)][:6]
    series = {c: [] for c in sample}
    for d in ["20150102", "20180102", "20200102", "20220103", "20240102"] + [d0]:
        for p in ("sto/stk_bydd_trd", "sto/ksq_bydd_trd"):
            st, js = call(p, d)
            for x in (rows(js) if st == 200 else []):
                if x.get("ISU_CD") in series:
                    series[x["ISU_CD"]].append(x.get("LIST_SHRS"))
    print("  표본별 서로 다른 값 수:", [len(set(v)) for v in series.values()], "· 날짜 수:", [len(v) for v in series.values()])

    print("\n[6] 종목기본정보 — 과거 기준일 조회가 되는지, 항목 이름, 폐지일 항목 유무")
    for p in ("sto/stk_isu_base_info", "sto/ksq_isu_base_info"):
        for d in ("20150102", "20200102", d0):
            st, js = call(p, d)
            r = rows(js) if st == 200 else []
            print(f"  {p.split('/')[1][:3]} {d}: 상태 {st} 행 {len(r)}" + (f" · 항목 {sorted(r[0].keys())}" if r and d == d0 else ""))
    # 상장폐지일 항목 이름 추정
    for p in ("sto/stk_isu_base_info",):
        st, js = call(p, d0)
        r = rows(js) if st == 200 else []
        if r:
            ks = [k for k in r[0] if "DD" in k or "DT" in k]
            print("  날짜 계열 항목:", ks)
            print("  상장일 비어있지 않은 행:", sum(1 for x in r if x.get("LIST_DD")))

    print("\n[7] 지수 — 과거 조회·계열 수")
    for p in ("idx/kospi_dd_trd", "idx/kosdaq_dd_trd", "idx/krx_dd_trd"):
        for d in ("20000104", "20100104", "20200102", d0):
            st, js = call(p, d)
            r = rows(js) if st == 200 else []
            print(f"  {p.split('/')[1]} {d}: 상태 {st} 행 {len(r)}" + (f" · 항목 {sorted(r[0].keys())}" if r and d == d0 else ""))

    print("\n[8] 공매도·대차·의무보유 — KRX Open API 31개 목록에 전용 서비스 없음(목록 확인). 호출 시험은 목록에 없어 하지 않음")
    print("호출", CALLS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
