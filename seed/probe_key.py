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
    if m:
        import datetime as dt
        days = [dt.date(2025, 1, 1) + dt.timedelta(days=7 * i) for i in range(0, 99)]
        days = [x for x in days if x < dt.date(2026, 12, 1)]
        tg = ["20260904", "20260604", "20260304", "20251204"] + [x.strftime("%Y%m%d") for x in days]
        for tgt in tg:
            k2 = k.replace(m.group(0), tgt, 1)
            try:
                d2 = c.request("GET", PATH, dict(base, tr_cont="1", tr_cont_key=k2))
                r2 = d2.get("data") or []
                ds = sorted({r.get("korea_date") for r in r2})
                hs = sorted({r.get("korea_hour") for r in r2})
                print(f"열쇠 날짜 {tgt}로 바꿈 → {len(r2)}건 · 날짜 {ds[:1]}~{ds[-1:]} · 시각 {hs[:1]}~{hs[-1:]}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"열쇠 날짜 {tgt}로 바꿈 → 오류 {getattr(e, 'code', type(e).__name__)}", flush=True)


if __name__ == "__main__":
    main()
