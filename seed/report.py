"""매일·주간 분석 보고서 — 준비(빈 문서) · 합본 · PDF 만들기 · 지메일 발송.

드라이브 seed자료/10_분석/{연}/{날짜}/ 아래 구글 문서를 쓴다(워크플로가 rclone 으로 내려받고 올린다).
2026-12-02 2인 체제(벼리·가람). 나루는 보고서에서 빠짐.
  요약_국내 · 요약_미국               daily 가 09_요약 .md 를 구글 문서로 복사(가람 Studio 가 .md 를 못 읽음)
  벼리_분석 · 가람_분석               각자 메모 (서로 안 봄)
  합본                               GitHub 가 두 메모 + 일치 표(GitHub 자동)를 묶은 스냅샷
  가람_보고서                         가람이 합본(없으면 두 메모)을 읽고 정리한 보고서
  자동검증                            GitHub 가 가람 보고서 숫자를 원자료와 기계 대조(seed/verify.py)
  발송완료                            보낸 기록(중복 발송 방지)
핵심 신호는 두 AI 의견 일치: 둘 다 편입 = 편입(후보), 한쪽만 = 보류(seed/fallback.agreement).
각 문서 첫 줄 '상태: 작성 전' → 쓴 AI 가 '상태: 완료 HH:MM' 으로 바꾼다(완료 표식).

실행: python3 -m seed.report prep|merge|send --dir work [--date YYYY-MM-DD] [--sample]
"""
import argparse
import html
import json
import os
import re
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

KST = timezone(timedelta(hours=9))
DAYS = "월화수목금토일"
MEMOS = ["벼리_분석", "가람_분석"]
WHO = {"벼리_분석": "벼리", "가람_분석": "가람", "가람_보고서": "가람"}
DOCS = MEMOS + ["합본", "가람_보고서"]   # 작성 상태에 보이는 문서


def kind_of(day):
    wd = datetime.strptime(day, "%Y-%m-%d").weekday()
    return None if wd == 6 else ("주간" if wd == 5 else "매일")


def label(day):
    wd = datetime.strptime(day, "%Y-%m-%d").weekday()
    return f"{day} ({DAYS[wd]})"


FOCUS_HOW = {
    "벼리_분석": "숫자가 뜻하는 것(가격·거래·수급)과 공시 해석 — 숫자 되풀이 말고 해석, 다들 좋다고 할 때 빠진 위험",
    "가람_분석": "뉴스·거시 — 웹에서 직접 찾은 뉴스가 숫자를 설명하는지",
}
GUIDE = ("※ 쓰는 법: 문장 대신 표와 짧은 줄. 한 칸·한 줄은 25자 안쪽. 등락·변화·수익률·순매수는 오르면 +, 내리면 − (출력물에 색 없음). "
         "근거는 [국내요약 거래대금표]처럼 짧게.\n")


