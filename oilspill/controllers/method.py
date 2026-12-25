"""Proposed method: event-triggered, scene-graph-grounded, primitive-based LLM formation planner + verifier.

Components (each can be switched off for the ablation study):
  event_triggered  call the LLM only when something happens (mission start, slick first sighted, new island
                   near the formation, vessel lost, slick escaping/passing the boom, slick lost, heartbeat);
                   off -> call every FIXED_INTERVAL steps like the naive baseline
  scene_graph      describe the world as a JSON scene graph; off -> the same information as flat text
  primitives       LLM picks a formation primitive + parameters + boom order (typed DSPy signature);
                   off -> LLM outputs raw waypoints + boom order
  verifier         repair/reject LLM output before execution; off -> execute as returned (unusable -> keep plan)
The planner is a dspy.ChainOfThought over a typed signature, and gets a short action-history buffer
(previous decisions and how much oil was captured since) as memory.
"""
from typing import Literal

import dspy
import numpy as np

from .. import llm
from ..primitives import __doc__ as PRIMITIVE_DOC
from ..prompts import flat_text, mission_text, predicted_centroid, scene_graph_text
from ..verifier import nearest_on_path, relevance_problem, verify_formation, verify_waypoints
from .base import Controller, Plan, index_of
from ..primitives import formation_slots

FIXED_INTERVAL = 25
MIN_GAP = 8            # minimum steps between event-triggered calls (except vessel loss)
HEARTBEAT = 100

PrimitiveName = Literal["U_SWEEP", "J_DEFLECT", "ENCIRCLE", "LINE_ABREAST", "COLUMN", "HOLD"]


class FormationCommand(dspy.Signature):
    """You are the mission-level formation planner of an oil-spill response fleet. A trigger event just
    happened. Using ONLY the observed world state, choose ONE formation primitive from the library and its
    parameters so that the boom intercepts the drifting slick before it reaches the protected coast: place the
    formation in open water, in the slick's predicted path, early enough that the boom is in place and still
    when the oil arrives; face it towards the oncoming oil; keep consecutive vessels closer than the boom
    limit; avoid known islands; use only active vessels. Learn from the decision history."""
    mission: str = dspy.InputField()
    primitive_library: str = dspy.InputField()
    world_state: str = dspy.InputField(desc="observed state (scene graph JSON or text)")
    trigger: str = dspy.InputField(desc="why you are being called now")
    history: str = dspy.InputField(desc="your previous decisions and their outcome")
    primitive: PrimitiveName = dspy.OutputField()
    center: list[float] = dspy.OutputField(desc="[x, y] centre of the formation")
    heading_deg: float = dspy.OutputField(desc="direction the formation faces (towards the oncoming oil), degrees, 0 = +x, 90 = +y")
    spacing: float = dspy.OutputField(desc="distance between consecutive vessels")
    deflect_angle_deg: float = dspy.OutputField(desc="J_DEFLECT only: boom angle off the flow, 20-60; else 40")
    vessel_order: list[str] = dspy.OutputField(desc="active vessels in boom order (first = slot 0)")


class WaypointCommand(dspy.Signature):
    """You are the mission-level formation planner of an oil-spill response fleet. A trigger event just
    happened. Using ONLY the observed world state, give every active vessel a target point so that the boom
    (between consecutive vessels in your boom order) intercepts the drifting slick before it reaches the
    protected coast: place the boom in open water, in the slick's predicted path, early enough that it is in
    place and still when the oil arrives; keep consecutive vessels closer than the boom limit; avoid known
    islands. Learn from the decision history."""
    mission: str = dspy.InputField()
    world_state: str = dspy.InputField(desc="observed state (scene graph JSON or text)")
    trigger: str = dspy.InputField(desc="why you are being called now")
    history: str = dspy.InputField(desc="your previous decisions and their outcome")
    waypoints: dict[str, list[float]] = dspy.OutputField(desc="vessel name -> [x, y] for every active vessel")
    vessel_order: list[str] = dspy.OutputField(desc="active vessels in boom order")


