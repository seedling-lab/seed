"""보고서 수치 검증 게이트(합성 자료 — 실제 종목·가격 없음)."""
import copy

from seed.report_gate import check
from seed import report_v2


def base():
    P = [{"rank": i + 1, "code": f"{i + 1:06d}", "name": f"종목{i + 1}", "score": str(100 - i), "ax1": 90.0 - i, "ax2": 80.0,
          "bonus": None, "cells": ["1,000", "+1.0%", "—"], "days": 300} for i in range(20)]
    return {"asof": "2026-12-10", "plan": True, "n_universe": 800, "n_scored": 700, "n_excluded": 80, "picks": P, "H": 20,
            "track": [{"date": "2026-12-09", "days": 1, "n": 20, "mine": "−0.1%", "all": "+0.7%", "diff": "−0.8%", "up": "40%"}]}


def test_ok():
    assert check(base(), "2026-12-11")[0] == []


def test_stale_and_future():
    assert any("묵음" in x for x in check(base(), "2026-12-20")[0])
    assert any("뒤" in x for x in check(base(), "2026-12-09")[0])


def test_counts_units_order():
    for mut, word in [(lambda D: D.update(n_universe=50), "유동성"),
                      (lambda D: D.update(n_scored=900), "점수 산출"),
                      (lambda D: D["picks"].pop(), "상위 종목 수"),
                      (lambda D: D["picks"][3].update(score="150"), "범위"),
                      (lambda D: D["picks"][3].update(score="10"), "내림차순"),
                      (lambda D: D["picks"][2].update(code=D["picks"][1]["code"]), "중복"),
                      (lambda D: D["picks"][2].update(ax1=None, ax2=None), "모두 없는"),
                      (lambda D: D["track"][0].update(diff="+5.0%"), "불일치"),
                      (lambda D: D.update(asof="2026-12-12"), "주말")]:
        D = base()
        mut(D)
        bad, _ = check(D, "2026-12-14")
        assert any(word in x for x in bad), (word, bad)


def test_empty():
    assert check({}, "2026-12-11")[0]


def test_report_blocks_on_failure(monkeypatch):
    D = base()
    D["picks"][0]["score"] = "abc"
    h = report_v2.build_html("2026-12-11", D, fix=True)
    assert "검증 실패로 미수록" in h and "종목1" not in h
    import seed.report_gate as g
    monkeypatch.setattr(g, "check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("기본 동작에서 게이트 호출")))
    monkeypatch.delenv("REPORT_FIX", raising=False)
    try:
        report_v2.build_html("2026-12-11", copy.deepcopy(D))      # 기본(운영)은 게이트를 부르지 않음
    except AssertionError:
        raise
    except Exception:
        pass   # 합성 자료라 표 그리기 오류는 상관없음