def templates(day, garam_oneline=True):
    """보고서 폴더의 빈 문서들. ※ 로 시작하는 줄은 안내(PDF 에 안 나옴). 2026-11-30 표 중심 새 형식.
    2026-12-01: 가람 문서 둘(가람_분석·가람_보고서)은 '상태: 작성 전' 한 줄만 — 가람이 Google Workspace Studio flow 로
    기존 문서 뒤에 완성본을 붙이고 첫 줄에 '상태: 완료'를 더하는 방식이라, 빈 틀 제목이 남으면 같은 제목이 두 번 읽힌다.
    (안내문은 Studio 지시문에 있다. garam_oneline=False 면 예전 전체 틀)"""
    k = kind_of(day)
    t = {}
    judge = ("| 시장 | 종목 | 코드 | 판단 | 이유 |\n|---|---|---|---|---|\n"
             "※ 시장 = 국내/미국. 판단 = 편입(새 종목) / 유지 / 빼기(관찰 중 종목). 국내 편입 3~5개, 미국 편입 2~3개. "
             "09_요약 '자동 후보 10'에서 먼저 고르고, 밖에서 고르면 이유 앞에 '후보 밖'. 관찰 목록 종목은 유지·빼기 중 하나.\n")
    for m in MEMOS:
        extra = ""
        if m == "벼리_분석":
            extra = ("\n## 공시 해석\n| 회사 | 공시 | 영향 | 한 줄 |\n|---|---|---|---|\n"
                     "※ 영향 = 긍정 / 부정 / 중립 / 유보(본문 미확인). 자사주=긍정·증자=부정처럼 제목만 보고 정하지 말고 규모·목적·조건을 보고 정한다. 3~5건.\n")
        if m == "가람_분석":
            extra = ("\n## 뉴스\n| 날짜 | 한 줄 | 시장 영향 | 출처 |\n|---|---|---|---|\n"
                     "※ 가람 몫은 뉴스: 웹 검색으로 직전 장 마감 뒤 ~ 지금(월요일은 주말 포함) 뉴스 5~10건을 직접 찾는다 — 연준·금리·물가, 환율, 유가, "
                     "반도체·AI, 09_요약에 나온 주요 종목·업종의 기업 뉴스, 국내 정책. 기사 문장은 옮기지 말고 자기 말로. 출처는 이름+링크. "
                     "웹 검색을 못 했으면 표 대신 '웹 검색 못 함' 한 줄.\n")
        lotto = ("\n## 로또\n| 번호 6개 | 고른 방식 |\n|---|---|\n※ 1~45, 겹치지 않게, 오락용.\n" if k == "주간" else "")
        weekly = ("※ 주간: 09_요약/KR·US/(연도)/주간/ 의 이번 주 '_주간요약.md'를 먼저 본다.\n" if k == "주간" else "")
        t[m] = (f"상태: 작성 전\n\n# {WHO[m]} {k} 분석 메모 — {label(day)}\n\n"
                f"※ 초점: {FOCUS_HOW[m]}.\n" + GUIDE +
                "※ 재료: 같은 폴더 '요약_국내'·'요약_미국' 문서(없으면 seed자료/09_요약 의 가장 최근 국내·미국 요약) — 맨 위 '한눈에', '관찰 목록', '자동 후보 10', 그 아래 표. "
                "종목 파일은 종목당 2개까지. 다른 AI 메모는 읽지 않는다. 모르는 것은 '미검증'.\n" + weekly +
                "※ 다 쓰면 첫 줄을 '상태: 완료 HH:MM' 으로. 이미 완료면 다시 하지 않는다.\n\n"
                "## 결론\n※ 2줄 이내.\n\n## 관찰 목록 판단\n" + judge +
                "\n## 근거·반대 의견\n※ 3~5줄. 한 줄에 하나.\n" + extra + lotto +
                "\n## 미검증\n※ 3줄 이내.\n")
    # 2026-12-02: 평일 벼리 메모 되살림(벼리 = Claude 예약, 매일). 2인 체제라 두 메모의 일치가 핵심 신호.
    cols = "| 항목 | 벼리 | 가람 |\n|---|---|---|\n"
    blank = "|  |  |  |"
    t["가람_보고서"] = (
        f"상태: 작성 전\n\n# seed {k} 분석 보고서 — {label(day)}\n\n" + GUIDE +
        "※ 지수 카드·시장 폭·업종·수급 막대·관찰 목록 성적·정정 상자는 GitHub 가 PDF 에 그려 넣으니 쓰지 않는다.\n"
        "※ 재료: 같은 폴더 '합본'(두 메모 + 일치 표). 합본이 없으면 벼리_분석·가람_분석. 숫자는 '요약_국내'·'요약_미국'. 완료 표시 없는 메모는 '(이름) 메모 없음'.\n"
        "※ 다 쓰면 첫 줄을 '상태: 완료 HH:MM' 으로.\n\n"
        "## 1. 한 줄 결론\n※ 2줄 이내.\n\n"
        "## 2. 오늘 볼 것\n| 무엇 | 왜 | 확인 방법 |\n|---|---|---|\n※ 3줄.\n\n"
        "## 3. 관찰 목록 판단\n| 시장 | 종목 | 코드 | 판단 | 고른AI | 이유 |\n|---|---|---|---|---|---|\n"
        "※ 합본의 '일치 표(GitHub 자동)'를 그대로 옮긴다. 둘 다 편입 = 편입, 한쪽만 = 보류(한 줄 이유). PDF·관찰 목록은 GitHub 일치 표를 쓴다.\n\n"
        "## 4. AI 의견 비교\n" + cols + "| 결론 " + blank[1:] + "\n| 근거 " + blank[1:] + "\n| 반대·위험 " + blank[1:] + "\n| 왜 그렇게 봤나 " + blank[1:] + "\n"
        "※ 의견이 갈린 칸은 앞에 ◆. '왜 그렇게 봤나' = 그 AI 가 무엇을 가장 무겁게 봤는지 한 줄.\n\n"
        "## 5. 뉴스\n| 날짜 | 한 줄 | 시장 영향 | 출처 |\n|---|---|---|---|\n※ 가람 메모의 뉴스 중 5건 안팎. 시장 영향 = 어떤 종목·업종에 + / − 인지 한 줄.\n\n"
        "## 6. 공시 해석\n| 회사 | 공시 | 영향 | 한 줄 |\n|---|---|---|---|\n※ 영향 = 긍정 / 부정 / 중립 / 유보. 제목만 보고 정하지 않는다(자사주라도 규모가 작으면 중립 등).\n\n"
        "## 7. 미검증\n※ 3줄 이내.\n"
        + ("\n## 8. 로또\n| AI | 번호 6개 | 방식 |\n|---|---|---|\n" if k == "주간" else ""))
    if garam_oneline:
        for n in ("가람_분석", "가람_보고서"):
            t[n] = "상태: 작성 전\n"
    return t


