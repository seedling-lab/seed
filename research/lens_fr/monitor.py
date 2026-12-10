"""자원 측정·통제: cgroup 한도, 자식 프로세스 트리 메모리 감시(한도 접근 시 OS 종료 전에 먼저 정지)."""
import os
import shutil
import subprocess
import threading
import time

import psutil


def _read(p):
    try:
        return open(p).read().strip()
    except Exception:  # noqa: BLE001
        return None


def cgroup_limit():
    v = _read("/sys/fs/cgroup/memory.max") or _read("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    try:
        lim = int(v)
        if lim < (1 << 50):
            return lim
    except (TypeError, ValueError):
        pass
    return psutil.virtual_memory().total


def cgroup_current():
    v = _read("/sys/fs/cgroup/memory.current") or _read("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    return int(v) if v else psutil.virtual_memory().used


def report(path="."):
    du = shutil.disk_usage(path)
    return {"cgroup_mem_limit_gb": round(cgroup_limit() / 2**30, 2), "mem_total_gb": round(psutil.virtual_memory().total / 2**30, 2),
            "mem_available_gb": round(psutil.virtual_memory().available / 2**30, 2), "cpus": os.cpu_count(),
            "disk_free_gb": round(du.free / 2**30, 1), "disk_total_gb": round(du.total / 2**30, 1),
            "budget_70pct_gb": round(cgroup_limit() * 0.7 / 2**30, 2)}


def tree_rss(pid):
    try:
        p = psutil.Process(pid)
        procs = [p] + p.children(recursive=True)
        return sum(x.memory_info().rss for x in procs if x.is_running())
    except psutil.Error:
        return 0


def run_child(cmd, env=None, kill_frac=0.85, log=None):
    """자식 실행. 트리 RSS 또는 cgroup 사용량이 한도의 kill_frac 를 넘으면 먼저 종료한다. → dict"""
    lim = cgroup_limit()
    t0 = time.time()
    p = subprocess.Popen(cmd, env=env, stdout=None, stderr=None)
    st = {"peak": 0, "killed": False, "cg_peak": 0}
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            r = tree_rss(p.pid)
            c = cgroup_current()
            st["peak"] = max(st["peak"], r)
            st["cg_peak"] = max(st["cg_peak"], c)
            if (r > kill_frac * lim or psutil.virtual_memory().available < 0.06 * psutil.virtual_memory().total) and not st["killed"]:
                st["killed"] = True
                for ch in psutil.Process(p.pid).children(recursive=True):
                    ch.kill()
                p.kill()
            time.sleep(1.0)

    th = threading.Thread(target=watch, daemon=True)
    th.start()
    rc = p.wait()
    stop.set()
    th.join(timeout=3)
    return {"rc": rc, "peak_rss_gb": round(st["peak"] / 2**30, 2), "cgroup_peak_gb": round(st["cg_peak"] / 2**30, 2), "killed_for_memory": st["killed"],
            "seconds": round(time.time() - t0, 1), "limit_gb": round(lim / 2**30, 2)}
