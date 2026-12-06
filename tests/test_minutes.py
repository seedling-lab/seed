import os
import time

from seed import minutes


class Fake:
    """날짜 내림차순 쪽을 주는 가짜 서버. days: 오래된→최근 날짜 목록, 하루 rows_per_day 줄, 쪽당 40줄."""

    def __init__(self, days, per=100):
        self.rows = []
        for d in sorted(days, reverse=True):
            for h in range(per, 0, -1):
                self.rows.append({"korea_date": d, "korea_hour": f"{h:06d}", "oprc": "1", "prpr": "1", "cntg_vol": "1"})
        self.calls = 0

    def request(self, method, path, p):
        self.calls += 1
        i = int(p["tr_cont_key"]) if p.get("tr_cont") == "1" else 0
        page = self.rows[i:i + 40]
        more = i + 40 < len(self.rows)
        return {"data": page, "tr_cont": "1" if more else "0", "tr_cont_key": str(i + 40)}


def nopull(rel, dest):
    pass


def csv_rows(out, sym, mon):
    p = os.path.join(out, "13_분봉", "US", sym, f"{sym}_{mon}_1분봉.csv")
    return open(p, encoding="utf-8-sig").read().splitlines()


def test_first_full_then_daily(tmp_path):
    out = str(tmp_path)
    days = ["20260226", "20260227", "20260302"]
    st = {}
    line = minutes.run_symbol(Fake(days), "SOXL", "AX", st, out, time.time() + 99, pull=nopull)
    assert st["full"] and st["newest"] == "20260302" and st["oldest"] == "20260226" and st["key"] == ""
    assert len(csv_rows(out, "SOXL", "2026-02")) == 1 + 200 and len(csv_rows(out, "SOXL", "2026-03")) == 1 + 100
    assert "끝까지 받음" in line
    # 다음 날: 새 하루가 생김 → 최근부터 이전 마지막 날까지만, 같은 날 줄은 겹치지 않음
    f2 = Fake(days + ["20260303"])
    minutes.run_symbol(f2, "SOXL", "AX", st, out, time.time() + 99, pull=nopull)
    assert st["newest"] == "20260303" and f2.calls < len(f2.rows) // 40
    assert len(csv_rows(out, "SOXL", "2026-03")) == 1 + 200


def test_budget_then_resume(tmp_path):
    out = str(tmp_path)
    f = Fake(["20260226", "20260227", "20260302"])
    st = {}
    minutes.run_symbol(f, "NVDA", "OQ", st, out, time.time() + 99, max_pages=3, pull=nopull)
    assert not st["full"] and st["key"] == "120" and st["newest"] == "20260302"
    minutes.run_symbol(f, "NVDA", "OQ", st, out, time.time() + 99, pull=nopull)
    assert st["full"] and st["oldest"] == "20260226"
    assert len(csv_rows(out, "NVDA", "2026-02")) == 1 + 200


def test_symbols_file():
    s = minutes.read_symbols()
    assert s[:3] == ["SOXL", "SOXS", "SOXX"] and "QQQ" in s and len(s) == len(set(s))


def test_error_keeps_resume_key(tmp_path, monkeypatch):
    monkeypatch.setattr(minutes, "RETRY_WAIT", 0)
    class Boom(Fake):
        def request(self, method, path, p):
            if self.calls >= 3:
                raise minutes.TransportError("x")
            return super().request(method, path, p)

    st = {}
    try:
        minutes.run_symbol(Boom(["20260226", "20260227"]), "AMZN", "OQ", st, str(tmp_path), time.time() + 99, pull=nopull)
    except minutes.TransportError:
        pass
    assert st["key"] == "120" and st["newest"] == "20260227" and not st.get("full")


def test_transport_hiccup_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(minutes, "RETRY_WAIT", 0)

    class Flaky(Fake):
        def request(self, method, path, p):
            self.n = getattr(self, "n", 0) + 1
            if self.n in (2, 3):
                raise minutes.TransportError("x")
            return super().request(method, path, p)

    st = {}
    minutes.run_symbol(Flaky(["20260226", "20260227"]), "AMZN", "OQ", st, str(tmp_path), time.time() + 99, pull=nopull)
    assert st["full"] and st["oldest"] == "20260226"
