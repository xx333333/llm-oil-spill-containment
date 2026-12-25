"""Generate a new random environment variant (island layout, slick start, current, coast side, staging area).

  python generate_variant.py --seed 7 --out configs/variant_rand7.json
  python run.py --variant configs/variant_rand7.json --controller method

Within a variant, the episode seed additionally jitters islands, slick, current direction and breakdown time.
"""
import argparse
import json
from pathlib import Path

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--out", default=None)
ap.add_argument("--n-vessels", type=int, default=5)
ap.add_argument("--n-islands", type=int, default=4)
a = ap.parse_args()
rng = np.random.default_rng(a.seed)

side = rng.choice(["south", "north", "east", "west"])
toward = {"south": [0, -1], "north": [0, 1], "east": [1, 0], "west": [-1, 0]}[side]
u = np.array(toward, float)
perp = np.array([-u[1], u[0]])
line = float(u @ np.array([0.8, 0.8])) if side in ("north", "east") else -0.8
speed = rng.uniform(0.0035, 0.006)
cur = u * speed + perp * rng.uniform(-0.3, 0.3) * speed
slick = -u * rng.uniform(0.35, 0.6) + perp * rng.uniform(-0.4, 0.4)
# staging area on one of the two sides perpendicular to the coast
sgn = rng.choice([-1, 1])
base = perp * sgn * 0.85 + u * rng.uniform(-0.3, 0.2)
staging = [list(np.round(base - perp * sgn * 0.0 + u * (k - (a.n_vessels - 1) / 2) * 0.15, 3)) for k in range(a.n_vessels)]
islands = []
# one island between staging and the slick, the rest random (not on top of slick / staging / coast)
mid = (base + slick) / 2
islands.append([round(float(mid[0]), 3), round(float(mid[1]), 3), round(float(rng.uniform(0.12, 0.17)), 3)])
while len(islands) < a.n_islands:
    p = rng.uniform(-0.75, 0.75, 2)
    r = rng.uniform(0.07, 0.14)
    if (np.linalg.norm(p - slick) > r + 0.25 and min(np.linalg.norm(p - np.array(s)) for s in staging) > r + 0.15
            and float(-(p @ u) + abs(line)) > r + 0.1 and all(np.linalg.norm(p - i[:2]) > r + i[2] + 0.1 for i in islands)):
        islands.append([round(float(p[0]), 3), round(float(p[1]), 3), round(float(r), 3)])
cfg = {"name": "variant_rand%d" % a.seed, "description": "procedurally generated (generate_variant.py --seed %d)" % a.seed,
       "staging": staging, "coast": {"side": str(side), "line": line},
       "current": [round(float(c), 5) for c in cur], "islands": islands,
       "slick": {"center": [round(float(c), 3) for c in slick], "n": 300, "sigma": 0.07, "diffusion": 0.003, "drift_spread": 0.15},
       "breakdown": {"vessel": None, "step": int(rng.integers(100, 180))}, "max_steps": 450}
out = Path(a.out or "configs/variant_rand%d.json" % a.seed)
out.write_text(json.dumps(cfg, indent=1))
print("wrote", out)
