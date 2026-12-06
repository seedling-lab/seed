"""분봉 최대 개수·기간 실측 (12-06). 로그엔 건수·시각 범위만(시세 값 없음).
실행: python3 -m seed.probe_minutes
"""
import os
import time

from .meritz import Meritz, MeritzError, TransportError

CASES = [
    ("국내 삼성전자 KRX", "/market/v1/candles/minutes", {"mrkt_div_code": "J", "iscd": "005930", "hour_cls_code": "60"}),
    ("국내 삼성전자 통합", "/market/v1/candles/minutes", {"mrkt_div_code": "TJ", "iscd": "005930", "hour_cls_code": "60"}),
    ("국내 삼성전자 NXT", "/market/v1/candles/minutes", {"mrkt_div_code": "NJ", "iscd": "005930", "hour_cls_code": "60"}),
    ("국내 삼성전자 KRX 과거일지정", "/market/v1/candles/minutes", {"mrkt_div_code": "J", "iscd": "005930", "hour_cls_code": "60", "from": "20261201", "to": "20261201"}),
    ("미국 AAPL", "/market/v1/overseas/candles/minutes", {"mrkt_div_code": "OV", "mrkt_cls_code": "OQ", "iscd": "AAPL", "dely_rltm_cls_code": "0", "hour_cls_code": "60"}),
    ("미국 AAPL 과거일지정", "/market/v1/overseas/candles/minutes", {"mrkt_div_code": "OV", "mrkt_cls_code": "OQ", "iscd": "AAPL", "dely_rltm_cls_code": "0", "hour_cls_code": "60", "from": "20261201", "to": "20261201"}),
]
TIME_KEYS = ("cntg_hour", "korea_hour", "hour")
DATE_KEYS = ("date", "korea_date", "stck_bsop_date", "bsop_date")


def val(r, keys):
    for k in keys:
        v = str(r.get(k) or "").strip()
        if v:
            return v
    return ""


def main():
    key, secret = os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", "")
    c = Meritz(key, secret, os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.11)
    c.token()
    for label, path, params in CASES:
        try:
            sizes = []
            rows = c.get_pages(path, params, max_pages=500, stop=lambda p: sizes.append(len(p)) or False)
        except (MeritzError, TransportError) as e:
            print(f"{label}: 오류 {getattr(e, 'code', type(e).__name__)}", flush=True)
            continue
        ts = [val(r, TIME_KEYS) for r in rows]
        ds = [val(r, DATE_KEYS) for r in rows]
        days, prev = 1 if rows else 0, None
        per = []
        cnt = 0
        for t in ts:
            if prev is not None and t > prev:  # 내림차순 목록에서 시각이 커지면 다음(더 과거) 날
                per.append(cnt)
                cnt = 0
                days += 1
            cnt += 1
            prev = t
        per.append(cnt) if rows else None
        dr = f" · 날짜 {min(d for d in ds if d)}~{max(ds)}" if any(ds) else " · 날짜 칸 없음"
        print(f"{label}: {len(rows)}건 · {len(sizes)}쪽(쪽당 {sizes[0] if sizes else 0}) · 첫 행 {ts[0] if ts else ''} 마지막 행 {ts[-1] if ts else ''}"
              f" · 날 수 {days} · 날별 건수 {per[:12]}{dr}", flush=True)
    print("끝", flush=True)


if __name__ == "__main__":
    main()