class MethodController(Controller):
    def __init__(self, name="method", event_triggered=True, scene_graph=True, primitives=True, verifier=True):
        super().__init__(name=name)
        self.event_triggered, self.use_graph = event_triggered, scene_graph
        self.use_primitives, self.use_verifier = primitives, verifier
        sig = FormationCommand if primitives else WaypointCommand
        self.predictor = dspy.ChainOfThought(sig)
        self.out_fields = (["primitive", "center", "heading_deg", "spacing", "deflect_angle_deg", "vessel_order"]
                           if primitives else ["waypoints", "vessel_order"])

    def reset(self, cfg):
        super().reset(cfg)
        self.seed = cfg["seed"]
        self.current = None
        self.last_call = -10 ** 9
        self.history = []
        self.seen_oil = False
        self.n_islands = 0
        self.n_active = cfg["n_vessels"]
        self.lost_flag = False
        self.captured_at_call = 0
        self.geom = None            # (center, flow_dir, half_width) of the current formation

    # ------------------------------------------------------------------ triggers
    def _trigger(self, snap):
        t = snap["step"]
        oil = snap["oil"]
        n_active = sum(v["active"] for v in snap["vessels"].values())
        if not self.event_triggered:
            return "periodic re-plan" if t % FIXED_INTERVAL == 0 else None
        if t == 0:
            return "mission_start: plan the initial deployment (no oil seen yet)"
        if n_active < self.n_active:
            self.n_active = n_active
            lost = [n for n, v in snap["vessels"].items() if not v["active"]]
            return "vessel_lost: %s broke down; re-form the boom with the %d remaining vessels" % (", ".join(lost), n_active)
        if t - self.last_call < MIN_GAP:
            return None
        if oil is not None and not self.seen_oil:
            self.seen_oil = True
            return "slick_sighted: oil observed for the first time"
        if len(snap["islands"]) > self.n_islands:
            new = snap["islands"][self.n_islands:]
            self.n_islands = len(snap["islands"])
            if self.current is not None and any(
                    min(np.linalg.norm(np.subtract(s, i["center"])) for s in self.current.slots.values()) < i["radius"] + 0.3
                    for i in new):
                return "obstacle: newly seen island %s close to the planned formation" % ", ".join(i["id"] for i in new)
        if oil is not None and self.geom is not None and t - self.last_call >= 20:
            c0, f, half = self.geom
            c = predicted_centroid(snap, 0)
            r = c - c0
            along, lateral = r @ f, abs(r @ np.array([-f[1], f[0]]))
            if along > 0.08:
                return "slick_escaping: the slick centroid has drifted past the formation"
            if along > -0.6 and lateral > half + 0.05:
                return "slick_escaping: the slick is predicted to pass beside the formation (lateral offset %.2f)" % lateral
        if oil is not None and oil["age_steps"] > 40 and not self.lost_flag and t - self.last_call >= 30:
            self.lost_flag = True
            return "slick_lost: no oil visible for %d steps" % oil["age_steps"]
        if oil is not None and oil["age_steps"] == 0:
            self.lost_flag = False
        if t - self.last_call >= HEARTBEAT:
            return "heartbeat: periodic check, nothing specific happened"
        return None

    # ------------------------------------------------------------------ planning
    def plan(self, snap):
        trig = self._trigger(snap)
        if trig is None:
            return None
        self.last_call = snap["step"]
        intact = _intact_links(snap, self.current)
        state = (scene_graph_text(snap, self.current, intact) if self.use_graph
                 else flat_text(snap, extra=True, plan=self.current))
        hist = "\n".join(self.history[-4:]) or "(no previous decisions)"
        inputs = {"mission": mission_text(snap), "world_state": state, "trigger": trig, "history": hist}
        if self.use_primitives:
            inputs["primitive_library"] = PRIMITIVE_DOC.strip()
        mod = "method_prim" if self.use_primitives else "method_raw"
        out, meta = self._ask(mod, inputs, snap, trig)
        plan, repairs, reject = self._to_plan(out, snap)
        relevance = []
        if self.use_verifier and plan is not None:
            plan, out, repairs, relevance = self._relevance(plan, out, repairs, snap, inputs, mod, trig)
        if reject:
            self.verifier_rejects += 1
        self.verifier_repairs += len(repairs)
        captured = snap["oil_captured_particles"]
        if self.history:
            self.history[-1] += " -> oil captured since: +%d" % (captured - self.captured_at_call)
        self.captured_at_call = captured
        summary = (plan.label if plan else "REJECTED (%s), kept previous plan" % reject)
        self.history.append("step %d [%s] %s%s" % (snap["step"], trig.split(":")[0], summary,
                                                   ("; verifier: " + "; ".join(repairs)) if repairs else ""))
        self.decisions.append({"step": snap["step"], "trigger": trig, "inputs": inputs, "outputs": out, "meta": meta,
                               "repairs": repairs, "reject": reject, "relevance": relevance,
                               "executed": plan.label if plan else None})
        if plan is None:
            return None
        self.current = plan
        sl = np.array(list(plan.slots.values()))
        f = np.array(snap["oil"]["drift_per_step"] if snap["oil"] else snap["current_per_step"])
        f = f / (np.linalg.norm(f) + 1e-12)
        center = sl.mean(axis=0)
        half = float(np.max(np.abs((sl - center) @ np.array([-f[1], f[0]])))) if len(sl) else 0.0
        self.geom = (center, f, half)
        return plan

    def _ask(self, mod, inputs, snap, trig):
        """One planner query (LLM call, cached / mock as configured)."""
        out, meta = llm.call(mod + ("_graph" if self.use_graph else "_flat"), self.predictor, inputs, self.out_fields,
                             lambda: _mock(snap, self.use_primitives, trig), sample_tag="seed%d" % self.seed)
        self.llm_calls += 1
        self.llm_seconds += meta["seconds"]
        if out is None:
            self.llm_failures += 1
        return out, meta

    def _relevance(self, plan, out, repairs, snap, inputs, mod, trig):
        """Relevance check: a formation far from the oil's predicted path is sent back to the LLM once with the
        reason; if the retry is still irrelevant (or unusable), the centre is moved deterministically onto the
        nearest point of the predicted path.  Returns (plan, out, repairs, log entries)."""
        log = []
        prob = relevance_problem(_slot_mean(plan), snap)
        if prob is None:
            return plan, out, repairs, log
        self.relevance_retries += 1
        log.append({"type": "retry", "reason": prob})
        inputs2 = dict(inputs, trigger=trig + "\nVERIFIER FEEDBACK on your previous answer: " + prob)
        out2, meta2 = self._ask(mod, inputs2, snap, trig)
        plan2, rep2, rej2 = self._to_plan(out2, snap)
        log[-1].update({"retry_outputs": out2, "retry_reject": rej2})
        if plan2 is not None and relevance_problem(_slot_mean(plan2), snap) is None:
            log.append({"type": "retry_fixed", "executed": plan2.label})
            return plan2, out2, rep2, log
        base_plan, base_out, base_rep = (plan2, out2, rep2) if plan2 is not None else (plan, out, repairs)
        mean = _slot_mean(base_plan)
        offset = nearest_on_path(mean, snap) - mean
        if self.use_primitives:
            cmd = dict(base_out, center=list(np.asarray(base_out["center"], float)[:2] + offset))
            if str(cmd.get("primitive", "")).upper() == "HOLD":     # holding far from the oil: deploy a line instead
                cmd["primitive"] = "LINE_ABREAST"
                cmd["center"] = list(nearest_on_path(mean, snap))
            new_plan, rep3, _ = verify_formation(cmd, snap, None)
        else:
            wps = {n: list(np.asarray(p, float) + offset) for n, p in base_plan.slots.items()}
            new_plan, rep3 = verify_waypoints(wps, [("vessel_%d" % i) for i in base_plan.order], snap)
        if new_plan is None:
            return base_plan, base_out, base_rep, log
        self.relevance_repairs += 1
        msg = "relevance repair: centre moved by %.2f onto the oil's predicted path" % np.linalg.norm(offset)
        log.append({"type": "deterministic_repair", "offset": offset.round(3).tolist(), "executed": new_plan.label})
        return new_plan, base_out, base_rep + [msg] + rep3, log

    def _to_plan(self, out, snap):
        if out is None:
            return None, [], "LLM call failed / unparseable"
        if self.use_primitives:
            if self.use_verifier:
                return verify_formation(out, snap, None)
            return _unverified_formation(out, snap)
        if self.use_verifier:
            plan, rep = verify_waypoints(out.get("waypoints"), out.get("vessel_order"), snap)
            return plan, rep, None
        return _unverified_waypoints(out, snap)


