"""OpenDART 보완 수집 — 기업개황·고유번호, 정기보고서 주요정보(DS002), 전체 재무제표(DS003), 지분(DS004), 주요사항(DS005).

저장(드라이브 seed자료/14_DART, 한글 CSV, 값은 DART 원문 그대로 — '-'(없음)와 '0'을 섞지 않는다):
  기업/고유번호.csv · 기업/개황.csv · 기업/변경이력.csv
  재무전체/{종목코드}.csv                  (연결 CFS·별도 OFS, 사업·반기·1분기·3분기)
  정기보고서/{한글이름}/{사업연도}.csv
  지분/대량보유/{접수연도}.csv · 지분/임원주요주주/{접수연도}.csv
  주요사항/{한글이름}/{접수연도}.csv
  정정이력/{자료}.csv                      (정정 공시로 바뀐 옛 값을 지우지 않고 모음)
  00_안내/DART_항목설명.csv · 00_안내/진행/dartdata_v1.txt(끝낸 단위, 이어받기용)

실행: python3 -m seed.dart_data run|update|auto|probe [--out out] [--max-calls 7500] [--budget-min 100]
      [--plan corp,company,equity,events,fin,periodic] [--sample N] [--only 005930,000660]
키: 환경변수 DART_API_KEY (로그에 찍지 않는다). 로그에는 건수·상태 코드만.
하루 한도 약 2만 호출(상태 020): 실행 한 번 7,500 × 하루 2번 = 15,000, 매일 공시 수집 약 50 → 여유.
"""
import argparse
import csv
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
BASE = "https://opendart.fss.or.kr/api/"
DEST = "seed:seed자료"
ROOT = "14_DART"
START_YEAR = 2021           # 최근 5년(사업연도 2021~): 12-09 기준
START_DE = "20231201"       # 주요사항·지분 조회 시작일(12-10 사용자 결정: 최근 3년)
EV_FROM = "2023-12-01"      # 공시 목록에서 주요사항 후보를 뽑는 시작일
PROG = "00_안내/진행/dartdata_v1.txt"
DESC = "00_안내/DART_항목설명.csv"

KO = {
    "rcept_no": "접수번호", "rcept_dt": "접수일자", "corp_code": "고유번호", "corp_name": "회사명",
    "stock_code": "종목코드", "stock_name": "종목명", "corp_cls": "법인구분", "bsns_year": "사업연도",
    "reprt_code": "보고서코드", "stlm_dt": "결산기준일", "se": "구분", "stock_knd": "주식종류",
    "sj_div": "재무제표구분", "sj_nm": "재무제표명", "account_id": "계정ID", "account_nm": "계정명",
    "account_detail": "계정상세", "thstrm_nm": "당기명", "thstrm_amount": "당기금액",
    "thstrm_add_amount": "당기누적금액", "frmtrm_nm": "전기명", "frmtrm_amount": "전기금액",
    "frmtrm_q_nm": "전기분기명", "frmtrm_q_amount": "전기분기금액", "frmtrm_add_amount": "전기누적금액",
    "bfefrmtrm_nm": "전전기명", "bfefrmtrm_amount": "전전기금액", "ord": "계정순번", "currency": "통화",
    "report_tp": "보고구분", "repror": "보고자", "stkqy": "보유주식수", "stkqy_irds": "보유주식수증감",
    "stkrt": "보유비율", "stkrt_irds": "보유비율증감", "ctr_stkqy": "주요체결주식수",
    "ctr_stkrt": "주요체결보유비율", "report_resn": "보고사유", "isu_exctv_rgist_at": "등기임원여부",
    "isu_exctv_ofcps": "직위", "isu_main_shrholdr": "주요주주", "sp_stock_lmp_cnt": "특정증권소유수",
    "sp_stock_lmp_irds_cnt": "특정증권소유증감수", "sp_stock_lmp_rate": "특정증권소유비율",
    "sp_stock_lmp_irds_rate": "특정증권소유증감비율", "thstrm": "당기", "frmtrm": "전기", "lwfr": "전전기",
    "corp_name_eng": "영문명", "ceo_nm": "대표자", "jurir_no": "법인등록번호", "bizr_no": "사업자등록번호",
    "adres": "주소", "hm_url": "홈페이지", "ir_url": "IR홈페이지", "phn_no": "전화번호", "fax_no": "팩스번호",
    "induty_code": "업종코드", "est_dt": "설립일", "acc_mt": "결산월", "modify_date": "수정일",
    "nm": "성명", "sexdstn": "성별", "birth_ym": "출생년월", "ofcps": "직위", "rgist_exctv_at": "등기임원여부",
    "fte_at": "상근여부", "chrg_job": "담당업무", "main_career": "주요경력", "mxmm_shrholdr_relate": "최대주주와의관계",
    "hffc_pd": "재직기간", "tenure_end_on": "임기만료일", "fo_bbm": "소속부문", "sm": "합계",
    "relate": "관계", "bsis_posesn_stock_co": "기초소유주식수", "bsis_posesn_stock_qota_rt": "기초지분율",
    "trmend_posesn_stock_co": "기말소유주식수", "trmend_posesn_stock_qota_rt": "기말지분율",
    "inv_prm": "법인명", "frst_acqs_de": "최초취득일자", "invstmnt_purps": "출자목적", "frst_acqs_amount": "최초취득금액",
    "bsis_blce_qy": "기초수량", "bsis_blce_qota_rt": "기초지분율", "bsis_blce_acntbk_amount": "기초장부가액",
    "incrs_dcrs_acqs_dsps_qy": "증감취득처분수량", "incrs_dcrs_acqs_dsps_amount": "증감취득처분금액",
    "incrs_dcrs_evl_lstmn": "증감평가손익", "trmend_blce_qy": "기말수량", "trmend_blce_qota_rt": "기말지분율",
    "trmend_blce_acntbk_amount": "기말장부가액", "recent_bsns_year_fnnr_sttus_tot_assets": "최근사업연도총자산",
    "recent_bsns_year_fnnr_sttus_thstrm_ntpf": "최근사업연도당기순이익",
}

