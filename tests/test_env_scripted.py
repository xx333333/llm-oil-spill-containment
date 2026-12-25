"""Step 1 check: environment + rendering with scripted movement (no controller logic)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import imageio.v2 as imageio
import numpy as np
from oilspill.config import load_variant
from oilspill.env import parallel_env
from oilspill.knowledge import FleetKnowledge

for variant in ("variant_a", "variant_b"):
    cfg = load_variant(variant, seed=0)
    env = parallel_env(cfg=cfg, render_mode="rgb_array")
    env.reset(seed=0)
    raw = env.unwrapped
    kn = FleetKnowledge(cfg); raw.scenario.knowledge = kn
    frames = []
    t = 0
    while env.agents:
        kn.update(raw.scenario, raw.world)
        # scripted: everyone heads east-northeast slowly
        act = np.array([0, 0, 0.5, 0, 0.3], np.float32)
        env.step({a: act for a in env.agents})
        if t % 6 == 0:
            frames.append(raw.render())
        t += 1
    c = raw.scenario.oil.counts()
    print(variant, "steps", t, c, "seen islands", sorted(kn.seen_islands), "events", raw.scenario.events)
    imageio.mimsave("results/scratch_%s.gif" % variant, frames, duration=0.08)
