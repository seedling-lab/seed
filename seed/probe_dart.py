"""DART 공식 API 호출 시험(읽기만) — 요청서 항목이 실제로 받아지는지·과거 몇 년까지·응답 크기를 본다.
로그에는 상태·건수·열 이름만 찍는다(키는 찍지 않음). 실행: python3 -m seed.probe_dart
"""
import io
import json
import os
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

BASE = "https://opendart.fss.or.kr/api/"
KEY = os.environ.get("DART_API_KEY", "").strip()
GAP = 0.25
_last = [0.0]
calls = [0]


def get(path, **params):
    wait = _last[0] + GAP - time.time()
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    calls[0] += 1
    q = urllib.parse.urlencode(dict(params, crtfc_key=KEY))
    try:
        with urllib.request.urlopen(BASE + path + "?" + q, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except OSError as e:
        return 0, str(type(e).__name__).encode()


def js(path, **params):
    st, b = get(path, **params)
    if st != 200:
        return {"http": st}, len(b)
    try:
        return json.loads(b.decode("utf-8")), len(b)
    except ValueError:
        return {"http": st, "notjson": True}, len(b)


def show(label, path, **params):
    d, n = js(path, **params)
    if "http" in d:
        print(f"{label} | {path} | HTTP {d['http']}{' 비JSON' if d.get('notjson') else ''}")
        return d
    rows = d.get("list") or []
    keys = ",".join(list(rows[0].keys())[:14]) if rows else ""
    print(f"{label} | {path} | status {d.get('status')} {str(d.get('message',''))[:30]} | 행 {len(rows)} | {n}B | {keys}")
    return d


def main():
    if not KEY:
        print("DART_API_KEY 없음")
        return 1
    # 1) 기업 고유번호 전체 목록
    st, b = get("corpCode.xml")
    corps = {}
    if st == 200:
        z = zipfile.ZipFile(io.BytesIO(b))
        root = ET.fromstring(z.read(z.namelist()[0]))
        allc = root.findall("list")
        listed = 0
        for x in allc:
            code = (x.findtext("stock_code") or "").strip()
            if code:
                listed += 1
                corps[code] = x.findtext("corp_code")
        print(f"corpCode.xml | HTTP {st} | zip {len(b)}B | 전체 {len(allc)}개 | 종목코드 있는 상장사 {listed}개 | 항목 {[c.tag for c in allc[0]]}")
    else:
        print(f"corpCode.xml | HTTP {st}")
        return 1
    S, H, E = corps.get("005930"), corps.get("037440"), corps.get("086520")
    print("표본 회사 코드 확인", bool(S), bool(H), bool(E))

    # 2) 기업개황·변경이력
    show("기업개황", "company.json", corp_code=S)
    # 3) 공시 목록: 단일판매공급계약·잠정실적 등 사건 공시 건수(최근 1년, 거래소공시 I)
    d, _ = js("list.json", corp_code=S, bgn_de="20251201", end_de="20261209", pblntf_ty="I", page_count=100)
    names = [r.get("report_nm", "") for r in (d.get("list") or [])]
    print(f"거래소공시 list.json | 삼성전자 1년 {d.get('total_count')}건 | 단일판매 {sum('단일판매' in n for n in names)} | 잠정실적 {sum('잠정' in n for n in names)} | 소송 {sum('소송' in n for n in names)}")
    for ty, nm in (("A", "정기공시"), ("B", "주요사항보고"), ("D", "지분공시"), ("I", "거래소공시")):
        dd, _ = js("list.json", bgn_de="20251201", end_de="20261209", pblntf_ty=ty, page_count=1)
        print(f"전체 {nm}({ty}) 최근 1년 {dd.get('total_count')}건")
    # 4) 사업보고서 원문(document.xml) 크기
    d, _ = js("list.json", corp_code=S, bgn_de="20250101", end_de="20261209", pblntf_detail_ty="A001", page_count=5)
    rc = (d.get("list") or [{}])[0].get("rcept_no")
    print("사업보고서 접수번호 확보", bool(rc), (d.get("list") or [{}])[0].get("report_nm"))
    if rc:
        st, b = get("document.xml", rcept_no=rc)
        ok = st == 200 and b[:2] == b"PK"
        print(f"document.xml 원문 | HTTP {st} | zip {ok} | {len(b)}B", (zipfile.ZipFile(io.BytesIO(b)).namelist()[:3] if ok else b[:120]))
    # 5) 정기보고서 주요정보 (회사×연도)
    ds2 = ["irdsSttus", "alotMatter", "tesstkAcqsDspsSttus", "hyslrSttus", "hyslrChgSttus", "mrhlSttus", "exctvSttus",
           "stockTotqySttus", "otrCprInvstmntSttus", "cprndNrdmpBlce", "srtpdPsndbtNrdmpBlce", "entrprsBilScritsNrdmpBlce",
           "pssrpCptalUseDtls", "prvsrpCptalUseDtls", "accnutAdtorNmNdAdtOpinion", "empSttus", "outcmpnyDrctrNdChangeSttus",
           "adtServcCnclsSttus", "unrstExctvMendngSttus", "drctrAdtAllMendngSttus"]
    for p in ds2:
        show("정기 2024", p + ".json", corp_code=S, bsns_year="2024", reprt_code="11011")
    for yr in ("2015", "2019", "2021"):
        for p in ("hyslrSttus", "stockTotqySttus", "tesstkAcqsDspsSttus", "mrhlSttus"):
            show(f"정기 {yr}", p + ".json", corp_code=S, bsns_year=yr, reprt_code="11011")
    # 소형주 표본(희림) — 공모·사모자금, 전환사채 잔액 등 소규모 회사에서 응답 확인
    for p in ("cprndNrdmpBlce", "pssrpCptalUseDtls", "prvsrpCptalUseDtls", "tesstkAcqsDspsSttus"):
        show("정기 2024 희림", p + ".json", corp_code=H, bsns_year="2024", reprt_code="11011")
    # 6) 재무
    show("재무 단일 2024", "fnlttSinglAcnt.json", corp_code=S, bsns_year="2024", reprt_code="11011")
    for fs in ("CFS", "OFS"):
        show(f"전체재무 2024 {fs}", "fnlttSinglAcntAll.json", corp_code=S, bsns_year="2024", reprt_code="11011", fs_div=fs)
    for yr in ("2015", "2016", "2018", "2020", "2022"):
        show(f"전체재무 {yr} CFS", "fnlttSinglAcntAll.json", corp_code=S, bsns_year=yr, reprt_code="11011", fs_div="CFS")
    for rp in ("11012", "11013", "11014"):
        show(f"전체재무 2024 분기{rp}", "fnlttSinglAcntAll.json", corp_code=S, bsns_year="2024", reprt_code=rp, fs_div="CFS")
    show("전체재무 2024 희림 CFS", "fnlttSinglAcntAll.json", corp_code=H, bsns_year="2024", reprt_code="11011", fs_div="CFS")
    show("다중회사 재무", "fnlttMultiAcnt.json", corp_code=f"{S},{H}", bsns_year="2024", reprt_code="11011")
    show("재무지표", "fnlttSinglIndx.json", corp_code=S, bsns_year="2024", reprt_code="11011", idx_cl_code="M210000")
    # 7) 지분공시
    show("대량보유", "majorstock.json", corp_code=S)
    show("임원·주요주주 소유", "elestock.json", corp_code=S)
    show("대량보유 희림", "majorstock.json", corp_code=H)
    # 8) 주요사항보고서 (기간 지정 불필요 — 회사코드 + 기간)
    ds5 = ["cvbdIsDecsn", "bdwtIsDecsn", "exbdIsDecsn", "piicDecsn", "fricDecsn", "pifricDecsn", "crDecsn", "tsstkAqDecsn",
           "tsstkDpDecsn", "bsnInhDecsn", "bsnTrfDecsn", "tgastInhDecsn", "tgastTrfDecsn", "otcprStkInvscrInhDecsn",
           "otcprStkInvscrTrfDecsn", "cmpMgDecsn", "cmpDvDecsn", "cmpDvmgDecsn", "stkExtrDecsn", "lwstLg", "dfOcr",
           "bsnSp", "ctrcvsBgrq", "tsstkAqTrctrCnsDecsn", "tsstkAqTrctrCcDecsn", "astInhtrfEtcPtbkOpt", "ovLstDecsn",
           "ovDlstDecsn", "ovLst", "ovDlst"]
    for p in ds5:
        show("주요사항 2020~", p + ".json", corp_code=E, bgn_de="20200101", end_de="20261209")
    print("총 호출", calls[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
