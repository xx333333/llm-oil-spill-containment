"""Variant configuration: a JSON file fixes the layout, a seed perturbs it.

Units: the world is the square [-1, 1]^2.  Speeds of oil and current are in world units per simulation
step; vessel speeds follow MPE2 (units per second, dt = 0.1 s per step).
"""
import copy
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "configs"

DEFAULTS = {
    "name": "unnamed",
    "world_half": 1.0,
    "n_vessels": 5,
    "vessel_size": 0.035,
    "sensor_radius": 0.45,       # a vessel sees oil and island shorelines within this distance
    "max_speed": 0.4,            # units / second  (0.04 units / step)
    "accel": 3.0,
    "boom_max": 0.32,            # a boom segment exists only if its two vessels are at most this far apart
    "entrain_speed": 0.006,      # oil crossing a boom faster than this (units/step) slips under it
    "max_steps": 450,
    "staging": [],               # vessel start positions
    "coast": {"side": "south", "line": -0.8},   # land is y < -0.8 for side=south
    "current": [0.0, -0.004],    # units / step
    "islands": [],               # [x, y, radius]
    "slick": {"center": [0.0, 0.5], "n": 300, "sigma": 0.07, "diffusion": 0.003, "drift_spread": 0.15},
    "report_noise": 0.12,        # error of the initial spill report given to the operator
    "breakdown": {"vessel": 2, "step": 150},
    "jitter": {"slick": 0.06, "islands": 0.03, "current_angle_deg": 10.0, "breakdown_step": 20,
               "staging": 0.03},
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_variant(name_or_path, seed=0):
    """Load configs/<name>.json (or a path) and apply seed-dependent perturbations."""
    path = Path(name_or_path)
    if not path.suffix:
        path = CONFIG_DIR / (str(name_or_path) + ".json")
    raw = json.loads(path.read_text())
    cfg = _merge(DEFAULTS, raw)
    rng = np.random.default_rng(seed)
    j = cfg["jitter"]

    cfg["slick"]["center"] = list(np.array(cfg["slick"]["center"]) + rng.uniform(-j["slick"], j["slick"], 2))
    cfg["islands"] = [[x + rng.uniform(-j["islands"], j["islands"]), y + rng.uniform(-j["islands"], j["islands"]), r]
                      for x, y, r in cfg["islands"]]
    ang = np.deg2rad(rng.uniform(-j["current_angle_deg"], j["current_angle_deg"]))
    c = np.array(cfg["current"])
    cfg["current"] = [float(c[0] * np.cos(ang) - c[1] * np.sin(ang)), float(c[0] * np.sin(ang) + c[1] * np.cos(ang))]
    cfg["staging"] = [[x + rng.uniform(-j["staging"], j["staging"]), y + rng.uniform(-j["staging"], j["staging"])]
                      for x, y in cfg["staging"]]
    bd = cfg["breakdown"]
    if bd is not None:
        if bd.get("vessel") is None:
            bd["vessel"] = int(rng.integers(1, cfg["n_vessels"] - 1))
        bd["step"] = int(bd["step"] + rng.integers(-j["breakdown_step"], j["breakdown_step"] + 1))
    # the operator only has a noisy report of where the spill is
    cfg["reported_spill"] = list(np.array(cfg["slick"]["center"]) + rng.normal(0, cfg["report_noise"], 2))
    cfg["seed"] = int(seed)
    cfg["n_vessels"] = len(cfg["staging"])
    return cfg


def coast_land_mask(cfg, pts):
    """True for points on land (beyond the protected coastline)."""
    pts = np.atleast_2d(pts)
    side, line = cfg["coast"]["side"], cfg["coast"]["line"]
    return {"south": pts[:, 1] < line, "north": pts[:, 1] > line,
            "west": pts[:, 0] < line, "east": pts[:, 0] > line}[side]


def coast_distance(cfg, pts):
    """Signed distance from the coastline, positive at sea."""
    pts = np.atleast_2d(pts)
    side, line = cfg["coast"]["side"], cfg["coast"]["line"]
    return {"south": pts[:, 1] - line, "north": line - pts[:, 1],
            "west": pts[:, 0] - line, "east": line - pts[:, 0]}[side]


def coast_normal(cfg):
    """Unit vector pointing from sea towards land."""
    return np.array({"south": [0, -1], "north": [0, 1], "west": [-1, 0], "east": [1, 0]}[cfg["coast"]["side"]], float)
