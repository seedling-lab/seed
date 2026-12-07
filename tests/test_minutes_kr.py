import csv
import os

from seed import minutes_kr as m


class Fake:
    def __init__(self, per=90):
        self.per = per
        self.calls = 0

    def request(self, method, path, p):
        self.calls += 1
        if path == m.DAYS:
            return {"data": [{"date": "20261207"}, {"date": "20261204"}]}
        i = int(p["tr_cont_key"]) if p.get("tr_cont") == "1" else 0
        rows = [{"cntg_hour": f"{9 * 10000 + k * 100:06d}", "stck_prpr": "1", "oprc": "1", "hprc": "1", "lprc": "1",
                 "cntg_vol": "1", "acml_vol": str(k), "tday_rltv": "100"} for k in range(self.per)]
        page = rows[i:i + 40]
        more = i + 40 < len(rows)
        return {"data": page, "tr_cont": "1" if more else "0", "tr_cont_key": str(i + 40)}


def nopull(rel, dest):
    pass


def test_universe_top_stock_and_etf_dedup():
    rows = [{"종목코드": "A", "종목명": "a", "종류": "ST", "누적거래대금": "5"},
            {"종목코드": "B", "종목명": "b", "종류": "ST", "누적거래대금": "9"},
            {"종목코드": "C", "종목명": "c", "종류": "EF", "누적거래대금": "7"},
            {"종목코드": "D", "종목명": "d", "종류": "EF", "누적거래대금": "1"},
            {"종목코드": "E", "종목명": "e", "종류": "XX", "누적거래대금": "99"}]
    assert m.pick_universe(rows, 1, 1) == [("B", "b"), ("C", "c")]
    assert [c for c, _ in m.pick_universe(rows, 5, 5)] == ["B", "A", "C", "D"]


def test_trade_date_and_fetch_pages():
    c = Fake(per=90)
    assert m.trade_date(c) == "20261207"
    assert len(m.fetch_day(c, "005930", "TJ")) == 90 and c.calls == 1 + 3


def test_save_and_rerun_replaces_same_key(tmp_path):
    out = str(tmp_path)
    c = Fake(per=50)
    n, per = m.run_code(c, "005930", "테스트", "20261207", out, pull=nopull)
    assert n == 100 and per == {"통합": 50, "KRX": 50}
    n2, _ = m.run_code(c, "005930", "테스트", "20261207", out, pull=nopull)  # 다시 돌려도 줄이 늘지 않음
    p = os.path.join(out, "13_분봉", "KR", "005930", "005930_2026-12_1분봉.csv")
    rows = list(csv.reader(open(p, encoding="utf-8-sig")))
    assert len(rows) == 1 + 100
    assert rows[0][:5] == ["종목코드", "종목명", "시장구분", "일자", "체결시간"]
    assert rows[1][3] == "2026-12-07"
