"""Controller interface shared by the hand-coded baseline, the naive LLM and the proposed method.

A controller only ever sees `snap` (FleetKnowledge.snapshot: observed information) and returns a Plan
(or None to keep the current one).  The low-level controller then tracks the plan's slots every tick.
"""
from dataclasses import dataclass, field

import numpy as np

from ..primitives import formation_slots


@dataclass
class Plan:
    slots: dict                      # vessel name -> (x, y)
    order: list                      # boom order, vessel indices
    closed: bool = False             # boom closes into a ring
    label: str = ""                  # shown in the HUD / logs
    primitive: str = "RAW"


@dataclass
class Controller:
    name: str = "controller"
    llm_calls: int = 0
    decisions: list = field(default_factory=list)   # transcript entries (dicts)
    verifier_repairs: int = 0
    verifier_rejects: int = 0
    llm_failures: int = 0
    llm_seconds: float = 0.0
    relevance_retries: int = 0       # LLM re-asked because its formation was far from the oil's path
    relevance_repairs: int = 0       # ... and still far after the retry: centre moved deterministically

    def reset(self, cfg):
        self.cfg = cfg
        self.names = ["vessel_%d" % i for i in range(cfg["n_vessels"])]

    def plan(self, snap):
        raise NotImplementedError


def active_names(snap):
    return [n for n, v in snap["vessels"].items() if v["active"]]


def index_of(name):
    return int(name.split("_")[1])


def plan_from_primitive(snap, primitive, center, heading_deg, spacing, order_names, angle_deg=40.0, label=""):
    """Build a Plan from a primitive; order_names lists the vessels in boom order (active ones get slots)."""
    order_names = [n for n in order_names if snap["vessels"][n]["active"]]
    pos = np.array([snap["vessels"][n]["pos"] for n in order_names]).reshape(-1, 2)
    slots, closed = formation_slots(primitive, len(order_names), center, heading_deg, spacing, positions=pos,
                                    angle_deg=angle_deg)
    return Plan(slots={n: tuple(s) for n, s in zip(order_names, slots)},
                order=[index_of(n) for n in order_names], closed=closed,
                label=label or "%s c=(%.2f,%.2f) hdg=%.0f sp=%.2f" % (primitive, center[0], center[1], heading_deg, spacing),
                primitive=primitive)


def best_order(names, slots, positions):
    """Pick the boom order (given or reversed) that minimises total travel to the slots."""
    fwd = sum(np.linalg.norm(np.subtract(positions[n], s)) for n, s in zip(names, slots))
    rev = sum(np.linalg.norm(np.subtract(positions[n], s)) for n, s in zip(names[::-1], slots))
    return names if fwd <= rev else names[::-1]
