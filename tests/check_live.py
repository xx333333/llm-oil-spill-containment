"""One-run live check: naive + method on variant_a seed 0; reports latency, parse failures, verifier stats."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from oilspill.llm import mode, model_name
from oilspill.registry import make
from oilspill.runner import run_episode

print("mode", mode(), "model", model_name(), flush=True)
for name in ["naive_llm", "method"]:
    ctrl = make(name)
    t0 = time.time()
    s = run_episode(ctrl, "variant_a", 0, log_dir="results/live_check/logs",
                    gif_path="results/live_check/gifs/%s__variant_a__s0.gif" % name)
    decs = ctrl.decisions
    live = [d for d in decs if not d["meta"].get("cached")]
    secs = [d["meta"]["seconds"] for d in live]
    errs = [d["meta"].get("error") for d in decs if d["meta"].get("error")]
    print(json.dumps({"controller": name, "wall_s": round(time.time() - t0, 1), "llm_calls": s["llm_calls"],
                      "uncached_calls": len(live), "mean_s_per_call": round(sum(secs) / max(len(secs), 1), 2),
                      "max_s_per_call": round(max(secs or [0]), 2), "llm_failures(unusable/parse)": s["llm_failures"],
                      "verifier_rejects": s["verifier_rejects"], "verifier_repairs": s["verifier_repairs"],
                      "decisions_with_repairs": sum(1 for d in decs if d.get("repairs")), "relevance_retries": s["relevance_retries"], "relevance_repairs": s["relevance_repairs"],
                      "contained_pct": round(s["contained_pct"], 1), "collisions": s["collisions"],
                      "errors": [e[:200] for e in errs]}), flush=True)
    if name == "naive_llm":
        bad = 0
        for d in decs:
            w = (d["outputs"] or {}).get("waypoints")
            act = [n for n in ["vessel_%d" % i for i in range(5)]]
            if not isinstance(w, dict) or len(w) < 3:
                bad += 1
        print("naive decisions with missing/incomplete waypoints:", bad, "of", len(decs), flush=True)
    else:
        for d in decs:
            print("  t=%d %s | %s | repairs=%s reject=%s relevance=%s" % (d["step"], d["trigger"][:40], d.get("executed"),
                                                            d.get("repairs"), d.get("reject"), [r["type"] for r in d.get("relevance", [])]), flush=True)
