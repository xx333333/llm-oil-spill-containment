"""Low-level deterministic controller, run every tick for every vessel.

Tracks the vessel's assigned slot with a saturated P-controller on velocity, compensates the measured
current, and adds potential-field terms: repulsion from other vessels, from KNOWN islands (with a
tangential 'circulation' term so vessels slide around an island instead of stalling in front of it),
from the coast and from the edge of the operating area.  It never uses unobserved islands.
"""
import numpy as np

from .config import coast_distance, coast_normal

DT = 0.1
KP = 2.0              # slot attraction (1/s)
KV = 4.0              # velocity tracking gain
SLOW_RADIUS = 0.12    # start slowing down this close to the slot
VESSEL_SAFE = 0.17    # vessel-vessel repulsion range (centre distance)
ISLAND_SAFE = 0.10    # island repulsion range (from the shoreline)
EDGE_SAFE = 0.08


def _norm(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else np.zeros_like(v)


class LowLevelController:
    def __init__(self, cfg):
        self.cfg = cfg
        self.vmax = cfg["max_speed"]
        self.current = np.array(cfg["current"]) / DT      # units / second

    def desired_velocity(self, i, pos, slot, all_pos, active, islands):
        cfg = self.cfg
        p = pos[i]
        to = slot - p
        dist = np.linalg.norm(to)
        speed = self.vmax * min(1.0, dist / SLOW_RADIUS) if dist > 0.005 else 0.0
        v = _norm(to) * min(speed, KP * dist + 0.02 if dist > 0.005 else 0.0)

        # islands: repulsion + tangential circulation when the island blocks the way to the slot
        for x, y, r in islands:
            c = np.array([x, y])
            rel = p - c
            d_edge = np.linalg.norm(rel) - r - cfg["vessel_size"]
            radial = _norm(rel)
            if d_edge < ISLAND_SAFE:
                v += radial * self.vmax * 1.5 * (ISLAND_SAFE - d_edge) / ISLAND_SAFE
            if d_edge < 0.25 and dist > 0.02:
                # is the island between us and the slot?
                seg = slot - p
                tt = np.clip(np.dot(c - p, seg) / (seg @ seg + 1e-12), 0, 1)
                closest = p + tt * seg
                if np.linalg.norm(closest - c) < r + cfg["vessel_size"] + 0.04 and tt > 0:
                    tan = np.array([-radial[1], radial[0]])
                    if np.dot(tan, seg) < 0:
                        tan = -tan
                    w = np.clip((0.25 - d_edge) / 0.2, 0, 1)
                    v = (1 - w) * v + w * tan * self.vmax

        # other vessels (disabled ones are obstacles too)
        for j in range(len(pos)):
            if j == i:
                continue
            rel = p - pos[j]
            d = np.linalg.norm(rel)
            if d < VESSEL_SAFE:
                v += _norm(rel if d > 1e-6 else np.array([1.0, 0.0])) * self.vmax * 2.0 * (VESSEL_SAFE - d) / VESSEL_SAFE

        # coast and operating-area edges
        dc = coast_distance(cfg, p)[0] - cfg["vessel_size"]
        if dc < EDGE_SAFE:
            v += -coast_normal(cfg) * self.vmax * (EDGE_SAFE - dc) / EDGE_SAFE
        h = cfg["world_half"] - cfg["vessel_size"]
        for ax in (0, 1):
            if p[ax] > h - EDGE_SAFE:
                v[ax] -= self.vmax * (p[ax] - h + EDGE_SAFE) / EDGE_SAFE
            if p[ax] < -h + EDGE_SAFE:
                v[ax] += self.vmax * (-h + EDGE_SAFE - p[ax]) / EDGE_SAFE
        n = np.linalg.norm(v)
        if n > self.vmax:
            v = v / n * self.vmax
        return v

    def actions(self, world, slots, islands):
        """slots: dict vessel name -> (x, y) target (missing = hold).  islands: KNOWN islands (x, y, r)."""
        pos = np.array([a.state.p_pos for a in world.agents])
        active = [not a.disabled for a in world.agents]
        out = {}
        for i, a in enumerate(world.agents):
            if a.disabled:
                out[a.name] = np.zeros(5, np.float32)
                continue
            slot = np.asarray(slots.get(a.name, a.state.p_pos), float)
            v_des = self.desired_velocity(i, pos, slot, pos, active, islands)
            # compensate the current (vessels drift with it after each step)
            v_cmd = v_des - self.current
            u = KV * (v_cmd - a.state.p_vel) / a.accel
            ux, uy = np.clip(u, -1, 1)
            out[a.name] = np.array([0.0, max(-ux, 0), max(ux, 0), max(-uy, 0), max(uy, 0)], np.float32)
        return out