# ---------------------------------------------------------------------- helpers
def _slot_mean(plan):
    return np.array(list(plan.slots.values()), float).reshape(-1, 2).mean(axis=0)


def _intact_links(snap, plan):
    if plan is None:
        return []
    act = [i for i in plan.order if snap["vessels"]["vessel_%d" % i]["active"]]
    pos = {i: np.array(snap["vessels"]["vessel_%d" % i]["pos"]) for i in act}
    return [(i, j) for i, j in zip(act[:-1], act[1:]) if np.linalg.norm(pos[i] - pos[j]) <= snap["boom_max"]]


def _unverified_formation(out, snap):
    """No-verifier ablation: execute the primitive exactly as given; only truly unusable output is dropped."""
    try:
        prim = str(out["primitive"]).upper()
        order = [n for n in out["vessel_order"] if n in snap["vessels"] and snap["vessels"][n]["active"]]
        pos = [snap["vessels"][n]["pos"] for n in order]
        slots, closed = formation_slots(prim, len(order), [float(c) for c in out["center"]][:2], float(out["heading_deg"]),
                                        float(out["spacing"]), positions=pos, angle_deg=float(out.get("deflect_angle_deg") or 40))
    except Exception as e:
        return None, [], "unusable output (%s)" % type(e).__name__
    # vessels left out of the order simply hold position (no repair)
    plan_slots = {n: tuple(s) for n, s in zip(order, slots)}
    return Plan(slots=plan_slots, order=[index_of(n) for n in order], closed=closed,
                label="%s (unverified)" % prim, primitive=prim), [], None


