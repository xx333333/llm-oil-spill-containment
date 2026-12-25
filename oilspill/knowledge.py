"""What the fleet knows: the ONLY source of world information for every controller (and the LLM).

Sensor model: an active vessel sees free oil particles and island shorelines within `sensor_radius`.
Islands, once seen, are remembered.  Oil is only reported as currently visible, plus the last estimate
of the slick (centroid / extent / drift, with its age).  The current is measured by the vessels and the
initial spill report (noisy) is known to the operator.  Ground truth never leaves this module.
"""
import numpy as np

from .oil import CAPTURED, FREE


class FleetKnowledge:
    def __init__(self, cfg):
        self.cfg = cfg
        self.seen_islands = set()
        self.island_seen_step = {}
        self.oil_track = []          # (step, centroid) of past sightings, for drift estimation
        self.last_oil = None         # last slick estimate (dict)
        self.first_oil_step = None
        self.step = 0

    def update(self, scenario, world):
        cfg = self.cfg
        self.step = scenario.t
        act = np.array([a.state.p_pos for a in world.agents if not a.disabled]).reshape(-1, 2)
        R = cfg["sensor_radius"]
        for k, (x, y, r) in enumerate(cfg["islands"]):
            if k not in self.seen_islands and len(act) and np.min(np.linalg.norm(act - (x, y), axis=1)) - r < R:
                self.seen_islands.add(k)
                self.island_seen_step[k] = scenario.t
        oil = scenario.oil
        free = oil.pos[oil.state == FREE]
        vis = np.zeros(len(free), bool)
        if len(free) and len(act):
            d = np.linalg.norm(free[:, None, :] - act[None, :, :], axis=2).min(axis=1)
            vis = d < R
        pts = free[vis]
        self.visible_points = pts
        self.captured_count = int((oil.state == CAPTURED).sum())
        if len(pts) >= 3:
            c = pts.mean(axis=0)
            rad = float(np.percentile(np.linalg.norm(pts - c, axis=1), 90))
            if self.first_oil_step is None:
                self.first_oil_step = scenario.t
            self.oil_track.append((scenario.t, c))
            self.oil_track = self.oil_track[-40:]
            self.last_oil = {"centroid": c, "radius": rad, "n_visible": int(len(pts)), "step": scenario.t,
                             "min_xy": pts.min(axis=0), "max_xy": pts.max(axis=0)}

    def oil_drift_estimate(self):
        """Slick drift (units/step) from recent sightings; falls back to the measured current."""
        tr = [x for x in self.oil_track if x[0] >= self.step - 30]
        if len(tr) >= 8 and tr[-1][0] - tr[0][0] >= 8:
            t = np.array([x[0] for x in tr], float)
            c = np.array([x[1] for x in tr])
            v = np.polyfit(t, c, 1)[0]
            # visibility changes bias the centroid; blend with the measured current
            return 0.5 * v + 0.5 * np.array(self.cfg["current"])
        return np.array(self.cfg["current"], float)

    def snapshot(self, world):
        """JSON-friendly dict of everything the fleet knows right now (plus raw visible oil points)."""
        cfg = self.cfg
        vessels = {}
        for a in world.agents:
            vessels[a.name] = {"pos": a.state.p_pos.round(3).tolist(),
                               "vel_per_step": (a.state.p_vel * 0.1).round(4).tolist(),
                               "active": not a.disabled}
        islands = [{"id": "island_%d" % k, "center": [round(cfg["islands"][k][0], 3), round(cfg["islands"][k][1], 3)],
                    "radius": round(cfg["islands"][k][2], 3)} for k in sorted(self.seen_islands)]
        oil = None
        if self.last_oil is not None:
            lo = self.last_oil
            oil = {"centroid": lo["centroid"].round(3).tolist(), "radius": round(lo["radius"], 3),
                   "bbox": [lo["min_xy"].round(3).tolist(), lo["max_xy"].round(3).tolist()],
                   "n_visible_now": int(len(self.visible_points)), "last_seen_step": lo["step"],
                   "age_steps": self.step - lo["step"],
                   "drift_per_step": self.oil_drift_estimate().round(4).tolist()}
        return {"step": self.step,
                "vessels": vessels,
                "islands": islands,
                "oil": oil,
                "oil_points": self.visible_points.copy(),       # for deterministic controllers, never prompted raw
                "oil_captured_particles": self.captured_count,
                "current_per_step": [round(c, 4) for c in cfg["current"]],
                "coast": dict(cfg["coast"]),
                "reported_spill": [round(c, 3) for c in cfg["reported_spill"]],
                "report_uncertainty": cfg["report_noise"],
                "boom_max": cfg["boom_max"],
                "entrain_speed": cfg["entrain_speed"],
                "sensor_radius": cfg["sensor_radius"],
                "world_half": cfg["world_half"]}
