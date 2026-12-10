"""텔레그램 후보 채널 검증(읽기만): 공개 미리보기(t.me/s)로 채널명·설명·최근 게시일·30일 게시 수·첨부 형태·기존 채널과의 중복을 잰다.
로그엔 채널 이름(공개 정보)과 건수만 찍고 글 본문은 찍지 않는다."""
import json, os, re, sys, time
from collections import Counter
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from seed.telegram import CONF, KST, fetch_html, parse_messages

CAND = {
    "lssec_official": "LS증권 리서치센터", "hanasmallcap": "하나증권 미래산업팀", "SmallCap": "유진투자증권 코스닥벤처팀",
    "sk_smallcap": "SK증권 스몰캡", "shsmallcap": "신한투자증권 혁신성장팀", "kb_smallcap": "KB증권 스몰캡",
    "Ibks_innovation_research": "IBK투자증권 기업분석", "skitteam": "SK증권 IT팀", "SKSCyclical": "SK증권 조선·방산",
    "meritzbae": "메리츠증권 조선·기계", "autoteamkorea": "한국투자증권 자동차팀", "shinhan_park": "신한투자증권 자동차·철강·비철",
    # 추가 확인 대상(공개 목록에서 찾은 후보)
    "semirae": "미래에셋증권 반도체(후보)", "bioksm": "미래에셋증권 제약·바이오(후보)", "ehdwl": "미래에셋증권 미디어컨텐츠(후보)",
    "DBsecTech": "DB증권 Tech(후보)", "SamsungChina": "삼성증권 글로벌소비재(후보)", "meritztelco": "메리츠증권 통신·미디어(후보)",
    "meritz_fnb": "메리츠증권 음식료·유통(후보)", "joonsungkim": "메리츠증권 자동차(후보)", "petrochem_wooho": "메리츠증권 화학·2차전지(후보)",
    "meritzmoon": "메리츠증권 에너지·건설(후보)", "seokokang": "신한 인터넷·게임(후보)", "YSKoreaSemi": "유안타증권 반도체(후보)",
}
DAYS = 30
MAXP = 8


def norm(s):
    return re.sub(r"[\s\W_]+", "", s or "")[:40]


def sigs(p):
    out = set()
    for u in p["links"]:
        if "t.me" not in u:
            out.add("u:" + re.sub(r"[?#].*$", "", u).rstrip("/"))
    first = (p["text"] or "").strip().split("\n")[0]
    if len(norm(first)) >= 12:
        out.add("t:" + norm(first))
    return out


def page(ch, before=None):
    url = f"https://t.me/s/{ch}" + (f"?before={before}" if before else "")
    html = fetch_html(url)
    return html, parse_messages(html)


def head(html):
    s = BeautifulSoup(html, "html.parser")
    t = s.select_one(".tgme_channel_info_header_title")
    d = s.select_one(".tgme_channel_info_description")
    cn = {x.select_one(".counter_type").get_text(strip=True): x.select_one(".counter_value").get_text(strip=True)
          for x in s.select(".tgme_channel_info_counter") if x.select_one(".counter_type")}
    return (t.get_text(strip=True) if t else ""), (d.get_text(" ", strip=True) if d else ""), cn


def crawl(ch, days=DAYS, maxp=MAXP):
    cut = datetime.now(timezone.utc) - timedelta(days=days)
    html, msgs = page(ch)
    info = head(html)
    allm = []
    pages = 0
    while msgs and pages < maxp:
        pages += 1
        allm += msgs
        old = [m for m in msgs if m["when"]]
        if old and min(m["when"] for m in old) < cut:
            break
        time.sleep(1)
        _, msgs = page(ch, before=min(m["id"] for m in msgs))
    return info, allm, pages


def main():
    ex = json.load(open(CONF, encoding="utf-8"))["channels"]
    print(f"[기존 채널 {len(ex)}개의 최근 글 서명 모으기]")
    corpus = {}
    for c in ex:
        try:
            _, ms = page(c["name"])
            _, ms2 = page(c["name"], before=min(m["id"] for m in ms)) if ms else (None, [])
        except Exception as e:  # noqa: BLE001
            print(f"  기존 {c['name']} 읽기 실패 {type(e).__name__}"); continue
        for m in ms + ms2:
            for s in sigs(m):
                corpus.setdefault(s, set()).add(c["name"])
        time.sleep(1)
    print(f"  서명 {len(corpus)}개")
    exnames = {c["name"].lower() for c in ex}
    print("\n[후보 검증]")
    for ch, label in CAND.items():
        if ch.lower() in exnames:
            print(f"- {ch}: 이미 등록된 채널"); continue
        try:
            (title, desc, cn), msgs, pages = crawl(ch)
        except Exception as e:  # noqa: BLE001
            print(f"- {ch} ({label}): 접속 실패 {type(e).__name__} {str(e)[:60]}"); continue
        if not msgs:
            print(f"- {ch} ({label}): 글 없음/미리보기 닫힘 · 이름 '{title}'"); continue
        now = datetime.now(timezone.utc)
        dated = [m for m in msgs if m["when"]]
        last = max(m["when"] for m in dated).astimezone(KST) if dated else None
        first = min(m["when"] for m in dated).astimezone(KST) if dated else None
        d30 = [m for m in dated if m["when"] > now - timedelta(days=30)]
        d7 = [m for m in dated if m["when"] > now - timedelta(days=7)]
        span = max(1, ((now - first).days) if first else 1)
        pdf = sum(1 for m in msgs if any(u.lower().split("?")[0].endswith(".pdf") for u in m["links"]))
        ph = sum(1 for m in msgs if m["photos"])
        doc = sum(1 for m in msgs if m["docs"])
        lk = sum(1 for m in msgs if any("t.me" not in u for u in m["links"]))
        txt = [len(m["text"]) for m in msgs]
        shared = Counter()
        n_sig = 0
        for m in msgs:
            ss = sigs(m)
            if ss:
                n_sig += 1
                hit = set().union(*[corpus.get(s, set()) for s in ss])
                if hit:
                    shared.update(hit)
        dup = sum(1 for m in msgs if sigs(m) and any(corpus.get(s) for s in sigs(m)))
        print(f"- {ch} ({label}) · 채널명 '{title}' · 구독자 {cn.get('subscribers', '?')}")
        print(f"    설명: {desc[:110]}")
        print(f"    최근 글 {last.strftime('%Y-%m-%d %H:%M') if last else '?'} · 읽은 글 {len(msgs)}개({pages}쪽, 가장 오래된 {first.strftime('%m-%d') if first else '?'}) · 7일 {len(d7)}개 · 30일 {len(d30)}개 · 하루 평균 {len(msgs)/span:.1f}개")
        print(f"    형태: 본문평균 {sum(txt)//max(1,len(txt))}자 · 그림 글 {ph} · PDF링크 글 {pdf} · 외부링크 글 {lk} · 앱전용파일 글 {doc}")
        print(f"    기존 채널과 같은 글(링크·제목 서명): {dup}/{len(msgs)}개" + (f" · 많이 겹친 채널 {dict(shared.most_common(3))}" if shared else ""))
        time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