def _unverified_waypoints(out, snap):
    try:
        wps = {n: (float(v[0]), float(v[1])) for n, v in out["waypoints"].items() if n in snap["vessels"]}
        order = [n for n in out["vessel_order"] if n in snap["vessels"]]
    except Exception as e:
        return None, [], "unusable output (%s)" % type(e).__name__
    return Plan(slots=wps, order=[index_of(n) for n in order], label="raw waypoints (unverified)", primitive="RAW"), [], None


def _mock(snap, primitives, trigger):
    """Offline stand-in for the LLM (pipeline testing only): intercept downstream of the predicted slick."""
    act = [n for n, v in snap["vessels"].items() if v["active"]]
    oil = snap["oil"]
    drift = np.array(oil["drift_per_step"] if oil else snap["current_per_step"])
    u = drift / (np.linalg.norm(drift) + 1e-12)
    heading = float(np.degrees(np.arctan2(-u[1], -u[0])))
    if oil is None:
        prim, center = "LINE_ABREAST", np.array(snap["reported_spill"]) + u * 0.25
    else:
        strong = np.linalg.norm(drift) > 0.85 * snap["entrain_speed"]
        prim, center = ("J_DEFLECT" if strong else "U_SWEEP"), predicted_centroid(snap, 50)
    cmd = {"primitive": prim, "center": [round(float(c), 3) for c in center], "heading_deg": round(heading, 1),
           "spacing": 0.26, "deflect_angle_deg": 40.0, "vessel_order": act,
           "reasoning": "mock: %s -> %s ahead of the slick's predicted path" % (trigger.split(":")[0], prim)}
    if primitives:
        return cmd
    slots, _ = formation_slots(prim, len(act), center, heading, 0.26)
    return {"waypoints": {n: [round(float(x), 3) for x in s] for n, s in zip(act, slots)}, "vessel_order": act,
            "reasoning": cmd["reasoning"]}


class RepairOnlyController(MethodController):
    """Control for the verifier: the full method pipeline (event triggers, scene graph, primitives, verifier and
    relevance repair), but the 'LLM' always returns the same UNINFORMED answer (a U_SWEEP at the map centre,
    heading 0, all vessels in index order) and never sees the state.  Whatever this achieves is done by the
    verifier + relevance repair alone.  No LLM is called (llm_calls stays 0)."""

    FIXED = {"primitive": "U_SWEEP", "center": [0.0, 0.0], "heading_deg": 0.0, "spacing": 0.25,
             "deflect_angle_deg": 40.0, "reasoning": "fixed uninformed answer (repair-only control)"}

    def __init__(self, name="repair_only"):
        super().__init__(name=name)

    def _ask(self, mod, inputs, snap, trig):
        self.planner_queries = getattr(self, "planner_queries", 0) + 1
        return dict(self.FIXED, vessel_order=["vessel_%d" % i for i in range(len(snap["vessels"]))]), \
            {"cached": False, "mode": "fixed", "seconds": 0.0}
