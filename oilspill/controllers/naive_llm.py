"""Naive LLM baseline (as defined in the handout).

Every INTERVAL steps the LLM gets the mission and the current observed state as plain text and returns one
waypoint per vessel.  No memory, no verification, no planning beyond the next step.  The boom runs between
active vessels in index order (the mission text says so).  It is an honest attempt: the prompt explains
the boom/entrainment rules and the LLM sees everything the fleet knows; if the reply cannot be parsed the
previous waypoints are kept.
"""
from typing import Optional

import dspy
import numpy as np

from .. import llm
from ..prompts import flat_text, mission_text
from .base import Controller, Plan, index_of

INTERVAL = 25


class NaiveWaypoints(dspy.Signature):
    """You are the mission-level commander of an oil-spill response fleet. Read the mission and the current
    observed state, then give every active vessel the (x, y) point it should head for now. The boom runs
    between active vessels in index order (vessel_0 - vessel_1 - vessel_2 - ...)."""
    mission: str = dspy.InputField()
    fleet_state: str = dspy.InputField(desc="current observed state, coordinates are (x, y) in -1..1")
    waypoints: dict[str, Optional[list[float]]] = dspy.OutputField(
        desc="vessel name -> [x, y] target for every active vessel (null for a broken-down vessel)")


class NaiveLLMController(Controller):
    def __init__(self, name="naive_llm", interval=INTERVAL):
        super().__init__(name=name)
        self.interval = interval
        self.predictor = dspy.Predict(NaiveWaypoints)

    def reset(self, cfg):
        super().reset(cfg)
        self.seed = cfg["seed"]
        self.targets = {}

    def plan(self, snap):
        if snap["step"] % self.interval != 0:
            return None
        inputs = {"mission": mission_text(snap) + "\nBoom order: active vessels in index order.",
                  "fleet_state": flat_text(snap)}
        out, meta = llm.call("naive", self.predictor, inputs, ["waypoints"], lambda: _mock(snap),
                             sample_tag="seed%d" % self.seed)
        self.llm_calls += 1
        self.llm_seconds += meta["seconds"]
        wps = (out or {}).get("waypoints")
        if not isinstance(wps, dict):
            self.llm_failures += 1
            wps = {}
        for k, v in wps.items():
            try:
                if k in snap["vessels"] and len(v) >= 2 and all(np.isfinite(v[:2])):
                    self.targets[k] = (float(v[0]), float(v[1]))
            except (TypeError, ValueError):
                pass
        act = [n for n, v in snap["vessels"].items() if v["active"]]
        self.decisions.append({"step": snap["step"], "trigger": "interval", "inputs": inputs, "outputs": out,
                               "meta": meta})
        slots = {n: self.targets.get(n, tuple(snap["vessels"][n]["pos"])) for n in act}
        return Plan(slots=slots, order=[index_of(n) for n in act], closed=False,
                    label="raw waypoints (naive)", primitive="RAW")


def _mock(snap):
    """Offline stand-in for the LLM: a plausible next-step answer (line across the slick's path)."""
    act = [n for n, v in snap["vessels"].items() if v["active"]]
    oil = snap["oil"]
    cur = np.array(oil["drift_per_step"] if oil else snap["current_per_step"])
    u = cur / (np.linalg.norm(cur) + 1e-12)
    c = (np.array(oil["centroid"]) if oil else np.array(snap["reported_spill"])) + u * 0.3
    perp = np.array([-u[1], u[0]])
    k = np.arange(len(act)) - (len(act) - 1) / 2
    return {"waypoints": {n: list(np.round(c + perp * kk * 0.25, 3)) for n, kk in zip(act, k)}}
