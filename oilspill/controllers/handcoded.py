"""Hand-coded baseline (no LLM): a FIXED U-sweep formation with fixed roles + potential-field avoidance.

Rule: head to an intercept point downstream of the reported spill; once oil is seen, re-centre the U
downstream of the observed slick (mouth facing up-current) and re-target every RETARGET steps.  The
formation is never changed: if a vessel breaks down its slot simply stays empty.  Obstacle avoidance is
left entirely to the low-level potential field.
"""
import numpy as np

from .base import Controller, plan_from_primitive

SPACING = 0.26
LEAD = 0.3            # how far downstream of the slick the U is placed
RETARGET = 75


class HandCodedController(Controller):
    def __init__(self, name="handcoded"):
        super().__init__(name=name)

    def reset(self, cfg):
        super().reset(cfg)
        self.last = -10 ** 9
        self.had_oil = False

    def plan(self, snap):
        t = snap["step"]
        oil = snap["oil"]
        first_sight = oil is not None and not self.had_oil
        if not (t == 0 or first_sight or (oil is not None and t - self.last >= RETARGET)):
            return None
        self.had_oil = oil is not None
        self.last = t
        drift = np.array(oil["drift_per_step"] if oil else snap["current_per_step"])
        u = drift / (np.linalg.norm(drift) + 1e-12)
        base = np.array(oil["centroid"]) + drift * oil["age_steps"] if oil else np.array(snap["reported_spill"])
        center = base + u * LEAD
        heading = np.degrees(np.arctan2(-u[1], -u[0]))
        # fixed roles: ALL vessels keep their slot, even broken-down ones (their slot is left empty)
        p = plan_from_primitive({**snap, "vessels": {k: {**v, "active": True} for k, v in snap["vessels"].items()}},
                                "U_SWEEP", center, heading, SPACING, self.names)
        p.label = "fixed U_SWEEP c=(%.2f,%.2f)" % tuple(center)
        self.decisions.append({"step": t, "trigger": "rule", "output": p.label})
        return p
