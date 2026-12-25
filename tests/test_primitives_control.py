"""Step 2 check: every primitive is reachable by the low-level controller and its boom captures oil."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from oilspill.controllers.base import Controller, plan_from_primitive
from oilspill.primitives import PRIMITIVES
from oilspill.runner import run_episode


class FixedPrimitive(Controller):
    def __init__(self, prim):
        super().__init__(name="fixed_" + prim)
        self.prim = prim

    def plan(self, snap):
        if snap["step"] != 0:
            return None
        cur = np.array(snap["current_per_step"])
        u = cur / np.linalg.norm(cur)
        center = np.array(snap["reported_spill"]) + u * 0.55
        hdg = np.degrees(np.arctan2(-u[1], -u[0]))
        return plan_from_primitive(snap, self.prim, center, hdg, 0.26, list(snap["vessels"]))


if __name__ == "__main__":
    variant = sys.argv[1] if len(sys.argv) > 1 else "variant_a"
    for p in PRIMITIVES:
        if p == "HOLD":
            continue
        s = run_episode(FixedPrimitive(p), variant, seed=0,
                        gif_path="results/scratch/%s_%s.gif" % (variant, p) if p in ("U_SWEEP", "J_DEFLECT") else None)
        print("%-12s contained %5.1f%% beached %5.1f%% form_err %.3f boom %.2f coll %d near %d steps %d" % (
            p, s["contained_pct"], s["beached_pct"], s["formation_error_mean"], s["boom_integrity_mean"],
            s["collisions"], s["near_misses"], s["steps"]))
