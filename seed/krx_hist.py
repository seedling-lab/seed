"""KRX Open API — 과거 일별매매정보 전체 열(2010-01 ~ 2023-11) 수집. 검증용 자료 보완(12-11 사용자 승인).
목적: 그날 상장돼 있던 모든 종목(뒤에 상장폐지된 종목 포함)의 시세·상장주식수·시가총액을 남겨 생존 편향과 시가총액 근사를 없앤다.
가격은 KRX 원값(수정주가 아님). 운영 수집기(krx_data.py)·일일 수집·예약은 건드리지 않는다.
저장: seed자료/15_KRX/일별매매_과거/연/연-월.csv — KRX 응답 열 그대로 + 시장
진행: seed자료/00_안내/진행/krx_hist_v1.txt ('d\\t날짜'). 인증키: KRX_API_KEY(비밀값). 로그엔 건수만."""
import argparse, csv, io, json, os, subprocess, sys, time

from seed.krx_data import DEST, SVC, Krx, rclone_cat, wd_range

ROOT = "15_KRX/일별매매_과거"
PROG = "00_안내/진행/krx_hist_v1.txt"
START, END = "20100104", "20231130"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="krxh_out")
    ap.add_argument("--max-calls", type=int, default=9000)
    ap.add_argument("--start", default=START)
    ap.add_argument("--end", default=END)
    ap.add_argument("--local", action="store_true")
    a = ap.parse_args(argv)
    key = os.environ.get("KRX_API_KEY", "").strip()
    if not key:
        print("KRX_API_KEY 없음"); return 1
    log = lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True)  # noqa: E731
    api = Krx(key, max_calls=a.max_calls)
    ptxt = None if a.local else rclone_cat(f"{DEST}/{PROG}")
    done = {ln.strip() for ln in (ptxt or "").splitlines() if ln.strip()}
    todo = [d for d in wd_range(a.start, a.end) if f"d\t{d}" not in done]
    log(f"받을 날짜 {len(todo)}개 ({a.start}~{a.end})")
    months, cols = {}, ["시장"]
    stat = {"날짜": 0, "휴장추정": 0, "행": 0, "실패": 0, "종목코드수": 0}
    codes = set()

    def load_month(ym):
        if ym not in months:
            rows = {}
            txt = None if a.local else rclone_cat(f"{DEST}/{ROOT}/{ym[:4]}/{ym}.csv")
            for r in csv.DictReader(io.StringIO(txt)) if txt else []:
                rows[(r.get("BAS_DD", ""), r.get("시장", ""), r.get("ISU_CD", ""))] = r
                for c in r:
                    if c not in cols:
                        cols.append(c)
            months[ym] = rows
        return months[ym]

    def flush():
        for ym, rows in months.items():
            p = os.path.join(a.out, ROOT, ym[:4], f"{ym}.csv")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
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
        log(f"  저장·올림 (호출 {api.calls}, 날짜 {stat['날짜']})")

    try:
        for d in todo:
            got = {}
            try:
                for mk, svc in SVC.items():
                    got[mk] = api.get(svc, d)
            except RuntimeError as e:
                log(f"  멈춤: {e}"); break
            except Exception as e:  # noqa: BLE001
                stat["실패"] += 1; log(f"  {d} 실패 {type(e).__name__}"); continue
            if sum(len(v) for v in got.values()) == 0:
                done.add(f"d\t{d}"); stat["휴장추정"] += 1; continue
            rows = load_month(d[:4] + "-" + d[4:6])
            for mk, lst in got.items():
                for x in lst:
                    r = {"시장": mk, **{k: v for k, v in x.items() if not isinstance(v, (list, dict))}}
                    for c in r:
                        if c not in cols:
                            cols.append(c)
                    rows[(r.get("BAS_DD", d), mk, r.get("ISU_CD", ""))] = r
                    codes.add(r.get("ISU_CD", ""))
                    stat["행"] += 1
            done.add(f"d\t{d}"); stat["날짜"] += 1
            if stat["날짜"] % 120 == 0:
                flush()
                months.clear()   # 메모리 아끼기: 올린 달은 비움(같은 달을 다시 만나면 드라이브에서 읽음)
    finally:
        flush()
    stat["종목코드수"] = len(codes)
    stat["상태코드"] = api.status
    stat["실행호출"] = api.calls
    stat["남은날짜"] = len([d for d in wd_range(a.start, a.end) if f"d\t{d}" not in done])
    log("요약 " + json.dumps(stat, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
