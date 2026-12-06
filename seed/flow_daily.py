"""국내 투자자·프로그램 매일 이어 받기 (12-06).

과거분(history kr_flow)은 12-02에 다 받고 멈췄다. 그 뒤 날짜를 잃지 않게 매일 국내 수집 뒤
최근 며칠치를 종목마다 받아 하루 한 파일로 쌓는다. 종목별 원본 파일(2,700여 개)은 건드리지 않는다.

  03_투자자·프로그램/KR_매일/{연}/{거래일}_투자자·프로그램.csv
  구분: 투자자 / 투자자상세 / 프로그램 — 앞 열 '수집시각'·'종목코드'

기간이 겹쳐도 괜찮다(날짜·수집시각으로 구분). 처음 실행은 기본 10일 전부터라 12-02 뒤 빈 날도 채운다.
가격·일봉은 매일 상태 파일(01_그날상태)이 이어지고 있어 여기서 받지 않는다.

실행: python3 -m seed.flow_daily 거래일(YYYY-MM-DD) [--since YYYYMMDD] [--days 10] [--out out] [--limit N]
"""
import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .meritz import Meritz, MeritzError, TransportError
from .table import Table

KST = timezone(timedelta(hours=9))
APIS = [("투자자", "/market/v1/investors"), ("투자자상세", "/market/v1/investors/detail"),
        ("프로그램", "/market/v1/program-trading/days")]


def window(trade_date, since="", days=10):
    to = trade_date.replace("-", "")
    if since:
        return since, to
    d = datetime.strptime(to, "%Y%m%d") - timedelta(days=days)
    return d.strftime("%Y%m%d"), to


def fetch(client, code, fr, to):
    """한 종목 세 API. 기간 밖 행은 버린다. 돌려줌: [(구분, 행)]"""
    out = []
    for label, api in APIS:
        d = client.request("GET", api, {"mrkt_div_code": "J", "iscd": code, "from": fr, "to": to})
        x = d.get("data")
        rows = [x] if isinstance(x, dict) else (x or [])
        for r in rows:
            day = str(r.get("date") or "").strip()
            if fr <= day <= to:
                out.append((label, r))
    return out


def count_day(rows, trade_date):
    """거래일 행이 있는 종목 수(구분별) — 저장 확인용"""
    day = trade_date.replace("-", "")
    got = {}
    for code, label, r in rows:
        if str(r.get("date") or "").strip() == day:
            got.setdefault(label, set()).add(code)
    return {k: len(v) for k, v in got.items()}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("trade_date")
    ap.add_argument("--since", default="")
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--out", default="out")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--threads", type=int, default=8)
    a = ap.parse_args(argv)
    from .snapshot import targets
    for i in range(3):  # 종목정보 파일 받기가 가끔 시간 초과 — 세 번까지
        try:
            items = [c for c, _, kind, _ in targets("KR") if kind == "ST"]
            break
        except OSError:
            if i == 2:
                raise
            time.sleep(20)
    if a.limit:
        items = items[: a.limit]
    fr, to = window(a.trade_date, a.since, a.days)
    key, sec = os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", "")
    c = Meritz(key, sec, os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    at = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    t0, err, got = time.time(), [0], []

    def one(code):
        try:
            for label, r in fetch(c, code, fr, to):
                got.append((code, label, r))
        except (MeritzError, TransportError):
            err[0] += 1

    with ThreadPoolExecutor(max_workers=a.threads) as ex:
        list(ex.map(one, items))
    from .history import Multi
    tabs = {label: Table(api) for label, api in APIS}
    for code, label, r in sorted(got, key=lambda g: (g[0], g[1], str(g[2].get("date")))):
        tabs[label].add([("수집시각", at), ("종목코드", code), ("구분", label)], r)
    path = os.path.join(a.out, "03_투자자·프로그램", "KR_매일", a.trade_date[:4],
                        f"{a.trade_date}_투자자·프로그램.csv")
    m = Multi(list(tabs.values()))
    if len(m):
        m.save(path)
    n = count_day(got, a.trade_date)
    print(f"투자자·프로그램 KR {fr}~{to}: 종목 {len(items)} · 행 {len(m)} · 오류 {err[0]} · "
          f"거래일 행 있는 종목 {n} · {time.time() - t0:.0f}초")
    with open("FLOW_COUNT", "w") as f:
        f.write(f"{min(n.values()) if len(n) == len(APIS) else 0}/{len(items)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