def read(d, name):
    for ext in (".txt", ".md"):
        p = os.path.join(d, name + ext)
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                return f.read()
    return ""


def status(text):
    head = "\n".join(text.strip().splitlines()[:3])
    m = re.search(r"상태\s*[:：]\s*(\S.*)", head)
    return m.group(1).strip() if m else ("내용 있음" if text.strip() else "없음")


def is_done(text):
    return status(text).startswith(("완료", "합본 완료"))


def body(text):
    """상태 줄과 안내 줄(※, 옛 괄호 안내)을 뺀 본문."""
    out = []
    for i, ln in enumerate(text.strip().splitlines()):
        if i < 10 and re.match(r"\s*상태\s*[:：]", ln):   # Studio 는 '작성 전' 줄 위에 '완료' 줄을 더함(사이에 빈 줄)
            continue
        if re.match(r"\s*(\\?\*\s*)?※", ln) or \
                re.match(r"\s*\((이 안내|가람이 '합본'|가람_보고서의 숫자|같은 폴더 '자동검증'|근거 표시는 짧게|숫자 표기)", ln):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def has_content(text):
    b = re.sub(r"^#.*$", "", body(text), flags=re.M)
    b = re.sub(r"^- (먼저 읽을 것|다른 AI 메모|다 쓰면|토요일 주간|주간 숫자는|가람 몫은 뉴스다|숫자\(지수|숫자 표기).*$", "", b, flags=re.M)
    b = re.sub(r"^\s*\|[\s|:\-]*\|\s*$", "", b, flags=re.M)           # 빈 표 줄·구분 줄
    b = re.sub(r"^\s*\|\s*(시장|항목|날짜|회사|위치|무엇|AI|번호 6개)\s*\|.*$", "", b, flags=re.M)  # 표 머리
    b = re.sub(r"^\s*\|\s*(결론|근거|반대·위험|왜 그렇게 봤나)\s*\|[\s|]*$", "", b, flags=re.M)  # 비교표 빈 줄
    b = b.replace("다 쓰면 첫 줄을 '상태: 완료 HH:MM' 으로.", "")
    return len(b.strip()) > 20


def build_merge(d, now):
    """합본 = 두 메모 + 일치 표(GitHub 자동). 가람 보고서(Studio ②)가 이 문서 하나만 읽으면 되게."""
    from seed import fallback
    parts = [f"상태: 합본 완료 {now} (이 시각 스냅샷)", ""]
    parts += ["# 일치 표 (GitHub 자동 — 두 메모의 관찰 목록 판단)", fallback.agreement_md(fallback.memos(d)), ""]
    for m in MEMOS:
        t = read(d, m)
        st = status(t)
        parts.append(f"# {WHO[m]} 메모 — {st}")
        parts.append(body(t) if has_content(t) else "의견 없음(메모 없음 또는 미완료)")
        parts.append("")
    return "\n".join(parts)


# 2026-12-02: 가람 보고서가 '완료'인데 내용이 없던 일(자료를 못 읽었다는 말과 '정보 없음'뿐) — 이런 보고서는 완료로 치지 않는다.
CANT = re.compile(r"(읽지 못|읽을 수 없|못 읽|접근(할 수 없|하지 못)|찾지 못|찾을 수 없|열지 못|열 수 없|확인하지 못하여|수행하지 못|자료(가)? 없)")
EMPTY_CELL = re.compile(r"^(정보 없음|자료 없음|없음|해당 없음|-|–|N/?A|\(?[가-힣]+ 메모 없음\)?|[가-힣]+ 메모 없음 / [가-힣]+ 메모 없음)$")


def filled_lines(v):
    """절 본문에서 실제 내용이 있는 줄 수(표 머리·구분 줄, '정보 없음'·'메모 없음' 같은 빈 값은 뺀다)"""
    n = 0
    for ln in v.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("※") or re.fullmatch(r"\|[\s|:\-]*\|", ln):
            continue
        if ln.startswith("|"):
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if cells and cells[0] in ("시장", "항목", "날짜", "회사", "무엇", "AI", "위치"):
                continue
            vals = [c for c in cells[1:] if c and not EMPTY_CELL.match(c)]
            n += bool(vals)
            continue
        ln = re.sub(r"^[-*•·\d.\s]+", "", ln)
        val = ln.split(":", 1)[1].strip() if ":" in ln[:12] else ln
        if val and not EMPTY_CELL.match(val):
            n += 1
    return n


