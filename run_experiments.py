"""Reproduce all results: controllers x variants x seeds -> results/runs.csv (+ per-run logs), then plots.

  python run_experiments.py                       # main comparison + ablations, 5 seeds, both variants
  python run_experiments.py --seeds 3 --workers 8
  python run_experiments.py --controllers handcoded method --variants variant_a

LLM responses are cached under cache/llm/, so a second run replays the same outputs without API cost.
"""
import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from oilspill.llm import mode, model_name
from oilspill.registry import ABLATIONS, CONTROLLERS, MAIN, make
from oilspill.runner import run_episode


def _one(job):
    ctrl, variant, seed, out, gif = job
    gif_path = str(Path(out) / "gifs" / ("%s__%s__s%d.gif" % (ctrl, variant, seed))) if gif else None
    try:
        return run_episode(make(ctrl), variant, seed, gif_path=gif_path, log_dir=str(Path(out) / "logs"))
    except Exception as e:  # keep the sweep going; the failure is recorded
        return {"controller": ctrl, "variant": variant, "seed": seed, "error": "%s: %s" % (type(e).__name__, e)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--controllers", nargs="+", default=list(dict.fromkeys(MAIN + ABLATIONS)), choices=sorted(CONTROLLERS))
    ap.add_argument("--variants", nargs="+", default=["variant_a", "variant_b"])
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="results")
    ap.add_argument("--no-gifs", action="store_true", help="skip the seed-0 GIF of every controller/variant")
    ap.add_argument("--no-plots", action="store_true")
    ap.add_argument("--append", action="store_true",
                    help="merge into an existing runs.csv (rows of the re-run controllers are replaced)")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    m = mode()
    print("LLM mode: %s, model: %s" % (m, model_name()))
    if m == "mock":
        print("WARNING: mock mode - LLM controllers use a heuristic stand-in; do NOT report these as LLM results.")
    jobs = [(c, v, s, str(out), (s == 0 and not a.no_gifs)) for c in a.controllers for v in a.variants for s in range(a.seeds)]
    t0 = time.time()
    rows = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(_one, j): j for j in jobs}
        for k, f in enumerate(as_completed(futs), 1):
            r = f.result()
            # controllers that never query an LLM are labelled as such
            r["llm_mode"], r["llm_model"] = (("none", "-") if r["controller"] in ("handcoded", "repair_only")
                                             else (m, model_name()))
            rows.append(r)
            print("[%d/%d] %-20s %-10s s%d  contained %s  calls %s %s" % (
                k, len(jobs), r["controller"], r["variant"], r["seed"],
                "%.1f%%" % r["contained_pct"] if "contained_pct" in r else "-", r.get("llm_calls", "-"),
                r.get("error", "")))
    df = pd.DataFrame(rows)
    meta = {"llm_mode": m, "llm_model": model_name(), "seeds": a.seeds, "variants": a.variants,
            "controllers": a.controllers, "wall_seconds": round(time.time() - t0, 1)}
    if a.append and (out / "runs.csv").exists():
        old = pd.read_csv(out / "runs.csv")
        df = pd.concat([old[~old.controller.isin(a.controllers)], df], ignore_index=True)
        old_meta = json.loads((out / "meta.json").read_text()) if (out / "meta.json").exists() else {}
        meta = dict(old_meta, controllers=list(dict.fromkeys(old_meta.get("controllers", []) + a.controllers)),
                    appended=old_meta.get("appended", []) + [{"controllers": a.controllers, "llm_mode": m}])
    df = df.sort_values(["controller", "variant", "seed"])
    df.to_csv(out / "runs.csv", index=False)
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    print("wrote %s (%d runs) in %.0fs" % (out / "runs.csv", len(df), time.time() - t0))
    if not a.no_plots:
        import make_plots
        make_plots.main(str(out))