# DS002 정기보고서 주요정보: (endpoint, 한글이름, 우선순위). 1이 먼저. 12-09 호출 검증: 1·2 모두 status 000/013 확인(probe_dart).
DS2 = [
    ("alotMatter", "배당", 1), ("hyslrSttus", "최대주주", 1), ("mrhlSttus", "소액주주", 1),
    ("stockTotqySttus", "주식총수", 1), ("tesstkAcqsDspsSttus", "자기주식", 1),
    ("otrCprInvstmntSttus", "타법인출자", 1), ("empSttus", "직원", 1), ("exctvSttus", "임원", 1),
    ("hyslrChgSttus", "최대주주변동", 2), ("irdsSttus", "증자감자", 2), ("cprndNrdmpBlce", "회사채미상환", 2),
    ("srtpdPsndbtNrdmpBlce", "단기사채미상환", 2), ("entrprsBilScritsNrdmpBlce", "기업어음미상환", 2),
    ("accnutAdtorNmNdAdtOpinion", "감사의견", 2), ("outcmpnyDrctrNdChangeSttus", "사외이사", 2),
    ("unrstExctvMendngSttus", "미등기임원보수", 2), ("adtServcCnclsSttus", "감사용역", 2),
    ("pssrpCptalUseDtls", "공모자금사용", 2), ("prvsrpCptalUseDtls", "사모자금사용", 2),
    # 12-09 시험 호출로 이름·응답 확인(status 000, 삼성전자 2024 사업보고서)
    ("hmvAuditAllSttus", "이사감사전체보수", 2), ("hmvAuditIndvdlBySttus", "이사감사개인별보수", 2),
    ("indvdlByPay", "개인별보수5억이상", 2), ("detScritsIsuAcmslt", "채무증권발행실적", 2),
    ("newCaplScritsNrdmpBlce", "신종자본증권미상환", 2), ("cndlCaplScritsNrdmpBlce", "조건부자본증권미상환", 2),
    ("accnutAdtorNonAdtServcCnclsSttus", "비감사용역", 2),
    ("drctrAdtAllMendngSttusGmtsckConfmAmount", "이사감사보수승인금액", 2),
    ("drctrAdtAllMendngSttusMendngPymntamtTyCl", "이사감사보수유형별", 2),
]
DS2_UNVERIFIED = []  # 이름 확인이 끝나 비움
DS2_NAME = {e: k for e, k, _ in DS2}

# DS005 주요사항보고: 보고서명 키워드 → endpoint (긴 키워드 먼저 맞춘다)
EVENTS = [
    ("전환사채권발행결정", "cvbdIsDecsn", "전환사채발행"), ("신주인수권부사채권발행결정", "bdwtIsDecsn", "신주인수권부사채발행"),
    ("교환사채권발행결정", "exbdIsDecsn", "교환사채발행"), ("유무상증자결정", "pifricDecsn", "유무상증자"),
    ("유상증자결정", "piicDecsn", "유상증자"), ("무상증자결정", "fricDecsn", "무상증자"), ("감자결정", "crDecsn", "감자"),
    ("자기주식취득신탁계약체결결정", "tsstkAqTrctrCnsDecsn", "자기주식신탁체결"),
    ("자기주식취득신탁계약해지결정", "tsstkAqTrctrCcDecsn", "자기주식신탁해지"),
    ("자기주식취득결정", "tsstkAqDecsn", "자기주식취득"), ("자기주식처분결정", "tsstkDpDecsn", "자기주식처분"),
    ("영업양수결정", "bsnInhDecsn", "영업양수"), ("영업양도결정", "bsnTrfDecsn", "영업양도"),
    ("유형자산양수결정", "tgastInhDecsn", "유형자산양수"), ("유형자산양도결정", "tgastTrfDecsn", "유형자산양도"),
    ("타법인주식및출자증권양수결정", "otcprStkInvscrInhDecsn", "타법인주식양수"),
    ("타법인주식및출자증권양도결정", "otcprStkInvscrTrfDecsn", "타법인주식양도"),
    ("회사합병결정", "cmpMgDecsn", "회사합병"), ("회사분할합병결정", "cmpDvmgDecsn", "회사분할합병"),
    ("회사분할결정", "cmpDvDecsn", "회사분할"), ("주식교환", "stkExtrDecsn", "주식교환이전"),
    ("소송등의제기", "lwstLg", "소송제기"), ("소송등의판결", "lwstLg", "소송제기"), ("부도발생", "dfOcr", "부도발생"),
    ("영업정지", "bsnSp", "영업정지"), ("채권은행등의관리절차", "ctrcvsBgrq", "관리절차"),
    ("해외증권시장주권등상장결정", "ovLstDecsn", "해외상장결정"), ("해외증권시장주권등상장폐지결정", "ovDlstDecsn", "해외상장폐지결정"),
]
EV_ENDPOINTS = {e: k for _, e, k in EVENTS}
REPRT = {"11011": "사업", "11012": "반기", "11013": "1분기", "11014": "3분기"}

