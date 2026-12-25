"""Per-step and per-run metrics.  Metrics use ground truth (they are the referee, not the fleet)."""
import numpy as np

NEAR_MISS_GAP = 0.03       # surface-to-surface gap that counts as a near-miss


class MetricsRecorder:
    def __init__(self, cfg):
        self.cfg = cfg
        self.rows = []
        self.collisions_vv = self.collisions_vi = 0
        self.near_vv = self.near_vi = 0
        self._contact = {}
        self._near = {}

    def _edge(self, key, now, which):
        store = self._contact if which == "c" else self._near
        was = store.get(key, False)
        store[key] = now
        return now and not was

    def record(self, scenario, world, slots):
        cfg = self.cfg
        pos = np.array([a.state.p_pos for a in world.agents])
        act = np.array([not a.disabled for a in world.agents])
        size = cfg["vessel_size"]
        # separations (surface gaps)
        min_vv, min_vi = np.inf, np.inf
        n = len(pos)
        for i in range(n):
            for j in range(i + 1, n):
                g = np.linalg.norm(pos[i] - pos[j]) - 2 * size
                min_vv = min(min_vv, g)
                if self._edge(("v", i, j), g < 0, "c"):
                    self.collisions_vv += 1
                elif self._edge(("v", i, j), 0 <= g < NEAR_MISS_GAP, "n"):
                    self.near_vv += 1
            for k, (x, y, r) in enumerate(cfg["islands"]):
                g = np.linalg.norm(pos[i] - (x, y)) - r - size
                min_vi = min(min_vi, g)
                if self._edge(("i", i, k), g < -0.005, "c"):
                    self.collisions_vi += 1
                elif self._edge(("i", i, k), -0.005 <= g < NEAR_MISS_GAP, "n"):
                    self.near_vi += 1
        errs = [np.linalg.norm(pos[i] - np.asarray(slots[a.name])) for i, a in enumerate(world.agents)
                if act[i] and a.name in slots]
        chain = scenario.boom_chain(world)
        intact = scenario.intact_pairs(world)
        c = scenario.oil.counts()
        self.rows.append({"t": scenario.t, "formation_error": float(np.mean(errs)) if errs else np.nan,
                          "boom_integrity": len(intact) / len(chain) if chain else 0.0,
                          "boom_length": float(sum(np.linalg.norm(pos[i] - pos[j]) for i, j in intact)),
                          "min_vv_gap": float(min_vv), "min_vi_gap": float(min_vi),
                          "captured": c["captured"], "beached": c["beached"], "escaped": c["escaped"],
                          "free": c["free"]})

    def summary(self, scenario, steps, ctrl):
        oil = scenario.oil
        c = oil.counts()
        rows = self.rows
        fe = np.array([r["formation_error"] for r in rows], float)
        # formation error / boom integrity measured once the fleet has had time to deploy (after step 60)
        late = [r for r in rows if r["t"] >= 60] or rows
        return {
            "contained_pct": 100.0 * c["captured"] / oil.n,
            "beached_pct": 100.0 * c["beached"] / oil.n,
            "escaped_pct": 100.0 * c["escaped"] / oil.n,
            "unresolved_pct": 100.0 * c["free"] / oil.n,
            "entrained_events": oil.entrained_events,
            "formation_error_mean": float(np.nanmean([r["formation_error"] for r in late])) if late else np.nan,
            "formation_error_all": float(np.nanmean(fe)) if len(fe) else np.nan,
            "boom_integrity_mean": float(np.mean([r["boom_integrity"] for r in late])),
            "boom_length_mean": float(np.mean([r["boom_length"] for r in late])),
            "min_vv_gap": float(min(r["min_vv_gap"] for r in rows)),
            "min_vi_gap": float(min(r["min_vi_gap"] for r in rows)),
            "collisions_vv": self.collisions_vv, "collisions_vi": self.collisions_vi,
            "collisions": self.collisions_vv + self.collisions_vi,
            "near_misses": self.near_vv + self.near_vi,
            "steps": steps,
            "completed": c["free"] == 0,
            "llm_calls": ctrl.llm_calls, "llm_failures": ctrl.llm_failures, "llm_seconds": round(ctrl.llm_seconds, 2),
            "verifier_repairs": ctrl.verifier_repairs, "verifier_rejects": ctrl.verifier_rejects,
            "relevance_retries": ctrl.relevance_retries, "relevance_repairs": ctrl.relevance_repairs,
            "success": bool(c["captured"] / oil.n >= 0.6 and self.collisions_vv + self.collisions_vi == 0),
        }
