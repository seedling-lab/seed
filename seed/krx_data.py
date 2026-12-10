"""KRX Open API — 상장주식수·시가총액 일별(최근 3년) 수집. 유가증권·코스닥 일별매매정보에서 이 두 값만 뽑아 둔다.
(가격·거래량은 메리츠 일봉과 겹쳐 저장하지 않음. 상장폐지 종목 시세·2010년 이전은 사용자 결정으로 하지 않음.)
저장: seed자료/15_KRX/상장주식수_시가총액/연/연-월.csv  — 열: 기준일·시장·종목코드·종목명·소속부·상장주식수·시가총액
      seed자료/15_KRX/종목기본정보.csv — 현재 상장 종목의 상장일 등(실행 때마다 새로)
진행: seed자료/00_안내/진행/krx_v1.txt ('d\\t날짜' 한 줄씩). 인증키: KRX_API_KEY(비밀값). 로그엔 건수만."""
import argparse, csv, io, json, os, subprocess, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DEST = "seed:seed자료"
BASE = "https://data-dbg.krx.co.kr/svc/apis/sto/"
SVC = {"유가증권": "stk_bydd_trd", "코스닥": "ksq_bydd_trd"}
BASE_SVC = {"유가증권": "stk_isu_base_info", "코스닥": "ksq_isu_base_info"}
FROM = "20231201"
ROOT = "15_KRX"
PROG = "00_안내/진행/krx_v1.txt"
COLS = ["기준일", "시장", "종목코드", "종목명", "소속부", "상장주식수", "시가총액"]


def rclone_cat(remote):
    r = subprocess.run(["rclone", "cat", remote], capture_output=True)
    return r.stdout.decode("utf-8-sig", "replace") if r.returncode == 0 else None


