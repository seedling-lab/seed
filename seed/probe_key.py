"""분봉 연속조회 열쇠(tr_cont_key) 모양과, 열쇠의 날짜를 바꿔 과거로 바로 갈 수 있는지 시험. 값은 찍지 않고 모양·날짜만."""
import os
import re

from .meritz import Meritz

PATH = "/market/v1/overseas/candles/minutes"


def shape(k):
    return re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "a", k))


def main():
    c = Meritz(os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", ""),
               os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.11)
    c.token()
    base = {"mrkt_div_code": "OV", "mrkt_cls_code": "OQ", "iscd": "AAPL", "dely_rltm_cls_code": "0", "hour_cls_code": "60"}
    d = c.request("GET", PATH, base)
    rows = d.get("data") or []
    k = d.get("tr_cont_key", "")
    print(f"첫 쪽 {len(rows)}건 · tr_cont {d.get('tr_cont')} · 열쇠 길이 {len(k)} · 모양 {shape(k)}", flush=True)
    print("열쇠 속 날짜 모양 후보:", re.findall(r"20\d{6}", k), flush=True)
    print("행 칸:", sorted(rows[0].keys()) if rows else [], flush=True)
    dates = sorted({r.get("korea_date") for r in rows})
    print("첫 쪽 날짜:", dates, flush=True)
    # 열쇠 속 날짜(있다면)를 90일 전으로 바꿔 요청
    m = re.search(r"20\d{6}", k)
    if not m:
        return
    import datetime as dt

    def has(day):  # 그 날부터 평일 3일 중 하루라도 자료가 있으면 (날짜, 건수)
        x, tried = day, 0
        while tried < 3:
            if x.weekday() < 5:
                tried += 1
                try:
                    r = c.request("GET", PATH, dict(base, tr_cont="1", tr_cont_key=k.replace(m.group(0), x.strftime("%Y%m%d"), 1))).get("data") or []
                except Exception:  # noqa: BLE001
                    r = []
                if r:
                    return sorted({q.get("korea_date") for q in r})[0], len(r)
            x += dt.timedelta(days=1)
        return None

    lo, hi = dt.date(2025, 12, 5), dt.date(2026, 3, 5)  # lo: 없음 확인, hi: 있음 확인
    while (hi - lo).days > 1:
        mid = lo + (hi - lo) / 2
        h = has(mid)
        print(f"  {mid} → {'있음 ' + str(h) if h else '없음'}", flush=True)
        lo, hi = (lo, mid) if h else (mid, hi)
    h = has(hi)
    print(f"가장 먼 자료: 열쇠 날짜 {hi} 근처 · 첫 쪽 {h}", flush=True)
    for lab, d in (("3개월 전", dt.date(2026, 9, 4)), ("6개월 전", dt.date(2026, 6, 4)), ("9개월 전", dt.date(2026, 3, 4))):
        print(f"{lab}({d}) → {has(d)}", flush=True)


if __name__ == "__main__":
    main()
