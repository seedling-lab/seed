import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from seed.flow_daily import window, fetch, count_day


def test_window():
    assert window("2026-12-07") == ("20261127", "20261207")
    assert window("2026-12-07", since="20261202") == ("20261202", "20261207")


class Fake:
    def __init__(self):
        self.calls = []

    def request(self, method, path, params):
        self.calls.append((path, params))
        return {"data": [{"date": "20261207", "x": 1}, {"date": "20261120", "x": 2}, {"date": "00000000"}]}


def test_fetch_keeps_only_window_and_three_apis():
    c = Fake()
    rows = fetch(c, "005930", "20261127", "20261207")
    assert len(c.calls) == 3 and all(p["from"] == "20261127" for _, p in c.calls)
    assert [lab for lab, _ in rows] == ["투자자", "투자자상세", "프로그램"]


def test_count_day():
    got = [("A", "투자자", {"date": "20261207"}), ("B", "투자자", {"date": "20261204"}), ("A", "프로그램", {"date": "20261207"})]
    assert count_day(got, "2026-12-07") == {"투자자": 1, "프로그램": 1}
