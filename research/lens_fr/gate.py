"""내부 실행 승인 관문(연구 결과 아님): 자원 측정 → 영구 저장 접근 시험 → 소표본 분할 계산 → 저장 직후 의도 종료 → 새 러너처럼 복원·재개 → 값 대조 → 메모리 투영.
통과하면 0, 실패하면 1.
"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
from research.lens_fr import ckpt, monitor  # noqa: E402

GW = "work_gate"
GW2 = "work_gate2"
REMOTE2 = "seed:리서치자료/LENS_FR/ckpt_gate2"
N_SAMPLE2 = 600
REMOTE = "seed:리서치자료/LENS_FR/ckpt_gate"
FOLDER_ID = "1PtVOqJKOcz7f_TTi3izt8EAZK5CVyBuB"
N_SAMPLE = 150
N_FULL = 4401
IDS = "P01_hi52,P04_fip,P02_mom12_1"
rep = {"checks": {}}


def ok(name, cond, info=""):
    rep["checks"][name] = {"pass": bool(cond), "info": info}
    print(("PASS " if cond else "FAIL ") + name, info, flush=True)
    return bool(cond)


def run(args, env_extra, expect=0):
    env = dict(os.environ, LENS_WORK=GW, LENS_RAW="d", LENS_REMOTE=REMOTE, LENS_LIMIT=str(N_SAMPLE), LENS_ONLY_IDS=IDS, PYTHONUNBUFFERED="1")
    env.update(env_extra)
    r = subprocess.run([sys.executable, "-u", "-m", "research.lens_fr.run"] + args, env=env)
    return r.returncode


def run2(args):
    env = dict(os.environ, LENS_WORK=GW2, LENS_RAW="d", LENS_REMOTE=REMOTE2, LENS_LIMIT=str(N_SAMPLE2), PYTHONUNBUFFERED="1")
    env.pop("LENS_ONLY_IDS", None)
    return subprocess.run([sys.executable, "-u", "-m", "research.lens_fr.run"] + args, env=env).returncode


def peaks_of(path):
    pk = {}
    for ln in open(path, encoding="utf-8").read().splitlines():
        if " END " in ln and "peak_rss=" in ln:
            u = ln.split("END ")[1].split(":")[0]
            pk[u] = max(pk.get(u, 0), float(ln.split("peak_rss=")[1].split("GB")[0]))
    return pk


def main():
    ckpt.REMOTE_ROOT = REMOTE
    rep["resource"] = monitor.report()
    print("자원:", rep["resource"], flush=True)
    lim = monitor.cgroup_limit()
    budget = 0.7 * lim
    rep["budget_gb"] = round(budget / 2**30, 2)
    # 1) 영구 저장 접근·쓰기·재읽기 (실제 쓰는 경로) + 지정 폴더 ID 접근 시험
    ckpt.sh(["rclone", "mkdir", "seed:리서치자료/LENS_FR/ckpt_gate"])
    open("/tmp/probe.txt", "w").write("probe")
    ckpt.sh(["rclone", "copyto", "/tmp/probe.txt", f"{REMOTE}/_probe.txt"])
    ok("영구저장 쓰기·재읽기", ckpt.sh(["rclone", "cat", f"{REMOTE}/_probe.txt"]) == "probe", REMOTE)
    try:
        out = subprocess.run(["rclone", "lsf", "seed:", "--drive-root-folder-id", FOLDER_ID], capture_output=True, text=True)
        rep["지정폴더 rclone 접근"] = {"rc": out.returncode, "entries": len(out.stdout.split()), "stderr": out.stderr[-120:]}
        try:
            sc = subprocess.run(["rclone", "config", "show", "seed"], capture_output=True, text=True).stdout
            rep["rclone scope"] = [ln for ln in sc.splitlines() if ln.startswith("scope")]
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        rep["지정폴더 rclone 접근"] = str(e)
    # 2) 새로 시작
    shutil.rmtree(GW, ignore_errors=True)
    try:
        ckpt.sh(["rclone", "purge", REMOTE], tries=1)
    except Exception:  # noqa: BLE001
        pass
    ckpt.sh(["rclone", "mkdir", REMOTE])
    rc1 = run(["--only", "prep,ind_price", "--kill-after", "prep"], {})
    ev1 = open(f"{GW}/run_events.log", encoding="utf-8").read() if os.path.exists(f"{GW}/run_events.log") else ""
    open("/tmp/ev1.log", "w", encoding="utf-8").write(ev1)
    ok("저장 직후 의도 종료(rc=99)", rc1 == 99, f"rc={rc1}")
    man = ckpt.remote_manifest("prep")
    ok("prep 완료 manifest 원격 기록", man is not None)
    # 3) 새 러너처럼: 로컬 작업폴더 삭제 후 재개(원천 다시 받기 없이 복원만)
    shutil.rmtree(GW, ignore_errors=True)
    shutil.rmtree("d", ignore_errors=True)
    rc2 = run(["--only", "prep,ind_price,exist"], {})
    ev = open(f"{GW}/run_events.log", encoding="utf-8").read()
    ok("재개: prep 재계산 없음(SKIP)", "SKIP prep" in ev)
    ok("재개: prep 원천 재다운로드 없음", "원천 02_일봉" not in ev.split("SKIP prep")[-1].split("RUN ind_price")[0])
    ok("재개: 복원 검증 통과", "복원 prep" in ev)
    ok("재개 실행 종료코드 0", rc2 == 0, f"rc={rc2}")
    # 4) 값·결측·순위·선정 대조
    sys.path.insert(0, os.getcwd())
    os.environ["LENS_WORK"] = GW
    from research.lens_fr import units
    units.WORK, units.PREP, units.ROWS = GW, f"{GW}/prep", f"{GW}/rows"
    from research.lens_fr.engine import Engine
    dates, codes = units.jload("dates.json"), units.jload("codes.json")
    C = units.frame("C", dates, codes)
    gr = units.grids(len(dates))
    direct = (C / C.rolling(252, min_periods=200).max()).to_numpy(dtype="float32")
    stored = units.RS().get("P01_hi52", 20)
    d20 = direct[gr[20]]
    same = np.array_equal(np.isfinite(d20), np.isfinite(stored)) and np.allclose(np.nan_to_num(d20, nan=-9), np.nan_to_num(stored, nan=-9), atol=0, rtol=0)
    ok("분할 저장값 = 직접 계산값(값·결측 완전 일치)", same, f"rows={stored.shape}")
    U = units.load_arr("U")[gr[20]]
    sel_same = True
    for k in range(0, stored.shape[0], 7):
        a = Engine.pick(d20[k].astype(float), U[k], ("pct", 0.1))
        b = Engine.pick(stored[k].astype(float), U[k], ("pct", 0.1))
        if (a is None) != (b is None) or (a is not None and not np.array_equal(a, b)):
            sel_same = False
    rk = pd.DataFrame(d20).rank(axis=1).equals(pd.DataFrame(stored).rank(axis=1))
    ok("순위·선정 일치", sel_same and rk)
    # 5) 확대: 600종목 전체 파이프라인 시험(재현 제외) — 단위별 peak 실측, 두 점으로 전체 종목 수 투영
    open("/tmp/ev2.log", "w", encoding="utf-8").write(ev)
    shutil.rmtree(GW2, ignore_errors=True)
    try:
        ckpt.sh(["rclone", "purge", REMOTE2], tries=1)
    except Exception:  # noqa: BLE001
        pass
    ckpt.sh(["rclone", "mkdir", REMOTE2])
    rc3 = run2(["--only", "prep,ind_price,ind_flow,ind_fin,screen,final,bands,outputs"])
    ok("600종목 전체 파이프라인 시험 종료코드 0", rc3 == 0, f"rc={rc3}")
    st = json.load(open(f"{GW2}/run_status.json")) if os.path.exists(f"{GW2}/run_status.json") else {}
    ok("600종목 시험: 모든 단위 완료", all(v == "done" for v in st.values()) and len(st) == 8, str(st))
    p1 = peaks_of("/tmp/ev1.log")
    p1.update({k: v for k, v in peaks_of("/tmp/ev2.log").items() if k not in p1})
    p2 = peaks_of(f"{GW2}/run_events.log")
    rep["peaks_gb"] = {"n150": p1, "n600": p2}
    proj = {}
    for u, v in p2.items():
        if u in p1 and u in ("prep", "ind_price"):
            slope = (v - p1[u]) / (N_SAMPLE2 - N_SAMPLE)
            proj[u] = round(v + max(slope, 0) * (N_FULL - N_SAMPLE2), 2)
        else:
            c = 0.5
            proj[u] = round(c + max(v - c, 0) * N_FULL / N_SAMPLE2, 2)
    rep["projection_full_gb"] = proj
    over = {u: v for u, v in proj.items() if v * 2**30 > budget}
    ok("전체 종목 투영 peak < 예산(한도 70%)", not over, f"투영 {proj} 예산 {rep['budget_gb']}GB 초과 {over}")
    pe = p1.get("exist") or peaks_of("/tmp/ev2.log").get("exist")
    ok("재현 패널 경로 실측 peak < 예산", pe is not None and pe * 2**30 < budget, f"exist {pe}GB (패널 전체 적재, 소표본 아님)")
    allpass = all(v["pass"] for v in rep["checks"].values())
    rep["pass"] = allpass
    json.dump(rep, open("gate_report.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    ckpt.sh(["rclone", "copyto", "gate_report.json", f"{REMOTE}/gate_report.json"])
    print("관문", "통과" if allpass else "실패", flush=True)
    return 0 if allpass else 1


if __name__ == "__main__":
    sys.exit(main())