CALL_COST = {"company": 1, "equity": 2, "events": 1, "fin": 46, "periodic": 5}


class Quota(Exception):
    pass


def ymd(s):
    s = (s or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else s


def parse_period(report_nm):
    """'[기재정정]반기보고서 (2025.06)' → [(사업연도, 보고서코드)]. 못 읽으면 []."""
    n = report_nm or ""
    m = re.search(r"\((\d{4})\.(\d{2})\)", n)
    if not m:
        return []
    y, mo = int(m.group(1)), int(m.group(2))
    if "사업보고서" in n:
        return [(y, "11011")]
    if "반기보고서" in n:
        return [(y, "11012")]
    if "분기보고서" in n:
        if 3 <= mo <= 5:
            return [(y, "11013")]
        if 9 <= mo <= 11:
            return [(y, "11014")]
        return [(y, "11013"), (y, "11014")]
    return []


def map_event(report_nm):
    """주요사항 보고서명 → (endpoint, 한글이름) 또는 None."""
    n = re.sub(r"\s+", "", report_nm or "")
    for kw, ep, ko in EVENTS:
        if kw in n:
            return ep, ko
    return None


def is_equity_title(report_nm):
    n = re.sub(r"\s+", "", report_nm or "")
    return any(k in n for k in ("대량보유", "임원ㆍ주요주주", "임원·주요주주", "최대주주등소유주식"))


def unit_of(col):
    c = col.lower()
    if "금액" in col or "amount" in c or "amt" in c:
        return "원(원문 그대로)"
    if "주식수" in col or "수량" in col or "stkqy" in c or c.endswith("_qy") or "_co" in c:
        return "주(원문 그대로)"
    if "비율" in col or "stkrt" in c or "rt" == c[-2:] or "rate" in c:
        return "%(원문 그대로)"
    if "일자" in col or "일" == col[-1:] or "dt" in c or "_de" in c:
        return "날짜(YYYY-MM-DD 또는 원문)"
    return ""


def kcol(k):
    return KO.get(k, k)


def conv_rows(rows, extra, src, today):
    """DART 응답 행들 → 한글 열 이름 딕셔너리. 값은 원문 그대로. extra: 덧붙일 열(고유번호 등)."""
    out = []
    for r in rows:
        d = {"수집일": today, "출처": src}
        d.update(extra)
        for k, v in r.items():
            col = kcol(k)
            if col in d and d[col] not in ("", None) and col in extra:
                continue
            d[col] = ymd(v) if k in ("rcept_dt", "stlm_dt") and isinstance(v, str) and re.fullmatch(r"\d{8}", v.strip()) else v
        out.append(d)
    return out


class Api:
    """호출 간격(gap)을 지키고 호출 수를 센다. 하루 한도(020)면 Quota."""

    def __init__(self, key, gap=0.2, max_calls=0):
        self.key, self.gap, self.max_calls = key, gap, max_calls
        self.calls, self._last = 0, 0.0
        self.status = {}
        self.net_sec = 0.0
        self._lock = threading.Lock()
        self.cache = {}

    def _wait(self):
        with self._lock:
            if self.max_calls and self.calls >= self.max_calls:
                raise Quota("실행 호출 한도")
            self.calls += 1
            w = self._last + self.gap - time.time()
            if w > 0:
                time.sleep(w)
            self._last = time.time()

    @staticmethod
    def _key(path, params):
        return (path, tuple(sorted(params.items())))

    def prefetch(self, reqs, workers=12):
        """[(path, params)] 를 동시에 호출해 캐시에 담는다(DART 응답이 호출당 수 초라 순차로는 너무 느림).
        호출 간격(gap)은 그대로 지켜진다. 오류는 꺼낼 때 다시 던진다."""
        def one(rq):
            path, params = rq
            try:
                return self._key(path, params), (self._fetch(path, **params), None)
            except Exception as e:  # noqa: BLE001
                return self._key(path, params), (None, e)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for k, v in ex.map(one, reqs):
                self.cache[k] = v

    def raw(self, path, **params):
        k = self._key(path, params)
        if k in self.cache:
            b, e = self.cache.pop(k)
            if e:
                raise e
            return b
        return self._fetch(path, **params)

    def _fetch(self, path, **params):
        self._wait()
        q = urllib.parse.urlencode(dict(params, crtfc_key=self.key))
        for attempt in range(4):
            t0 = time.time()
            try:
                with urllib.request.urlopen(BASE + path + "?" + q, timeout=60) as r:
                    b = r.read()
                    self.net_sec += time.time() - t0
                    return b
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 3:
                    raise
            except OSError:
                if attempt == 3:
                    raise
            time.sleep(2 * (attempt + 1))

    def json(self, path, **params):
        """(상태코드문자열, 행 리스트, 원문 dict). 013(자료 없음)은 ('013', [], d)."""
        b = self.raw(path, **params)
        d = json.loads(b.decode("utf-8"))
        st = str(d.get("status", ""))
        self.status[st] = self.status.get(st, 0) + 1
        if st == "020":
            raise Quota("DART 하루 한도(020)")
        if st == "000":
            rows = d.get("list")
            if rows is None:  # company.json 은 list 없이 필드가 바로 옴
                rows = [{k: v for k, v in d.items() if k not in ("status", "message")}]
            return st, rows, d
        return st, [], d


# ---------------------------------------------------------------- 저장
def read_csv_text(txt):
    rows = list(csv.DictReader(io.StringIO(txt.lstrip("﻿"))))
    return rows


def write_csv(path, rows, first=("수집일", "출처")):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    cols = [c for c in first if c in cols] + [c for c in cols if c not in first]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, "") for c in cols])
    with open(path, "wb") as f:
        f.write(("﻿" + buf.getvalue()).encode("utf-8"))


