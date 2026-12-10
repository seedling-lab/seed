"""한 단위를 실행하고 결과 요약을 work/result_<단위>.json 에 쓴다. python -m research.lens_fr.unit_main <단위> [limit]"""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from research.lens_fr import units  # noqa: E402


def main():
    name = sys.argv[1]
    limit = int(os.environ.get("LENS_LIMIT", "0"))
    only = set(x for x in os.environ.get("LENS_ONLY_IDS", "").split(",") if x) or None
    t = time.time()
    if name == "prep":
        r = units.unit_prep(limit)
    elif name.startswith("ind_"):
        r = units.unit_ind(name[4:], only)
    elif name == "exist":
        r = units.unit_exist()
    elif name == "screen":
        r = units.unit_screen()
    elif name == "final":
        r = units.unit_final()
    elif name == "bands":
        r = units.unit_bands()
    elif name == "outputs":
        r = units.unit_outputs()
    else:
        raise SystemExit(f"알 수 없는 단위 {name}")
    r = dict(r or {})
    import resource
    r["seconds"] = round(time.time() - t, 1)
    r["peak_self_gb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2)
    os.makedirs(units.WORK, exist_ok=True)
    json.dump(r, open(f"{units.WORK}/result_{name}.json", "w", encoding="utf-8"), ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
