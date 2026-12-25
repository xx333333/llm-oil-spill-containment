"""Annotated transcript of the LLM's decisions during one mission (for the report).

  python make_transcript.py --controller method --variant variant_a --seed 0
Reads results/logs/<controller>__<variant>__s<seed>__decisions.jsonl (+ timeseries/events) and writes
results/transcript_<controller>_<variant>_s<seed>.md
"""
import argparse
import json
from pathlib import Path

import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("--controller", default="method")
ap.add_argument("--variant", default="variant_a")
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--results", default="results")
ap.add_argument("--max-state-chars", type=int, default=900)
a = ap.parse_args()

logs = Path(a.results) / "logs"
stem = "%s__%s__s%d" % (a.controller, a.variant, a.seed)
decs = [json.loads(l) for l in open(logs / (stem + "__decisions.jsonl"))]
ts = pd.read_csv(logs / (stem + "__timeseries.csv")).set_index("t")
events = json.loads((logs / (stem + "__events.json")).read_text())
meta = json.loads((Path(a.results) / "meta.json").read_text()) if (Path(a.results) / "meta.json").exists() else {}


def captured_at(t):
    s = ts["captured"]
    return int(s[s.index <= t].iloc[-1]) if (s.index <= t).any() else 0


L = ["# Annotated LLM transcript: %s, %s, seed %d" % (a.controller, a.variant, a.seed), "",
     "LLM: `%s` (mode: %s). Environment events: %s." % (meta.get("llm_model", "?"), meta.get("llm_mode", "?"),
                                                       "; ".join("t=%d %s" % tuple(e) for e in events) or "none"),
     "Final: %d/300 particles contained by step %d." % (int(ts["captured"].iloc[-1]), int(ts.index.max())), ""]
for k, d in enumerate(decs):
    t = d["step"]
    nxt = decs[k + 1]["step"] if k + 1 < len(decs) else int(ts.index.max())
    out = d.get("outputs") or {}
    L.append("## Step %d - trigger: %s" % (t, d.get("trigger")))
    st = (d.get("inputs") or {}).get("world_state") or (d.get("inputs") or {}).get("fleet_state") or ""
    L.append("**State given to the LLM (truncated):**\n```\n%s%s\n```" % (st[:a.max_state_chars], " ..." if len(st) > a.max_state_chars else ""))
    if out.get("reasoning"):
        L.append("**LLM reasoning:** %s" % out["reasoning"].strip().replace("\n", " "))
    shown = {k2: v for k2, v in out.items() if k2 != "reasoning"}
    L.append("**LLM output:** `%s`" % json.dumps(shown))
    if d.get("repairs"):
        L.append("**Verifier repairs:** " + "; ".join(d["repairs"]))
    if d.get("reject"):
        L.append("**Verifier REJECTED:** %s (previous plan kept)" % d["reject"])
    if d.get("executed"):
        L.append("**Executed:** %s" % d["executed"])
    L.append("*Outcome:* %d particles captured between step %d and step %d (boom integrity there: %.2f)." % (
        captured_at(nxt) - captured_at(t), t, nxt, ts.loc[(ts.index > t) & (ts.index <= nxt), "boom_integrity"].mean()))
    L.append("*Annotation:* _(add your comment here)_\n")
p = Path(a.results) / ("transcript_%s_%s_s%d.md" % (a.controller, a.variant, a.seed))
p.write_text("\n".join(L))
print("wrote", p)