def rclone_cat(remote):
    r = subprocess.run(["rclone", "cat", remote], capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def row_key(r):
    return tuple((k, v) for k, v in sorted(r.items()) if k not in ("수집일",))


class Store:
    """샤드(파일) 단위로 내려받아 합치고 올린다. rows 는 딕셔너리 목록."""

    def __init__(self, out, dest=DEST, local_only=False):
        self.out, self.dest, self.local_only = out, dest, local_only
        self.shards = {}   # rel -> list[dict]
        self.dirty = set()
        self.cols_seen = {}  # 자료 -> {열}
        self.wrote = 0

    def _load(self, rel, remote=True):
        if rel in self.shards:
            return self.shards[rel]
        rows = []
        if remote and not self.local_only:
            txt = rclone_cat(f"{self.dest}/{ROOT}/{rel}")
            if txt:
                rows = read_csv_text(txt)
        self.shards[rel] = rows
        return rows

    def union(self, rel, new_rows, dataset):
        """기존 행은 지우지 않고 새 행만 덧붙인다(같은 내용이면 건너뜀)."""
        rows = self._load(rel)
        seen = {row_key(r) for r in rows}
        add = 0
        for r in new_rows:
            k = row_key(r)
            if k not in seen:
                rows.append(r)
                seen.add(k)
                add += 1
        if add:
            self.dirty.add(rel)
        self._note(dataset, new_rows)
        return add

    def replace(self, rel, corp, scope, new_rows, dataset, hist_name, remote=True):
        """같은 회사·같은 범위(scope(r)가 참)의 옛 행을 새 행으로 바꾼다. 접수번호가 달라진 옛 행은 정정이력으로 옮긴다."""
        rows = self._load(rel, remote=remote)
        new_rc = {r.get("접수번호", "") for r in new_rows if r.get("접수번호", "")}
        keep, moved = [], []
        for r in rows:
            if r.get("고유번호") == corp and scope(r):
                if r.get("접수번호", "") and r.get("접수번호", "") not in new_rc:
                    moved.append(r)
                continue
            keep.append(r)
        keep.extend(new_rows)
        self.shards[rel] = keep
        self.dirty.add(rel)
        if moved:
            h = f"정정이력/{hist_name}.csv"
            self.union(h, [dict(r, 대체일=datetime.now(KST).strftime("%Y-%m-%d")) for r in moved], "정정이력")
        self._note(dataset, new_rows)

    def _note(self, dataset, rows):
        s = self.cols_seen.setdefault(dataset, set())
        for r in rows:
            s.update(r.keys())

    def flush(self, extra_files=(), drop_prefix="재무전체/"):
        for rel in sorted(self.dirty):
            write_csv(os.path.join(self.out, ROOT, rel), self.shards[rel])
            self.wrote += 1
        up = bool(self.dirty or extra_files)
        self.dirty.clear()
        t_up = time.time()
        if up and not self.local_only:
            r = subprocess.run(["rclone", "copy", self.out, self.dest, "--transfers", "8", "--retries", "5"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("드라이브 올리기 실패")
            self.up_sec = getattr(self, "up_sec", 0.0) + time.time() - t_up
        # 회사별 큰 파일은 올린 뒤 메모리에서 뺀다
        for rel in [x for x in self.shards if x.startswith(drop_prefix)]:
            del self.shards[rel]


# ---------------------------------------------------------------- 진행(이어받기)
def load_progress(dest, local_only=False):
    txt = None if local_only else rclone_cat(f"{dest}/{PROG}")
    done = set()
    for ln in (txt or "").splitlines():
        if ln.strip():
            done.add(ln.strip())
    return done


def save_progress(out, done):
    p = os.path.join(out, PROG)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(done)) + "\n")


# ---------------------------------------------------------------- 고유번호
def fetch_corpcodes(api):
    b = api.raw("corpCode.xml")
    z = zipfile.ZipFile(io.BytesIO(b))
    root = ET.fromstring(z.read(z.namelist()[0]))
    out = {}
    for x in root.findall("list"):
        sc = (x.findtext("stock_code") or "").strip()
        if sc:
            out[sc] = {"고유번호": x.findtext("corp_code"), "종목코드": sc,
                       "회사명": (x.findtext("corp_name") or "").strip(), "수정일": ymd(x.findtext("modify_date") or "")}
    return out


def stage_corp(api, store, today, extra=None):
    cm = fetch_corpcodes(api)
    for c in cm.values():
        c["상장상태"] = "상장"
    for sc, (cc, nm, cls, last) in (extra or {}).items():
        if sc not in cm and cc:
            cm[sc] = {"고유번호": cc, "종목코드": sc, "회사명": nm, "수정일": "", "상장상태": "폐지·변경(공시 기준)", "마지막공시일": last}
    rel = "기업/고유번호.csv"
    old = {r["종목코드"]: r for r in store._load(rel)}
    chg = []
    rows = []
    for sc in sorted(cm):
        c = cm[sc]
        o = old.get(sc)
        first = o.get("최초수집일") if o else today
        if o:
            for k in ("고유번호", "회사명"):
                if o.get(k) and o.get(k) != c[k]:
                    chg.append({"수집일": today, "출처": "corpCode.xml", "종목코드": sc, "고유번호": c["고유번호"],
                                "항목": k, "이전값": o.get(k), "새값": c[k]})
        src = "OpenDART/corpCode.xml" if c.get("상장상태") == "상장" else "07_공시/KR 공시목록(고유번호)"
        rows.append({"수집일": today, "출처": src, **c, "최초수집일": first or today})
    for sc, o in old.items():  # 목록에서 사라진 종목(상장폐지·코드변경 등) 기록
        if sc not in cm:
            chg.append({"수집일": today, "출처": "corpCode.xml", "종목코드": sc, "고유번호": o.get("고유번호", ""),
                        "항목": "고유번호목록에서 빠짐", "이전값": o.get("회사명", ""), "새값": ""})
            rows.append(dict(o, 수집일=today, 비고="최신 고유번호 목록에 없음"))
    store.shards[rel] = rows
    store.dirty.add(rel)
    store._note("기업고유번호", rows)
    if chg:
        store.union("기업/변경이력.csv", chg, "기업변경이력")
    return cm, len(chg)


# ---------------------------------------------------------------- 각 자료
def stage_company(api, store, cm, code, today):
    c = cm[code]
    st, rows, _ = api.json("company.json", corp_code=c["고유번호"])
    if st != "000":
        return st
    rel = "기업/개황.csv"
    new = conv_rows(rows, {"고유번호": c["고유번호"]}, "OpenDART/company.json", today)
    store.replace(rel, c["고유번호"], lambda r: True, new, "기업개황", "기업개황")
    return "000"


def stage_equity(api, store, cm, code, today):
    cc = cm[code]["고유번호"]
    res = []
    for ep, folder, ds in (("majorstock", "대량보유", "지분대량보유"), ("elestock", "임원주요주주", "지분임원주요주주")):
        st, rows, _ = api.json(ep + ".json", corp_code=cc)
        res.append(st)
        if st != "000":
            continue
        by = {}
        for r in conv_rows(rows, {"종목코드": code}, f"OpenDART/{ep}", today):
            by.setdefault((r.get("접수일자") or "0000")[:4], []).append(r)
        for y, rs in by.items():
            store.union(f"지분/{folder}/{y}.csv", rs, ds)
    return "000" if all(s in ("000", "013") for s in res) else ",".join(res)


def stage_event(api, store, cm, code, ep, today):
    cc = cm[code]["고유번호"]
    st, rows, _ = api.json(ep + ".json", corp_code=cc, bgn_de=START_DE, end_de=datetime.now(KST).strftime("%Y%m%d"))
    if st not in ("000", "013"):
        return st
    by = {}
    for r in conv_rows(rows, {"종목코드": code}, f"OpenDART/{ep}", today):
        by.setdefault((r.get("접수번호") or "0000")[:4], []).append(r)
    for y, rs in by.items():
        store.union(f"주요사항/{EV_ENDPOINTS.get(ep, ep)}/{y}.csv", rs, "주요사항")
    return "000"


def fin_periods(today_d):
    """(사업연도, 보고서코드) 목록: 2021~올해. 올해는 사업보고서 제외."""
    out = []
    for y in range(START_YEAR, today_d.year + 1):
        for rp in ("11011", "11012", "11013", "11014"):
            if y == today_d.year and rp == "11011":
                continue
            out.append((y, rp))
    return out


def stage_fin(api, store, cm, code, today, periods=None, full=True):
    cc = cm[code]["고유번호"]
    periods = periods or fin_periods(datetime.now(KST).date())
    rel = f"재무전체/{code}.csv"
    got = {}
    stat = []
    api.prefetch([("fnlttSinglAcntAll.json", dict(corp_code=cc, bsns_year=str(y), reprt_code=rp, fs_div=fs))
                  for y, rp in periods for fs in ("CFS", "OFS")])
    for y, rp in periods:
        for fs in ("CFS", "OFS"):
            st, rows, _ = api.json("fnlttSinglAcntAll.json", corp_code=cc, bsns_year=str(y), reprt_code=rp, fs_div=fs)
            if st not in ("000", "013"):
                stat.append(st)
                continue
            if rows:
                got[(y, rp, fs)] = conv_rows(rows, {"종목코드": code, "재무구분": fs}, "OpenDART/fnlttSinglAcntAll", today)
    if stat:
        return ",".join(sorted(set(stat)))
    if full:
        new = [r for v in got.values() for r in v]
        store.shards[rel] = new
        store.dirty.add(rel)
        store._note("재무전체", new)
    else:
        for (y, rp, fs), v in got.items():
            store.replace(rel, cc, lambda r, y=y, rp=rp, fs=fs: (r.get("사업연도") == str(y) and r.get("보고서코드") == rp
                                                                 and r.get("재무구분") == fs), v, "재무전체", "재무전체")
        # 이번에 빈 응답(정정으로 사라짐 등)이어도 옛 행은 남긴다
    return "000"


def stage_periodic(api, store, cm, code, ep, today, years=None):
    cc = cm[code]["고유번호"]
    years = years or list(range(START_YEAR, datetime.now(KST).year))
    stat = []
    folder = DS2_NAME[ep]
    api.prefetch([(ep + ".json", dict(corp_code=cc, bsns_year=str(y), reprt_code="11011")) for y in years])
    for y in years:
        st, rows, _ = api.json(ep + ".json", corp_code=cc, bsns_year=str(y), reprt_code="11011")
        if st not in ("000", "013"):
            stat.append(st)
            continue
        if rows:
            new = conv_rows(rows, {"종목코드": code}, f"OpenDART/{ep}", today)
            store.replace(f"정기보고서/{folder}/{y}.csv", cc,
                          lambda r, y=y: str(r.get("사업연도", "")) == str(y), new, "정기보고서_" + folder, "정기보고서_" + folder)
    return ",".join(sorted(set(stat))) if stat else "000"


# ---------------------------------------------------------------- 주요사항 후보(공시 목록에서)
def scan_disclosures(dest, today_d, local_only=False):
    """07_공시/KR 일별 파일(드라이브)에서 호출 없이 두 가지를 모은다.
    cand: 주요사항 보고서명이 있는 (종목코드, endpoint) / tick: 공시에 나온 모든 종목 {코드: (고유번호, 회사명, 법인구분, 마지막공시일)}."""
    tmp = "dart_cand"
    os.makedirs(tmp, exist_ok=True)
    cand, tick = set(), {}
    if local_only:
        return cand, tick
    for y in range(int(EV_FROM[:4]), today_d.year + 1):
        subprocess.run(["rclone", "copy", f"{dest}/07_공시/KR/{y}", os.path.join(tmp, str(y)),
                        "--include", "*_공시.csv", "--transfers", "8"], capture_output=True)
    for dp, _, fs in os.walk(tmp):
        for fn in sorted(fs):
            if fn < EV_FROM:
                continue
            with open(os.path.join(dp, fn), encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    sc = (r.get("종목코드") or "").strip()
                    if not sc:
                        continue
                    d = fn[:10]
                    t = tick.get(sc)
                    if not t or d >= t[3]:
                        tick[sc] = ((r.get("고유번호") or "").strip(), (r.get("회사명") or "").strip(), r.get("법인구분", ""), d)
                    m = map_event(r.get("보고서명") or "")
                    if m:
                        cand.add((sc, m[0]))
    return cand, tick


def recent_filings(dest, today_d, days=10):
    """최근 days일 공시 목록에서 갱신할 단위를 뽑는다: ({(코드,연도,보고서코드)}, {코드: 지분 갱신}, {(코드,endpoint)})."""
    periodic, equity, events = set(), set(), set()
    for i in range(days):
        d = today_d - timedelta(days=i)
        txt = rclone_cat(f"{dest}/07_공시/KR/{d.year}/{d.strftime('%Y-%m-%d')}_공시.csv")
        if not txt:
            continue
        for r in read_csv_text(txt):
            sc, nm = (r.get("종목코드") or "").strip(), r.get("보고서명") or ""
            if not sc:
                continue
            for y, rp in parse_period(nm):
                periodic.add((sc, y, rp))
            if is_equity_title(nm):
                equity.add(sc)
            m = map_event(nm)
            if m:
                events.add((sc, m[0]))
    return periodic, equity, events


# ---------------------------------------------------------------- 실행
def build_queue(plan, codes, done, cand, tier_max=9):
    """끝내지 않은 단위를 순서대로 [(자료, 종목코드, endpoint)]. 자료 순서는 plan 순서."""
    q = []
    cs = set(codes)
    for ds in plan:
        if ds in ("company", "equity", "fin"):
            q += [(ds, c, "") for c in codes if f"{ds}\t{c}" not in done]
        elif ds == "events":
            q += [("events", c, ep) for c, ep in sorted(cand) if c in cs and f"events\t{c}|{ep}" not in done]
        elif ds == "periodic":
            for ep, _, tier in sorted(DS2, key=lambda x: x[2]):
                if tier <= tier_max:
                    q += [("periodic", c, ep) for c in codes if f"periodic\t{c}|{ep}" not in done]
    return q


def unit_key(ds, code, ep):
    return f"{ds}\t{code}" if ds in ("company", "equity", "fin") else f"{ds}\t{code}|{ep}"


def write_desc(out, store, dest, local_only=False):
    prev = {}
    txt = None if local_only else rclone_cat(f"{dest}/{DESC}")
    for r in read_csv_text(txt) if txt else []:
        prev[(r["자료"], r["항목"])] = r
    where = {"기업고유번호": "기업/고유번호.csv", "기업개황": "기업/개황.csv", "기업변경이력": "기업/변경이력.csv",
             "재무전체": "재무전체/{종목코드}.csv", "지분대량보유": "지분/대량보유/{접수연도}.csv",
             "지분임원주요주주": "지분/임원주요주주/{접수연도}.csv", "주요사항": "주요사항/{한글이름}/{접수연도}.csv",
             "정정이력": "정정이력/{자료}.csv"}
    for ds, cols in store.cols_seen.items():
        for c in cols:
            prev[(ds, c)] = {"자료": ds, "경로": where.get(ds, f"정기보고서/{ds.replace('정기보고서_', '')}/{{사업연도}}.csv"),
                              "항목": c, "단위·뜻": unit_of(c) or "원문 그대로", "출처": "OpenDART"}
    rows = [prev[k] for k in sorted(prev)]
    write_csv(os.path.join(out, DESC), rows, first=("자료", "경로", "항목", "단위·뜻", "출처"))


def run(a):
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 없음")
        return 1
    local = a.local
    log = lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True)  # noqa: E731
    api = Api(key, gap=a.gap, max_calls=a.max_calls)
    store = Store(a.out, local_only=local)
    today_d = datetime.now(KST).date()
    today = today_d.strftime("%Y-%m-%d")
    t0 = time.time()
    deadline = t0 + a.budget_min * 60 if a.budget_min else 0
    done = load_progress(DEST, local)
    plan = [p for p in a.plan.split(",") if p]
    summary = {"실행호출": 0, "끝낸단위": {}, "실패": {}, "갱신": {}}

    cand, tick = (set(), {})
    if not local and a.mode != "update" and ("events" in plan or a.with_delisted):
        cand, tick = scan_disclosures(DEST, today_d, local)
    try:
        cm, nchg = stage_corp(api, store, today, tick if a.with_delisted else None)
    except Exception as e:  # noqa: BLE001
        log(f"고유번호 받기 실패 {type(e).__name__}")
        return 1
    n_del = sum(1 for c in cm.values() if c.get("상장상태") != "상장")
    log(f"고유번호: 전체 {len(cm)}개 (현재 상장 {len(cm) - n_del}, 폐지·변경 {n_del}), 변경 기록 {nchg}건")
    codes = sorted(cm)
    if a.only:
        codes = [c for c in codes if c in set(a.only.split(","))]
    if a.sample:
        step = max(1, len(codes) // a.sample)
        codes = codes[::step][: a.sample]

    # 갱신: 최근 공시에서 바뀐 단위를 다시 받을 대상으로 올린다(끝낸 표시를 지움)
    refresh_fin, refresh_per, eq_refresh, ev_refresh = {}, {}, set(), set()
    if a.mode in ("update", "auto") and not local:
        per, eq, ev = recent_filings(DEST, today_d, a.days)
        for sc, y, rp in per:
            if sc in cm:
                refresh_fin.setdefault(sc, set()).add((y, rp))
                if rp == "11011":
                    refresh_per.setdefault(sc, set()).add(y)
        eq_refresh = {sc for sc in eq if sc in cm}
        ev_refresh = {(sc, ep) for sc, ep in ev if sc in cm}
        for sc in eq_refresh:
            done.discard(f"equity\t{sc}")
        for sc, ep in ev_refresh:
            done.discard(f"events\t{sc}|{ep}")
        summary["갱신"] = {"정기보고서 회사": len(refresh_fin), "지분 회사": len(eq), "주요사항 단위": len(ev)}
        log(f"갱신 대상: {summary['갱신']}")

    cand = {(c, e) for c, e in cand if c in cm}
    if cand:
        log(f"주요사항 후보(공시 목록 기준) {len(cand)}개 (회사×종류)")

    def flush(tag=""):
        write_desc(a.out, store, DEST, local)
        save_progress(a.out, done)
        store.flush(extra_files=("p",))
        log(f"  저장·올림{tag} (호출 {api.calls})")

    # 1) 갱신 단위 먼저
    try:
        if a.mode in ("update", "auto") and ("fin" in plan or "periodic" in plan):  # 12-10: 전체재무·정기항목 중단 → plan에 없으면 갱신도 안 함
            n = 0
            for sc, ps in sorted(refresh_fin.items()):
                st = stage_fin(api, store, cm, sc, today, periods=sorted(ps), full=False)
                if st != "000":
                    summary["실패"][st] = summary["실패"].get(st, 0) + 1
                for y in sorted(refresh_per.get(sc, ())):
                    for ep, _, tier in DS2:
                        if tier <= a.tier_max:
                            stage_periodic(api, store, cm, sc, ep, today, years=[y])
                n += 1
                if n % 200 == 0:
                    flush(" (갱신)")
            summary["끝낸단위"]["갱신 회사"] = n

        # 2) 처음부터 받기(끝낸 곳은 건너뜀)
        if a.mode == "update":
            queue = [("equity", c, "") for c in sorted(eq_refresh)] + [("events", c, ep) for c, ep in sorted(ev_refresh)]
        else:
            queue = build_queue(plan, codes, done, cand, a.tier_max)
        log(f"남은 단위 {len(queue)}")
        last_flush = time.time()
        for ds, code, ep in queue:
            if deadline and time.time() > deadline:
                log("  시간 예산에 닿아 멈춤 — 다음 실행에서 이어감")
                break
            if api.max_calls and api.calls + CALL_COST[ds] > api.max_calls:
                log("  호출 한도에 닿아 멈춤 — 다음 실행에서 이어감")
                break
            try:
                if ds == "company":
                    st = stage_company(api, store, cm, code, today)
                elif ds == "equity":
                    st = stage_equity(api, store, cm, code, today)
                elif ds == "events":
                    st = stage_event(api, store, cm, code, ep, today)
                elif ds == "fin":
                    st = stage_fin(api, store, cm, code, today)
                else:
                    st = stage_periodic(api, store, cm, code, ep, today)
            except Quota:
                raise
            except Exception as e:  # noqa: BLE001
                st = "ERR:" + type(e).__name__
            if st in ("000", "013"):
                done.add(unit_key(ds, code, ep))
                summary["끝낸단위"][ds] = summary["끝낸단위"].get(ds, 0) + 1
            else:
                summary["실패"][st] = summary["실패"].get(st, 0) + 1
            if time.time() - last_flush > 600 or len(store.dirty) > 400:
                flush()
                last_flush = time.time()
    except Quota as e:
        log(f"  멈춤: {e}")
    finally:
        flush(" (마지막)")
    left = len(build_queue(plan, codes, done, cand, a.tier_max)) if a.mode != "update" else 0
    summary["실행호출"] = api.calls
    summary["상태코드"] = api.status
    summary["초_API응답"] = round(api.net_sec)
    summary["초_드라이브올림"] = round(getattr(store, "up_sec", 0.0))
    summary["남은단위"] = left
    log("요약 " + json.dumps(summary, ensure_ascii=False))
    with open("DART_DATA_LEFT", "w") as f:
        f.write(str(left))
    return 0


# ---------------------------------------------------------------- 시험(읽기만): 조회 가능한 과거 기간 · 이름 미확인 endpoint
def probe(a):
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=400)
    cm = fetch_corpcodes(api)
    codes = sorted(cm)
    sample = ["005930", "000660", "035420", "068270", "086520", "037440", "000020", "005380"]
    sample = [c for c in sample if c in cm] + codes[:: max(1, len(codes) // 12)][:12]
    print(f"시험 회사 {len(sample)}개")
    for ep in ("majorstock", "elestock"):
        ys, n = [], 0
        for c in sample:
            st, rows, _ = api.json(ep + ".json", corp_code=cm[c]["고유번호"])
            if rows:
                ys.append(min((r.get("rcept_dt") or "9999")[:4] for r in rows))
                n += len(rows)
        print(f"{ep}: 행 {n}, 가장 이른 접수연도(회사별) {sorted(ys)}")
    for ep in ("cvbdIsDecsn", "piicDecsn", "tsstkAqDecsn", "bsnInhDecsn"):
        ys, n = [], 0
        for c in sample[:8]:
            st, rows, _ = api.json(ep + ".json", corp_code=cm[c]["고유번호"], bgn_de="19990101", end_de=datetime.now(KST).strftime("%Y%m%d"))
            if st not in ("000", "013"):
                print(f"{ep}: 상태 {st}")
                break
            if rows:
                ys.append(min((r.get("rcept_no") or "9999")[:4] for r in rows))
                n += len(rows)
        print(f"{ep}: 행 {n}, 가장 이른 접수연도 {sorted(ys)}")
    s = cm.get("005930")
    for ep in DS2_UNVERIFIED:
        st, rows, d = api.json(ep + ".json", corp_code=s["고유번호"], bsns_year="2024", reprt_code="11011")
        print(f"미확인 endpoint {ep}: 상태 {st} 행 {len(rows)} 열 {','.join(list(rows[0].keys())[:6]) if rows else ''}")
    print("호출", api.calls)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "update", "auto", "probe"])
    ap.add_argument("--out", default="dart_data_out")
    ap.add_argument("--max-calls", type=int, default=7500)
    ap.add_argument("--budget-min", type=float, default=100)
    ap.add_argument("--gap", type=float, default=0.2)
    ap.add_argument("--plan", default="company,equity,events")
    ap.add_argument("--sample", type=int, default=0, help="시험용: 상장사 중 N개만(고르게)")
    ap.add_argument("--only", default="", help="시험용: 종목코드 쉼표 목록")
    ap.add_argument("--days", type=int, default=10, help="갱신: 최근 며칠 공시를 볼지")
    ap.add_argument("--tier-max", type=int, default=2, dest="tier_max")
    ap.add_argument("--no-delisted", dest="with_delisted", action="store_false", help="공시에만 나오는 폐지·변경 종목을 대상에서 뺀다")
    ap.add_argument("--local", action="store_true", help="드라이브 없이 로컬만(시험)")
    a = ap.parse_args(argv)
    if a.mode == "probe":
        return probe(a)
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