class Krx:
    def __init__(self, key, gap=0.3, max_calls=3000):
        self.key, self.gap, self.max_calls, self.calls, self.status, self._last = key, gap, max_calls, 0, {}, 0.0

    def get(self, svc, d):
        if self.calls >= self.max_calls:
            raise RuntimeError("호출 한도")
        self.calls += 1
        w = self._last + self.gap - time.time()
        if w > 0:
            time.sleep(w)
        self._last = time.time()
        req = urllib.request.Request(f"{BASE}{svc}?basDd={d}", headers={"AUTH_KEY": self.key, "User-Agent": "seed"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    self.status[200] = self.status.get(200, 0) + 1
                    js = json.loads(r.read().decode("utf-8", "replace"))
                    for v in js.values():
                        if isinstance(v, list):
                            return v
                    return []
            except urllib.error.HTTPError as e:
                self.status[e.code] = self.status.get(e.code, 0) + 1
                if e.code < 500 or attempt == 3:
                    raise
            except OSError:
                if attempt == 3:
                    raise
            time.sleep(2 * (attempt + 1))
        return []


def wd_range(start, end):
    d = datetime.strptime(start, "%Y%m%d")
    e = datetime.strptime(end, "%Y%m%d")
    while d <= e:
        if d.weekday() < 5:
            yield d.strftime("%Y%m%d")
        d += timedelta(days=1)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="krx_out")
    ap.add_argument("--max-calls", type=int, default=3000)
    ap.add_argument("--start", default=FROM)
    ap.add_argument("--local", action="store_true")
    a = ap.parse_args(argv)
    key = os.environ.get("KRX_API_KEY", "").strip()
    if not key:
        print("KRX_API_KEY 없음"); return 1
    log = lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True)  # noqa: E731
    api = Krx(key, max_calls=a.max_calls)
    now = datetime.now(KST)
    yday = (now - timedelta(days=1)).strftime("%Y%m%d")
    ptxt = None if a.local else rclone_cat(f"{DEST}/{PROG}")
    done = {ln.strip() for ln in (ptxt or "").splitlines() if ln.strip()}
    todo = [d for d in wd_range(a.start, yday) if f"d\t{d}" not in done]
    log(f"받을 날짜 {len(todo)}개 (평일 기준, {a.start}~{yday})")
    months = {}   # 연-월 -> {(기준일,시장,종목코드): row}
    stat = {"날짜": 0, "휴장추정": 0, "행": 0, "실패": 0, "아직미제공": 0}

    def load_month(ym):
        if ym in months:
            return months[ym]
        rows = {}
        txt = None if a.local else rclone_cat(f"{DEST}/{ROOT}/상장주식수_시가총액/{ym[:4]}/{ym}.csv")
        for r in csv.DictReader(io.StringIO(txt)) if txt else []:
            rows[(r["기준일"], r["시장"], r["종목코드"])] = r
        months[ym] = rows
        return rows

    def flush():
        for ym, rows in months.items():
            p = os.path.join(a.out, ROOT, "상장주식수_시가총액", ym[:4], f"{ym}.csv")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=COLS)
                w.writeheader()
                for k in sorted(rows):
                    w.writerow(rows[k])
        pp = os.path.join(a.out, PROG)
        os.makedirs(os.path.dirname(pp), exist_ok=True)
        with open(pp, "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(done)) + "\n")
        if not a.local:
            r = subprocess.run(["rclone", "copy", a.out, DEST, "--transfers", "4", "--retries", "5"], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("드라이브 올리기 실패")
        log(f"  저장·올림 (호출 {api.calls})")

    try:
        for n, d in enumerate(todo):
            got = {}
            try:
                for mk, svc in SVC.items():
                    got[mk] = api.get(svc, d)
            except RuntimeError as e:
                log(f"  멈춤: {e}"); break
            except Exception as e:  # noqa: BLE001
                stat["실패"] += 1; log(f"  {d} 실패 {type(e).__name__}"); continue
            tot = sum(len(v) for v in got.values())
            if tot == 0:
                if d >= (now - timedelta(days=3)).strftime("%Y%m%d"):
                    stat["아직미제공"] += 1   # 최근 날짜는 아직 안 올라왔을 수 있어 끝났다고 적지 않음
                    continue
                done.add(f"d\t{d}"); stat["휴장추정"] += 1; continue
            rows = load_month(d[:4] + "-" + d[4:6])
            for mk, lst in got.items():
                for x in lst:
                    rows[(d, mk, x.get("ISU_CD", ""))] = {"기준일": f"{d[:4]}-{d[4:6]}-{d[6:]}", "시장": mk, "종목코드": x.get("ISU_CD", ""),
                                                           "종목명": x.get("ISU_NM", ""), "소속부": x.get("SECT_TP_NM", ""),
                                                           "상장주식수": x.get("LIST_SHRS", ""), "시가총액": x.get("MKTCAP", "")}
                    stat["행"] += 1
            done.add(f"d\t{d}"); stat["날짜"] += 1
            if stat["날짜"] % 60 == 0:
                flush()
        # 현재 상장 종목 기본정보(상장일 등)
        base = []
        try:
            last = [d for d in wd_range((now - timedelta(days=10)).strftime("%Y%m%d"), yday)][::-1]
            for mk, svc in BASE_SVC.items():
                for d in last:
                    lst = api.get(svc, d)
                    if lst:
                        for x in lst:
                            base.append({"기준일": d, "시장": mk, "표준코드": x.get("ISU_CD", ""), "종목코드": x.get("ISU_SRT_CD", ""),
                                         "종목명": x.get("ISU_NM", ""), "상장일": x.get("LIST_DD", ""), "증권구분": x.get("SECUGRP_NM", ""),
                                         "소속부": x.get("SECT_TP_NM", ""), "액면가": x.get("PARVAL", ""), "상장주식수": x.get("LIST_SHRS", "")})
                        break
            if base:
                p = os.path.join(a.out, ROOT, "종목기본정보.csv")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=list(base[0].keys()))
                    w.writeheader(); w.writerows(base)
        except Exception as e:  # noqa: BLE001
            log(f"  종목기본정보 실패 {type(e).__name__}")
        stat["기본정보행"] = len(base)
    finally:
        flush()
    stat["상태코드"] = api.status
    stat["실행호출"] = api.calls
    stat["남은날짜"] = len([d for d in wd_range(a.start, yday) if f"d\t{d}" not in done])
    log("요약 " + json.dumps(stat, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