def report_ok(text):
    """가람 보고서를 '완료'로 쳐도 되나: 완료 표시 + 결론이 실제 내용 + 내용 있는 절이 둘 이상."""
    if not (is_done(text) and has_content(text)):
        return False
    from seed.pdfview import pick, sections
    secs = sections(text)
    concl = pick(secs, "결론")
    if filled_lines(concl) == 0 or CANT.search(concl):
        return False
    filled = sum(filled_lines(pick(secs, k)) > 0 for k in ("오늘 볼 것", "관찰 목록 판단", "의견 비교", "뉴스", "공시"))
    return filled >= 2


CSS = """
@page { size: A4; margin: 16mm 15mm 18mm 15mm;
  @bottom-center { content: "seed 분석 보고서 · " counter(page) "/" counter(pages); font-size: 8pt; color: #888; } }
body { font-family: "Noto Sans CJK KR", "Noto Sans KR", sans-serif; font-size: 10pt; line-height: 1.55; color: #1a1a1a; }
h1 { font-size: 16pt; margin: 0 0 4pt; } h2 { font-size: 12pt; margin: 12pt 0 4pt; border-bottom: 1px solid #ccc; }
h3 { font-size: 10.5pt; margin: 8pt 0 2pt; }
table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin: 4pt 0; }
td, th { border: 1px solid #ccc; padding: 2pt 4pt; } th { background: #f2f2f2; }
.meta { font-size: 8.5pt; color: #444; } .tag { display: inline-block; padding: 0 5pt; border: 1px solid #c33; color: #c33; border-radius: 3pt; font-size: 8pt; }
.box { border: 1px solid #ddd; background: #fafafa; padding: 6pt 8pt; margin: 6pt 0; }
.foot { margin-top: 14pt; font-size: 8pt; color: #666; border-top: 1px solid #ddd; padding-top: 4pt; }
.page { page-break-before: always; }
.fix { border-color: #c33; background: #fff6f6; }
"""


def md(text):
    import markdown
    return markdown.markdown(text, extensions=["tables", "nl2br", "sane_lists"])


def summary_tables(summary_md, keep=("지수",)):
    """09_요약 마크다운에서 원하는 절만 뽑는다."""
    out, take = [], False
    for ln in summary_md.splitlines():
        if ln.startswith("## "):
            take = any(k in ln for k in keep)
        if take:
            out.append(ln)
    return "\n".join(out)


def tidy(text):
    """구글 문서 내보내기 흔적 정리: '* - 문장'·'  - \\- 문장' 같은 겹친 글머리표, '\\#' '\\-' '\\&' 이스케이프, 굵게 감싼 제목."""
    out = []
    for ln in text.splitlines():
        ln = re.sub(r"\\([#\-&*_\[\]~>.()])", r"\1", ln)
        ln = re.sub(r"^\*\*(#+\s.*?)\*\*\s*$", r"\1", ln.strip()) if ln.strip().startswith("**#") else ln
        m = re.match(r"^(\s*)([*\-•]\s+)+(.*)$", ln)
        if m:
            ln = m.group(1) + "- " + m.group(3)
        out.append(ln)
    return "\n".join(out)


def section(text, pat):
    """'## ...pat...' 제목부터 다음 '## ' 전까지"""
    m = re.search(r"^#+\s*[^\n]*(" + pat + r")[^\n]*\n(.*?)(?=^#+\s|\Z)", text, re.M | re.S)
    return m.group(2).strip() if m else ""


def corrections(d):
    """정정 상자: 자동검증 '틀림' (2026-12-02 나루 검증 없앰)"""
    a = section(read(d, "자동검증"), "틀림")
    return [f"{ln} <span class='meta'>(자동 대조)</span>" for ln in a.splitlines() if ln.startswith("- ")] if a else []


