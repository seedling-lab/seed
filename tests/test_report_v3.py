"""보고서 v3: 선별·가격 수준·연속 선별 기록(합성 자료 — 실제 종목·가격 없음)."""
from seed import report_v3 as r


def pick(rank, code="000001", cells=None, **kw):
    p = {"rank": rank, "code": code, "name": f"종목{rank}", "score": "90", "days": 4000,
         "cells": cells or ["1,000", "+1.0%", "+5.0%", "+10.0%", "−5.0%", "+3.0%", "+2.0%"], "ax1": 90, "ax2": 85, "bonus": None}
    p.update(kw)
    return p


def test_pct_unicode_minus():
    assert r.pct("−0.5%") == -0.5 and r.pct("+5.8%") == 5.8 and r.pct("—") is None


def test_select_needs_three_pros_and_no_cons():
    good = pick(1)
    weak = pick(2, "000002", cells=["1,000", "−1.0%", "−1.0%", "+1.0%", "−20.0%", "−3.0%", "−2.0%"])
    short = pick(3, "000003", days=100)
    assert [p["code"] for p, _ in r.select([good, weak, short])] == ["000001"]
    assert r.select([weak]) == []


def test_select_caps_at_five_and_empty_ok():
    ps = [pick(i + 1, f"{i + 1:06d}") for i in range(8)]
    assert len(r.select(ps)) == 5
    assert r.select([]) == []


def test_levels_scale_with_volatility_and_clamp():
    lo = r.levels(pick(1, px=10000.0, vol20=0.5))
    hi = r.levels(pick(1, px=10000.0, vol20=5.0))
    mid = r.levels(pick(1, px=10000.0, vol20=2.0))
    assert lo["stop_pct"] == r.STOP_MIN and hi["stop_pct"] == r.STOP_MAX
    assert mid["stop_pct"] == 8.0 and abs(mid["target_pct"] - 12.0) < 1e-9
    assert mid["stop"] == 10000 * 0.92 and abs(mid["target"] - 11200) < 1e-6
    assert r.levels(pick(1)) is None            # 변동성 값이 없으면 만들지 않음


def test_price_condition_for_high_gap():
    p = pick(1, cells=["1,000", "+1.0%", "+5.0%", "+10.0%", "−25.0%", "+3.0%", "+2.0%"], hi52_px=1333.0)
    e = r.evaluate(p)
    assert r.price_conditions(p, e) == ["종가 1,133원 이상(52주 고점 −15% 이내)"]


def test_streak_and_drop(tmp_path):
    f = str(tmp_path / "log.csv")
    a, b, c = pick(1, "000001"), pick(2, "000002"), pick(3, "000003")
    r.append_log(f, "2026-12-08", [(a, {}), (b, {})])
    r.append_log(f, "2026-12-09", [(a, {}), (c, {})])
    r.append_log(f, "2026-12-09", [(a, {}), (c, {})])        # 재실행해도 중복 없음
    log = r.read_log(f)
    assert len([x for x in log if x["date"] == "2026-12-09"]) == 2
    assert r.streaks(log, "2026-12-10", ["000001", "000003", "000009"]) == {"000001": 3, "000003": 2, "000009": 1}
    d = r.dropped(log, "2026-12-10", {"000001"}, [pick(3, "000003", cells=["1,000", "−1.0%", "−9.0%", "+1.0%", "−40.0%", "−3.0%", "−2.0%"])])
    assert d == [{"name": "종목3", "code": "000003", "days": 1, "why": "52주 고점 대비 -40.0%로 낙폭 큼 · 외국인·기관 20일 동반 순매도 · 20일 -9.0% 하락"}]
    assert r.dropped([], "2026-12-10", set(), []) == []     # 어제 기록이 없으면 해제 칸 없음


def test_render_has_sections():
    sel = r.select([pick(1, px=1000.0, vol20=2.0)])
    html = r.render({"asof": "2026-12-10"}, sel, None, streak={"000001": 3}, drop=[{"name": "A", "code": "1", "days": 2, "why": "x"}])
    assert "3일째 선별" in html and "진입가" in html and "선별 해제" in html
    assert "<h2 class='m'>투자를 고려할 종목 1개</h2>" in html


def test_numbers_v3_end_to_end(tmp_path):
    """report.numbers_v3: 수치 json → 선별 → HTML, 선별 기록은 읽기만(쓰기는 발송 뒤)."""
    import json
    from types import SimpleNamespace
    from seed import report
    D = {"asof": "2026-12-10", "picks": [pick(1, px=1000.0, vol20=2.0), pick(2, "000002", px=2000.0, vol20=1.0)]}
    (tmp_path / "kr.json").write_text(json.dumps(D), encoding="utf-8")
    log = tmp_path / "log.csv"
    r.append_log(str(log), "2026-12-09", [(pick(1), {})])
    a = SimpleNamespace(quant=str(tmp_path / "kr.md"), date="2026-12-10", sellog=str(log))
    h, sel = report.numbers_v3(a, [])
    assert [p["code"] for p, _ in sel] == ["000001", "000002"]
    assert "2일째 선별" in h and "오늘 신규" in h and "진입가" in h
    assert len(r.read_log(str(log))) == 1          # 읽기만 했으므로 기록은 그대로


def test_profile_pure_functions():
    from seed import profile
    assert profile.sector_text("58221", {}) == "업종코드 58221"
    assert profile.sector_text("58221", {"58221": "응용 소프트웨어 개발 및 공급업"}) == "업종: 응용 소프트웨어 개발 및 공급업"
    assert profile.sector_text("", {}) == ""
    xml = "<P>[부문별 주요 제품] 부문 주요제품 IT부문 소프트웨어 개발 광고부문 온라인 광고 (1) 영업개황 ...</P>"
    out = profile.product_text(xml)
    assert out.startswith("주요 제품: IT부문") and "영업개황" not in out
    assert profile.product_text("<P>없음</P>") == ""
