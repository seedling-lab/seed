"""개선판(v2) 수치 보고서 — 구조화 값 → HTML. 값은 모두 가상(실제 종목·가격 아님)."""
import json
import os

from seed import report, report_v2


def _D():
    picks = []
    for i in range(1, 4):
        p = {"rank": i, "name": f"가상종목{i}", "code": f"00000{i}", "cells": ["1,000", "+1.0%", "−2.0%", "—", "—", "+0.5%", "−0.5%"],
             "score": str(100 - i), "days": 300, "ax1": 80, "ax2": 90, "bonus": None}
        if i == 1:
            p.update(ax1=None, ax2=100)  # 재무 축만
        if i == 2:
            p["prev"] = {"rank": 3, "score": 97.0}
        picks.append(p)
    return {"asof": "2026-01-02", "market": "KR", "plan": True, "plan_name": "x", "keys": ["hi52"], "weak": False,
            "cost": 0.3, "H": 20, "top_pct": 10, "n_universe": 100, "n_scored": 90, "n_excluded": 10, "picks": picks,
            "prev_date": "2026-01-01", "keep_n": 2,
            "new": [{"name": "가상종목3", "code": "000003", "close": "1,000", "rank": 3}],
            "exits": [{"name": "가상종목9", "code": "000009", "since": "2025-12-30", "days": 2, "ret": "+1.0%", "why": "기준 밖"}],
            "track": [{"date": "2026-01-01", "days": 1, "n": 3, "mine": "+0.3%", "all": "+0.1%", "diff": "+0.2%", "up": "60%"}],
            "track_most": 1,
            "perf": {"first": "2011-01-04", "last": "2025-10-20", "n": 10, "annual_top": "+8.0%", "annual_all": "+0.0%",
                     "per_top": "+0.8%", "per_all": "+0.2%", "per_exc": "+0.6%", "hit": "59%", "worst_top": "−10.0%",
                     "worst_all": "−15.0%", "recent_exc": "+1.0%", "recent_n": 5},
            "signals": []}


def test_cell_marks():
    assert "▲" in report_v2.cell("+1.0%")
    assert "▼" in report_v2.cell("−1.0%")
    assert "●" in report_v2.cell("+0.0%")
    assert "—" in report_v2.cell("—") and "▲" not in report_v2.cell("—")


def test_build_html_sections_and_title():
    h = report_v2.build_html("2026-01-02", _D(), "", "")
    for s in ["국내 주식시장 일일 수치 보고서", "시장 동향", "주요 관찰 종목", "관찰 종목 변동 현황", "관찰 종목 성과", "현행 평가모형 검증"]:
        assert s in h, s
    assert "신규" in h and "관찰 기간 부족으로 평가 유보" in h and "기간 분할 재검증" in h
    # 삭제하기로 한 문구·내부 용어가 남아 있지 않다
    for gone in ["이 보고서는 이렇게 읽으세요", "동전 던지기", "시장 전체의 점수판", "나루", "02_판정", "크기 미확인",
                 "이긴 회차 비율", "업종 이름을 찾지 못한", "Claude"]:
        assert gone not in h, gone


def test_score_basis_flag_for_single_axis():
    h = report_v2.build_html("2026-01-02", _D(), "", "")
    assert "단일(재무)" in h and "†" in h


def test_numbers_pass_through_unchanged():
    D = _D()
    h = report_v2.build_html("2026-01-02", D, "", "")
    # 부호는 ▲▼ 기호로 표시하고 숫자는 그대로 둔다(중복 표기 없음)
    for v in ["▲0.3%", "▲0.2%"]:
        assert v in h, v
    assert "▲+" not in h and "▼−" not in h


def test_send_numbers_falls_back_when_json_missing(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(report, "to_pdf", lambda h, p: got.update(h=h, p=p))
    monkeypatch.setattr(report, "numbers_html", lambda *a, **k: "<legacy/>")

    class A:
        date = "2026-01-02"; pdf = str(tmp_path / "x.pdf"); quant = str(tmp_path / "없음.md"); layout = "v2"; oos = ""
    try:
        report.send_numbers(A, str(tmp_path), [""], [""])
    except Exception:
        pass  # 이후 메일 단계는 시험 대상 아님
    assert got.get("h") == "<legacy/>"


def test_numbers_v2_reads_json(tmp_path):
    D = _D()
    md = tmp_path / "q_수치.md"; md.write_text("x", encoding="utf-8")
    (tmp_path / "q_수치.json").write_text(json.dumps(D, ensure_ascii=False), encoding="utf-8")

    class A:
        date = "2026-01-02"; quant = str(md); oos = ""
    h = report.numbers_v2(A, [""])
    assert "국내 주식시장 일일 수치 보고서" in h


def test_unknown_sector_code_label_and_eok_unit():
    assert report_v2.eok("30,800") == "+308"
    assert report_v2.eok("−12,345") == "−123"
    assert report_v2.eok("0") == "0"


def test_breadth_parses_flat_count_old_and_new():
    old = {"head": "전 종목 10개(주식 8) · 주식 상승 3 / 하락 3 / 거래 없음 1 · 주식 거래대금 합계 5억"}
    new = {"head": "전 종목 10개(주식 8) · 주식 상승 3 / 하락 3 / 거래 없음 1 / 보합 1 · 주식 거래대금 합계 5억"}
    assert report_v2.breadth_nums(old)["flat"] is None
    b = report_v2.breadth_nums(new)
    assert (b["total"], b["up"], b["dn"], b["halt"], b["flat"]) == (8, 3, 3, 1, 1)
    assert b["up"] + b["dn"] + b["halt"] + b["flat"] == b["total"]