def build_html(day, trial, edition, d, summaries):
    k = kind_of(day) or "매일"
    rep, mer = read(d, "가람_보고서"), read(d, "합본")
    st = {n: status(read(d, n)) for n in DOCS}
    rows = "".join(f"<tr><td>{html.escape(n)}</td><td>{html.escape(v)}</td></tr>" for n, v in st.items())
    dates = " · ".join(f"{m} 요약 {html.escape(v)}" for m, v in summaries.get("dates", {}).items()) or "요약 없음"
    h = [f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>",
         f"<h1>seed {k} 분석 보고서 — {label(day)}</h1>",
         f"<div class='meta'>{'<span class=tag>시범</span> ' if trial else ''}판본 {edition} · 데이터: {dates} · "
         f"작성: 벼리·가람 · 정리: 가람 · 숫자: GitHub 자동 · 검증: 자동 대조</div>"]
    # 1페이지 맨 위: 국내·미국 '한눈에(자동)' — 지수·시장 폭·쏠림·수급·매크로
    glance = [summary_tables(x, keep=("한눈에",)) for x in summaries.get("md", []) if x]
    glance = [g.replace("## 한눈에 (자동)", "") .strip() for g in glance if g.strip()]
    if glance:
        names = list(summaries.get("dates", {}).keys())
        h.append("<div class='box'><b>한눈에 (GitHub 자동)</b>")
        for i, g in enumerate(glance):
            h.append(f"<h3>{html.escape(names[i]) if i < len(names) else ''}</h3>" + md(g))
        h.append("</div>")
    fix = corrections(d)
    if report_ok(rep):
        r = tidy(re.sub(r"^#\s.*\n", "", body(rep), count=1))
        # 정정 상자는 '1. 한 줄 결론' 바로 뒤(두 번째 절 앞)에
        m = re.search(r"^#+\s*2\.", r, re.M)
        box = ("<div class='box fix'><b>정정 사항 — 아래 본문보다 이것이 맞습니다</b>" + md("\n".join(fix)) + "</div>") if fix else ""
        if m and box:
            h.append(md(r[:m.start()]) + box + md(r[m.start():]))
        else:
            h.append(box + md(r))
    else:
        h.append("<div class='box'><b>가람 정리 없음</b> — 아래 합본(메모)으로 대신합니다.</div>")
        h.append(md(tidy(body(mer))) if mer.strip() else "<p>합본도 없음.</p>")
    # 검증: 요약만(전문은 드라이브)
    auto = read(d, "자동검증")
    h.append("<h2>검증 요약</h2>")
    head = next((ln for ln in auto.splitlines() if ln.startswith("대조 ")), "")
    h.append(md(f"- 자동 대조(GitHub): {head.replace('**', '')}" if head else "- 자동 대조: 없음"))
    h.append("<p class='meta'>검증 전문: 드라이브 10_분석/(날짜)/자동검증</p>")
    h.append("<p class='meta'>작성 상태: " + " · ".join(f"{html.escape(n)} {html.escape(v)}" for n, v in st.items()) + "</p>")
    h.append("<div class='foot'>투자 판단은 사용자가 합니다. 이 보고서는 종목 추천이 아니라 근거와 선택지입니다. "
             "시세 자료는 메리츠증권 이용 조건상 본인 투자 목적 전용(외부 공개 금지).</div></body></html>")
    return "\n".join(h), st


def to_pdf(html_text, path):
    from weasyprint import HTML
    HTML(string=html_text).write_pdf(path)


def first_line_conclusion(d):
    from seed import fallback
    t = body(fallback.build(d)[0])   # 가람 보고서가 쓸 만하면 그 결론, 아니면 자동 정리판 결론(출처 붙음)
    m = re.search(r"한 줄 결론[^\n]*\n+([^\n#]+)", t)
    # 가람 문서는 "  - \\- 문장" 처럼 글머리표가 겹쳐 내려옴 → 앞의 *, -, \\, 공백을 걷어 냄
    return re.sub(r"^[\s*\\\-•·]+", "", m.group(1)).strip() if m else ""


def auto_line(d):
    m = re.search(r"틀림 합계\s*(\d+)", read(d, "자동검증")) or re.search(r"틀림\s*(\d+)", read(d, "자동검증"))
    return f"자동 숫자 검증: 틀림 {m.group(1)}건 (자세한 것은 PDF)\n\n" if m else ""


