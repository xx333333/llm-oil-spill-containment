"""Exercises the real DSPy signatures/parsing + cache path offline with DummyLM (no API key needed)."""
import sys, os, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["LLM_MODE"] = "live"
os.environ["LLM_CACHE_DIR"] = tempfile.mkdtemp()
import dspy
from dspy.utils.dummies import DummyLM
from oilspill import llm
from oilspill.controllers.method import MethodController
from oilspill.controllers.naive_llm import NaiveLLMController
from oilspill.runner import run_episode

answer_m = {"plan": "intercept south of slick", "primitive": "U_SWEEP", "center": "[0.2, 0.1]", "heading_deg": "105",
            "spacing": "0.27", "deflect_angle_deg": "40",
            "vessel_order": '["vessel_0", "vessel_1", "vessel_2", "vessel_3", "vessel_4"]'}
answer_n = {"waypoints": '{"vessel_0": [0.0, 0.1], "vessel_1": [0.25, 0.1], "vessel_2": [0.5, 0.1]}'}
for ctrl, ans in ((MethodController(), answer_m), (NaiveLLMController(), answer_n)):
    llm._LM = DummyLM([ans] * 100)
    dspy.configure(lm=llm._LM)
    s = run_episode(ctrl, "variant_a", 0)
    print(ctrl.name, "calls", s["llm_calls"], "failures", s["llm_failures"], "repairs", s["verifier_repairs"],
          "rejects", s["verifier_rejects"], "contained", round(s["contained_pct"], 1))
    print("  last decision outputs:", {k: v for k, v in (ctrl.decisions[-1]["outputs"] or {}).items()})
import json
files = list(Path(os.environ["LLM_CACHE_DIR"]).rglob("*.json")); n = len(files)
errs = {json.loads(f.read_text()).get("error") for f in files} - {None}
print("errors:", [e[:400] for e in errs])
print("cache files written:", n)
