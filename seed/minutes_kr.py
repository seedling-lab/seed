"""국내 1분봉 모으기 (12-07, 업무 000008 결과). 국내 분봉 API 는 '그날 하루치'만 준다(과거 날짜 지정 안 됨) —
그래서 매일 저녁 그날치를 받아 월 파일에 쌓는다.

대상: 가장 최근 국내 '그날 상태' 파일의 거래대금 상위 주식 N + ETF M 종목(합쳐서 중복 제거).
시장: 통합(TJ, 정규장+NXT 08:00~20:00)과 KRX(J, 정규장) 둘 다 받는다(처음 며칠 서로 맞는지 보려고).
날짜: 응답에 날짜 칸이 없어, 삼성전자 일봉의 가장 최근 날짜를 그날 날짜로 쓴다(휴장일엔 직전 거래일로 붙어 같은 값이 덮어씀).
저장: 13_분봉/KR/{코드}/{코드}_{연-월}_1분봉.csv (한글 열, 같은 시장·일자·체결시간은 새 값으로 바꿈)
로그에는 종목 수·줄 수만 찍는다(시세 값은 찍지 않음).

실행: python3 -m seed.minutes_kr 최근상태파일.csv [--stocks 80] [--etfs 40] [--out out] [--date YYYYMMDD]
"""
import argparse
import csv
import io
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .meritz import Meritz, MeritzError, TransportError
from .table import merge_save, titles

KST = timezone(timedelta(hours=9))
PATH = "/market/v1/candles/minutes"
DAYS = "/market/v1/candles/days"
KEYS = ["cntg_hour", "stck_prpr", "tday_rltv", "acml_vol", "cntg_vol", "oprc", "hprc", "lprc"]
MARKETS = (("TJ", "통합"), ("J", "KRX"))
REMOTE = "seed:seed자료/13_분봉"
RETRY_WAIT = 30


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


def pick_universe(rows, n_stock, n_etf):
    """상태 파일 행 → [(코드, 이름)]. 거래대금 상위 주식 n_stock + ETF n_etf (중복 없이, 순서는 거래대금 순)."""
    def top(kind, n):
        xs = [r for r in rows if r.get("종류") == kind and r.get("종목코드")]
        xs.sort(key=lambda r: -num(r.get("누적거래대금")))
        return xs[:n]
    seen, out = set(), []
    for r in top("ST", n_stock) + top("EF", n_etf):
        if r["종목코드"] not in seen:
            seen.add(r["종목코드"])
            out.append((r["종목코드"], r.get("종목명", "")))
    return out


def trade_date(client):
    """삼성전자 일봉의 가장 최근 날짜(YYYYMMDD)."""
    d = client.request("GET", DAYS, {"mrkt_div_code": "J", "iscd": "005930", "mod_stpr_cls_code": "0"})
    ds = [str(r.get("date") or "").strip() for r in (d.get("data") or [])]
    ds = [x for x in ds if len(x) == 8 and x.isdigit() and x != "00000000"]
    return max(ds) if ds else ""


def fetch_day(client, code, div, max_pages=60):
    """한 종목·한 시장의 하루치 줄 전부(쪽 넘김)."""
    base = {"mrkt_div_code": div, "iscd": code, "hour_cls_code": "60"}
    rows, p, pages = [], dict(base), 0
    while True:
        for tries in range(6):
            try:
                d = client.request("GET", PATH, p)
                break
            except TransportError:
                if tries == 5:
                    raise
                time.sleep(RETRY_WAIT)
        pages += 1
        rows.extend(d.get("data") or [])
        nk = d.get("tr_cont_key", "")
        if str(d.get("tr_cont", "0")) != "1" or not nk or pages >= max_pages:
            return rows
        p = dict(base, tr_cont="1", tr_cont_key=nk)


def pull_rclone(rel, dest):
    if os.environ.get("MIN_PULL") != "1" or os.path.exists(dest):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    subprocess.run(["rclone", "copyto", f"{REMOTE}/{rel}", dest], capture_output=True)


def run_code(client, code, name, day, out, pull=pull_rclone):
    got = []
    for div, label in MARKETS:
        try:
            got.append((label, fetch_day(client, code, div)))
        except MeritzError:
            got.append((label, []))  # 그 시장에 없는 종목(NXT 미상장 등)은 빈 값으로 둔다
    n = save_code(out, code, name, day, got, pull)
    return n, {lab: len(r) for lab, r in got}


def save_code(out, code, name, day, got, pull=pull_rclone):
    head = ["종목코드", "종목명", "시장구분", "일자"] + titles(PATH, KEYS)
    key = ("시장구분", "일자", titles(PATH, ["cntg_hour"])[0])
    body = []
    for label, rows in got:
        for r in rows:
            t = str(r.get("cntg_hour") or "").strip()
            if not t.isdigit():
                continue
            body.append([code, name, label, f"{day[:4]}-{day[4:6]}-{day[6:]}"]
                        + [("" if r.get(k) is None else str(r.get(k))) for k in KEYS])
    if not body:
        return 0
    rel = f"KR/{code}/{code}_{day[:4]}-{day[4:6]}_1분봉.csv"
    dest = os.path.join(out, "13_분봉", rel)
    pull(rel, dest)
    merge_save(dest, head, body, key)
    return len(body)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("state_csv")
    ap.add_argument("--stocks", type=int, default=80)
    ap.add_argument("--etfs", type=int, default=40)
    ap.add_argument("--out", default="out")
    ap.add_argument("--date", default="", help="YYYYMMDD — 비우면 삼성전자 일봉의 가장 최근 날짜")
    ap.add_argument("--threads", type=int, default=5)
    a = ap.parse_args(argv)
    with open(a.state_csv, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    items = pick_universe(rows, a.stocks, a.etfs)
    c = Meritz(os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", ""),
               os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    c.token()
    day = a.date or trade_date(c)
    if not day:
        print("거래일을 못 알아내 멈춤", flush=True)
        return 1
    print(f"국내 분봉: 대상 {len(items)}종목 · 기준 파일 {os.path.basename(a.state_csv)} · 그날 {day}", flush=True)
    t0, lock, bad, total = time.time(), threading.Lock(), [], {"rows": 0, "empty": 0}

    def one(it):
        code, name = it
        try:
            n, per = run_code(c, code, name, day, a.out)
        except (MeritzError, TransportError) as e:
            with lock:
                bad.append(code)
            print(f"{code}: 오류 {getattr(e, 'code', type(e).__name__)}", flush=True)
            return
        with lock:
            total["rows"] += n
            total["empty"] += (n == 0)

    with ThreadPoolExecutor(max_workers=max(1, a.threads)) as ex:
        list(ex.map(one, items))
    secs = round(time.time() - t0)
    print(f"국내 분봉 {len(items)}종목 · 줄 {total['rows']} · 빈 종목 {total['empty']} · 오류 {len(bad)} · {secs}초 · 호출 {c.calls}", flush=True)
    warn = bad or total["empty"] > len(items) * 0.2 or total["rows"] == 0
    json.dump({"시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "작업": "분봉", "시장": "KR",
               "거래일": f"{day[:4]}-{day[4:6]}-{day[6:]}", "결과": "경고" if warn else "정상", "걸린초": secs,
               "호출": c.calls, "내용": f"{len(items)}종목 · 줄 {total['rows']} · 빈 종목 {total['empty']} · 오류 {len(bad)}"},
              open("SUMMARY.json", "w", encoding="utf-8"), ensure_ascii=False)
    with open("MIN_RESULT", "w", encoding="utf-8") as f:
        f.write(("오류 " + ",".join(bad)) if bad else "정상")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