def numbers_html(day, quant_mds, summary_mds):
    """12-02 사용자 결정: 보고서는 수치만. 퀀트 결과(12_퀀트) + 요약의 '한눈에' 만. AI 의견·뉴스 없음."""
    import markdown
    parts = []
    for t in quant_mds:
        parts.append(t)
    for t in summary_mds:
        m = re.search(r"(## 한눈에[^\n]*\n.*?)(?=\n## |\Z)", t, re.S)
        title = re.search(r"^# (.+)$", t, re.M)
        if m:
            note = ("> 지수는 시장 전체의 점수판입니다(−면 그날 전체가 내렸다). 신고가·신저가는 지난 1년 중 가장 비싸게·싸게 거래된 종목 수, "
                    "시장 폭은 오른 종목 수와 내린 종목 수입니다.\n\n")
            parts.append(f"# {title.group(1) if title else '시장 요약'}\n\n" + note + m.group(1).replace("## 한눈에 (자동)", "## 오늘 시장 한눈에 (자동)"))
    guide = ("**이 보고서는 이렇게 읽으세요.** 컴퓨터가 종목의 숫자를 계산해 순위를 매긴 기록입니다. 주문은 내지 않습니다. "
             "+는 올랐다·더 벌었다, −는 내렸다·덜 벌었다는 뜻입니다. 순서: " + ("① 국내 → ② 미국 → ③ 시장 전체 분위기. " if any("미국 수치" in q for q in quant_mds) else "① 국내 종목 → ② 시장 전체 분위기. ") +
             "각 표 위에 '이 표는 무엇인지' 한 줄 설명이 있습니다.")
    parts.insert(0, guide)
    body_html = "".join(markdown.markdown(x, extensions=["tables"]) + "<hr>" for x in parts)
    css = ("@page{size:A4;margin:12mm} body{font-family:'Noto Sans CJK KR',sans-serif;font-size:8.5pt}"
           "h1{font-size:13pt;margin:4px 0} h2{font-size:10.5pt;margin:10px 0 4px} table{border-collapse:collapse;width:100%}"
           "td,th{border:1px solid #999;padding:2px 4px;text-align:right} td:nth-child(2),th{text-align:center} hr{border:0;border-top:2px solid #333}")
    return f"<html><head><meta charset='utf-8'><style>{css}</style></head><body><h1>seed 수치 보고 {html.escape(label(day))}</h1>{body_html}</body></html>"


