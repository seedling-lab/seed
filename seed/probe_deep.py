"""미국 1분봉이 얼마나 과거까지 내려오는지 끝까지 재기 (12-06). 로그엔 날짜·건수만.
분봉 API 에는 날짜 지정 칸이 없어 '최근부터 쪽을 넘겨 가며' 과거로 간다.
실행: python3 -m seed.probe_deep [심볼=AAPL] [거래소=OQ] [최대분=40]
"""
import os
import sys
import time
from collections import Counter

from .meritz import Meritz, MeritzError, TransportError


def main():
    sym = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    ex = sys.argv[2] if len(sys.argv) > 2 else "OQ"
    budget = float(sys.argv[3]) * 60 if len(sys.argv) > 3 else 2400
    c = Meritz(os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", ""),
               os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    c.token()
    base = {"mrkt_div_code": "OV", "mrkt_cls_code": ex, "iscd": sym, "dely_rltm_cls_code": "0", "hour_cls_code": "60"}
    per, n, pages, p, t0, retry = Counter(), 0, 0, dict(base), time.time(), 0
    last_log = 0
    why = "끝"
    while True:
        try:
            d = c.request("GET", "/market/v1/overseas/candles/minutes", p)
        except (MeritzError, TransportError) as e:
            retry += 1
            if retry > 5:
                why = f"오류 {getattr(e, 'code', type(e).__name__)}"
                break
            time.sleep(5)
            continue
        retry = 0
        pages += 1
        for r in d.get("data") or []:
            day = str(r.get("korea_date") or r.get("date") or "").strip()
            per[day] += 1
            n += 1
        if str(d.get("tr_cont", "0")) != "1":
            why = "서버가 더 없다고 함"
            break
        if time.time() - t0 > budget:
            why = "시간 제한으로 멈춤"
            break
        p = dict(base, tr_cont="1", tr_cont_key=d.get("tr_cont_key", ""))
        if pages - last_log >= 1000:
            last_log = pages
            ds = sorted(k for k in per if k)
            print(f"  … {pages}쪽 · {n}건 · 가장 오래된 날 {ds[0] if ds else ''}", flush=True)
    ds = sorted(k for k in per if k)
    print(f"{sym} 1분봉: {n}건 · {pages}쪽 · {len(ds)}일 · {ds[0] if ds else ''} ~ {ds[-1] if ds else ''} · {why} · {time.time() - t0:.0f}초", flush=True)
    import datetime
    for lab, back in (("3개월", 91), ("6개월", 182), ("9개월", 273), ("12개월", 365)):
        tgt = (datetime.date(2026, 12, 6) - datetime.timedelta(days=back)).strftime("%Y%m%d")
        near = [k for k in ds if k <= tgt]
        k = near[-1] if near else ""
        print(f"{lab} 전({tgt}) 이하 가장 가까운 날: {k or '없음'} · 그날 {per[k] if k else 0}건", flush=True)
    months = Counter(k[:6] for k in ds)
    print("월별 일수:", dict(sorted(months.items())), flush=True)


if __name__ == "__main__":
    main()
