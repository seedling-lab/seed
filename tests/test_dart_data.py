import os
import tempfile
from seed import dart_data as d


def test_parse_period():
    assert d.parse_period("사업보고서 (2025.12)") == [(2025, "11011")]
    assert d.parse_period("[기재정정]반기보고서 (2025.06)") == [(2025, "11012")]
    assert d.parse_period("분기보고서 (2025.03)") == [(2025, "11013")]
    assert d.parse_period("분기보고서 (2025.09)") == [(2025, "11014")]
    assert d.parse_period("분기보고서 (2025.07)") == [(2025, "11013"), (2025, "11014")]
    assert d.parse_period("주요사항보고서(유상증자결정)") == []


def test_map_event():
    assert d.map_event("주요사항보고서(유상증자결정)")[0] == "piicDecsn"
    assert d.map_event("[기재정정]주요사항보고서(전환사채권발행결정)")[0] == "cvbdIsDecsn"
    assert d.map_event("주요사항보고서(유무상증자결정)")[0] == "pifricDecsn"  # 유상증자보다 먼저 맞아야 함
    assert d.map_event("주요사항보고서(회사분할합병결정)")[0] == "cmpDvmgDecsn"
    assert d.map_event("사업보고서 (2025.12)") is None


def test_conv_keeps_raw_values():
    r = d.conv_rows([{"corp_code": "1", "thstrm": "-", "frmtrm": "0", "rcept_dt": "20260102"}], {"종목코드": "A"}, "x", "2026-12-09")[0]
    assert r["당기"] == "-" and r["전기"] == "0"          # 없음('-')과 0 을 섞지 않는다
    assert r["접수일자"] == "2026-01-02" and r["종목코드"] == "A" and r["수집일"] == "2026-12-09"


def test_store_replace_moves_corrected_rows_to_history():
    with tempfile.TemporaryDirectory() as t:
        s = d.Store(t, local_only=True)
        old = [{"고유번호": "1", "사업연도": "2024", "접수번호": "A", "당기": "1"}, {"고유번호": "2", "사업연도": "2024", "접수번호": "B", "당기": "9"}]
        s.shards["정기보고서/배당/2024.csv"] = list(old)
        new = [{"고유번호": "1", "사업연도": "2024", "접수번호": "C", "당기": "2"}]
        s.replace("정기보고서/배당/2024.csv", "1", lambda r: r.get("사업연도") == "2024", new, "배당", "배당")
        rows = s.shards["정기보고서/배당/2024.csv"]
        assert {r["접수번호"] for r in rows} == {"B", "C"}      # 다른 회사는 그대로
        hist = s.shards["정정이력/배당.csv"]
        assert hist and hist[0]["접수번호"] == "A" and hist[0]["대체일"]
        # 같은 접수번호로 다시 받으면 이력이 늘지 않는다
        s.replace("정기보고서/배당/2024.csv", "1", lambda r: r.get("사업연도") == "2024", new, "배당", "배당")
        assert len(s.shards["정정이력/배당.csv"]) == 1


def test_store_union_dedups():
    with tempfile.TemporaryDirectory() as t:
        s = d.Store(t, local_only=True)
        a = [{"접수번호": "1", "보고자": "x", "수집일": "d1"}]
        assert s.union("지분/대량보유/2026.csv", a, "g") == 1
        assert s.union("지분/대량보유/2026.csv", [{"접수번호": "1", "보고자": "x", "수집일": "d2"}], "g") == 0  # 수집일만 다르면 같은 행
        s.flush(extra_files=())
        p = os.path.join(t, d.ROOT, "지분/대량보유/2026.csv")
        assert open(p, encoding="utf-8-sig").read().splitlines()[0].startswith("수집일")


def test_queue_and_resume():
    codes = ["000020", "000040"]
    done = {"company\t000020", "periodic\t000020|alotMatter"}
    q = d.build_queue(["company", "periodic"], codes, done, set(), tier_max=1)
    assert ("company", "000020", "") not in q and ("company", "000040", "") in q
    assert ("periodic", "000020", "alotMatter") not in q and ("periodic", "000040", "alotMatter") in q
    assert all(ep in {e for e, _, t in d.DS2 if t <= 1} for ds, c, ep in q if ds == "periodic")
    assert d.unit_key("events", "000020", "piicDecsn") == "events\t000020|piicDecsn"


def test_budget_stops():
    api = d.Api("k", gap=0, max_calls=2)
    api._wait(); api._wait()
    try:
        api._wait()
        assert False
    except d.Quota:
        pass


def test_fin_periods_skip_future_annual():
    from datetime import date
    ps = d.fin_periods(date(2026, 12, 9))
    assert (2026, "11011") not in ps and (2026, "11013") in ps and (2021, "11011") in ps


def test_prefetch_uses_cache_and_counts():
    from seed import dart_data as d
    api = d.Api("k", gap=0, max_calls=0)
    seen = []

    def fake(path, **params):
        api._wait()
        seen.append(params["n"])
        return b'{"status":"000","list":[]}'
    api._fetch = fake
    api.prefetch([("x.json", {"n": i}) for i in range(5)], workers=3)
    assert api.calls == 5
    st, rows, _ = api.json("x.json", n=3)
    assert st == "000" and api.calls == 5 and sorted(seen) == [0, 1, 2, 3, 4]