def send_mail(pdf, subject, text):
    user, pw = os.environ["GMAIL_ADDRESS"].strip(), os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = f"seed 보고서 <{user}>", user, subject
    msg.set_content(text)
    with open(pdf, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="pdf", filename=os.path.basename(pdf))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.send_message(msg)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["prep", "merge", "send", "sample"])
    ap.add_argument("--dir", default="work")
    ap.add_argument("--date", default=datetime.now(KST).strftime("%Y-%m-%d"))
    ap.add_argument("--trial", action="store_true")
    ap.add_argument("--summaries", default="", help="09_요약 md 파일들(쉼표)")
    ap.add_argument("--pdf", default="")
    ap.add_argument("--no-mail", action="store_true")
    ap.add_argument("--preview", action="store_true", help="PDF 맨 위에 '미리보기' 표시")
    ap.add_argument("--prev", default="", help="직전 발송완료.txt(빈 칸 연속 감시)")
    ap.add_argument("--quant", default="", help="12_퀀트 수치 md 파일들(쉼표) — 주면 수치만 보고서")
    ap.add_argument("--force", action="store_true", help="발송완료 기록이 있어도 다시 보냄")
    ap.add_argument("--layout", default="legacy", choices=["legacy", "v2", "v3"], help="수치 보고서 모양: legacy(기존 정상 운영판) / v2(개선판) / v3(선별 종목 중심)")
    ap.add_argument("--sellog", default="", help="v3 선별 기록 CSV(날짜·코드·이름·순위). 실제 발송 때만 오늘 기록을 덧붙임")
    ap.add_argument("--oos", default="", help="표본외 검증 결과 md(v2 의 Ⅴ에 사용)")
    a = ap.parse_args(argv)
    d = a.dir
    os.makedirs(d, exist_ok=True)
    now = datetime.now(KST).strftime("%H:%M")
    if not kind_of(a.date) and a.mode != "sample":
        print("일요일 — 보고서 없음")
        return 0

    if a.mode in ("prep", "merge"):  # 12-02: 수치만 보고 — AI 문서·합본 없음
        print(f"{a.mode}: 수치 보고 체제라 할 일 없음")
        return 0
    if a.mode == "prep":
        for name, text in templates(a.date).items():
            p = os.path.join(d, "new", name + ".txt")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        print(f"준비: {a.date} 빈 문서 {len(templates(a.date))}개")
        return 0

    if a.mode == "merge":
        p = os.path.join(d, "new", "합본.txt")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(build_merge(d, now))
        print("합본:", {m: status(read(d, m)) for m in MEMOS})
        return 0

    # send / sample
    if os.path.exists(os.path.join(d, "발송완료.txt")) and a.mode == "send" and not a.force:
        print("이미 보냄 — 중복 발송 안 함")
        return 0
    sm = [open(x, encoding="utf-8").read() for x in a.summaries.split(",") if x and os.path.exists(x)]
    qm = [open(x, encoding="utf-8").read() for x in a.quant.split(",") if x and os.path.exists(x)]
    if a.mode == "send":  # 12-02: 발송은 늘 수치만
        return send_numbers(a, d, qm, sm)
    dates = {}
    for x in a.summaries.split(","):
        mm = re.search(r"(\d{4}-\d{2}-\d{2})_(국내|미국)_요약", x)
        if mm and os.path.exists(x):
            dates[mm.group(2)] = mm.group(1)
    edition = "1"
    import json
    dash = {}
    for x in a.summaries.split(","):
        j = x[:-3] + ".json" if x.endswith(".md") else ""
        if j and os.path.exists(j):
            try:
                dd = json.load(open(j, encoding="utf-8"))
                dash[dd.get("market")] = dd
            except ValueError:
                pass
    try:
        from seed import pdfview
        html_text, st = pdfview.build(a.date, a.trial, edition, d, {"md": sm, "dates": dates}, dash.get("KR"), dash.get("US"),
                                      preview=a.preview)
    except Exception as e:  # 새 모양에서 문제가 나면 예전 모양으로라도 보낸다
        print("새 PDF 모양 실패 — 예전 모양으로:", repr(e))
        html_text, st = build_html(a.date, a.trial, edition, d, {"md": sm, "dates": dates})
    k = kind_of(a.date) or "매일"
    pdf = a.pdf or os.path.join(d, f"seed_{k}보고서_{a.date}.pdf")
    to_pdf(html_text, pdf)
    print("PDF:", pdf)
    if a.no_mail:
        return 0
    concl = first_line_conclusion(d)
    subj = f"[seed] {label(a.date)} {k} 분석 보고서" + (" (시범)" if a.trial else "") + (" (샘플)" if a.mode == "sample" else "")
    text = (f"{label(a.date)} {k} 분석 보고서입니다(PDF 첨부).\n\n" + (f"한 줄 결론: {concl}\n\n" if concl else "")
            + auto_line(d)
            + ("※ 가람 보고서가 발송 시각까지 완료되지 않았거나 내용이 비어 GitHub 자동 정리판으로 보냅니다(메모 출처 표시).\n\n"
               if not report_ok(read(d, "가람_보고서")) else "")
            + "작성 상태:\n" + "\n".join(f"- {n}: {v}" for n, v in st.items())
            + "\n\n원문: 구글 드라이브 seed자료/10_분석/" + a.date[:4] + "/" + a.date + "/\n"
            "투자 판단은 사용자가 합니다. 종목 추천이 아닙니다.\n")
    send_mail(pdf, subj, text)
    os.makedirs(os.path.join(d, "sent"), exist_ok=True)
    with open(os.path.join(d, "sent", "발송완료.txt"), "w", encoding="utf-8") as f:  # 뒤에서 멈춰도 중복 발송 안 되게 먼저
        json.dump({"보낸시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "판본": edition, "상태": st}, f, ensure_ascii=False)
    # 빈 칸 감시: 같은 AI 메모가 2번 연속 없으면 경고(수집일지 → 메일)
    warn = []
    prev = {}
    if a.prev and os.path.isfile(a.prev):
        try:
            prev = json.load(open(a.prev, encoding="utf-8")).get("상태", {})
        except (ValueError, OSError):
            prev = {}
    for n in MEMOS + ["가람_보고서"]:
        if not st.get(n, "").startswith("완료") and prev and not str(prev.get(n, "")).startswith("완료"):
            warn.append(f"{n} 2번 연속 없음")
    done = sum(st.get(n, "").startswith("완료") for n in MEMOS + ["가람_보고서"])
    with open("SUMMARY.json", "w", encoding="utf-8") as f:
        json.dump({"시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "작업": f"{k}보고서", "시장": "", "거래일": a.date,
                   "결과": "경고" if warn else "정상", "걸린초": "", "호출": "",
                   "내용": f"발송 · AI 작성 {done}/3" + ("" if report_ok(read(d, "가람_보고서")) else " · 자동 정리판") + (" · 시범" if a.trial else "") + (f" / 경고: {', '.join(warn)}" if warn else "")},
                  f, ensure_ascii=False)
    os.makedirs(os.path.join(d, "sent"), exist_ok=True)
    with open(os.path.join(d, "sent", "발송완료.txt"), "w", encoding="utf-8") as f:
        json.dump({"보낸시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "판본": edition, "상태": st}, f, ensure_ascii=False)
    print("메일 보냄:", subj)
    return 0


def numbers_v2(a, sm):
    """개선판(v2) HTML. 구조화 값(.json)이 없거나 읽을 수 없으면 예외 → 호출부가 기존 모양으로 되돌림."""
    from seed import report_v2
    first = [x for x in a.quant.split(",") if x][0]
    jp = os.path.splitext(first)[0] + ".json"
    with open(jp, encoding="utf-8") as fh:
        D = json.load(fh)
    oos = open(a.oos, encoding="utf-8").read() if a.oos and os.path.exists(a.oos) else ""
    kr = next((t for t in sm if "국내" in t[:120]), sm[0] if sm else "")
    return report_v2.build_html(a.date, D, kr, oos)


def numbers_v3(a, sm):
    """v3 HTML(투자를 고려할 종목 선별 보고). 실패하면 예외 → 호출부가 v2·기존 모양으로 되돌림.
    반환: (html, 오늘 선별 목록). 선별 기록(--sellog)은 읽기만 하고, 쓰기는 실제 발송 뒤 호출부가 한다."""
    from seed import report_v2, report_v3
    first = [x for x in a.quant.split(",") if x][0]
    with open(os.path.splitext(first)[0] + ".json", encoding="utf-8") as fh:
        D = json.load(fh)
    kr = next((t for t in sm if "국내" in t[:120]), sm[0] if sm else "")
    smd = report_v2.parse_summary(kr) if kr else None
    picks = D.get("picks", [])
    sel = report_v3.select(picks)
    log = report_v3.read_log(a.sellog)
    codes = [p["code"] for p, _ in sel]
    streak = report_v3.streaks(log, a.date, codes)
    drop = report_v3.dropped(log, a.date, set(codes), picks)
    try:  # 업종·주요 제품(참고용): 자료가 없거나 실패하면 그 줄만 빠진다
        from seed import profile
        extra = profile.load(codes)
    except Exception as e:  # noqa: BLE001
        print("업종·주요 제품 건너뜀:", type(e).__name__)
        extra = None
    return report_v3.render(D, sel, smd, extra=extra, streak=streak, drop=drop), sel


def send_numbers(a, d, qm, sm):
    k = kind_of(a.date) or "매일"
    pdf = a.pdf or os.path.join(d, f"seed_수치보고_{a.date}.pdf")
    html_text = None
    v3_sel = None
    if getattr(a, "layout", "legacy") == "v3":
        try:
            html_text, v3_sel = numbers_v3(a, sm)
        except Exception as e:  # noqa: BLE001 — v3 가 안 되면 v2 로
            print("선별 보고(v3) 실패 — v2 로:", repr(e))
            a.layout = "v2"
    if html_text is None and getattr(a, "layout", "legacy") == "v2":
        try:
            html_text = numbers_v2(a, sm)
        except Exception as e:  # noqa: BLE001 — 개선판이 안 되면 기존 정상 운영판으로
            print("개선판(v2) 실패 — 기존 모양으로:", repr(e))
    to_pdf(html_text or numbers_html(a.date, qm, sm), pdf)
    print("PDF:", pdf)
    if a.no_mail:
        return 0
    if not qm:
        print("수치 파일 없음 — 요약만 보냄")
    subj = f"[seed] {label(a.date)} 수치 보고" + (" (샘플)" if a.mode == "sample" else "")
    send_mail(pdf, subj, f"{label(a.date)} 수치 보고(PDF 첨부). " + ("국내·미국" if any("미국 수치" in q for q in qm) else "국내") + " 오늘 살펴볼 종목 20개, 점수의 과거 성적, 지난번 추천 기록.\n")
    if v3_sel is not None and a.sellog and not a.preview:
        from seed import report_v3
        report_v3.append_log(a.sellog, a.date, v3_sel)      # 메일을 보낸 뒤에만 기록(재실행하면 같은 날짜는 덮어씀)
        print("선별 기록:", a.sellog, len(v3_sel), "종목")
    os.makedirs(os.path.join(d, "sent"), exist_ok=True)
    st = {"수치": f"{len(qm)}개 시장"}
    with open(os.path.join(d, "sent", "발송완료.txt"), "w", encoding="utf-8") as f:
        json.dump({"보낸시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "판본": "수치", "상태": st}, f, ensure_ascii=False)
    with open("SUMMARY.json", "w", encoding="utf-8") as f:
        json.dump({"시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "작업": f"{k}보고서", "시장": "", "거래일": a.date,
                   "결과": "정상" if qm else "경고", "걸린초": "", "호출": "", "내용": f"수치 보고 발송 · 시장 {len(qm)}"}, f, ensure_ascii=False)
    print("메일 보냄:", subj)
    return 0


if __name__ == "__main__":
    sys.exit(main())
