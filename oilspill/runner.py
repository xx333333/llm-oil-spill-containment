"""Runs one episode: knowledge update -> controller (maybe replans) -> low-level control -> MPE2 step."""
import json
import time
from pathlib import Path

import numpy as np

from .config import load_variant
from .control import LowLevelController
from .env import parallel_env
from .knowledge import FleetKnowledge
from .metrics import MetricsRecorder


def run_episode(controller, variant="variant_a", seed=0, render_mode=None, gif_path=None, frame_every=3,
                log_dir=None, verbose=False):
    cfg = load_variant(variant, seed)
    env = parallel_env(cfg=cfg, render_mode="rgb_array" if gif_path and render_mode is None else render_mode)
    env.reset(seed=seed)
    raw = env.unwrapped
    scen, world = raw.scenario, raw.world
    kn = FleetKnowledge(cfg)
    scen.knowledge = kn
    llc = LowLevelController(cfg)
    rec = MetricsRecorder(cfg)
    controller.reset(cfg)
    plan = None
    frames = []
    t0 = time.time()
    steps = 0
    while env.agents:
        kn.update(scen, world)
        snap = kn.snapshot(world)
        new_plan = controller.plan(snap)
        if new_plan is not None:
            plan = new_plan
            if verbose:
                print("t=%d %s: %s" % (scen.t, controller.name, plan.label))
        slots = plan.slots if plan else {}
        if plan:
            scen.set_boom(plan.order, plan.closed)
        scen.overlay = {"slots": slots,
                        "hud": ["%s | LLM calls %d" % (controller.name, controller.llm_calls),
                                (plan.label if plan else "")[:70]]}
        known_islands = [cfg["islands"][k] for k in sorted(kn.seen_islands)]
        actions = llc.actions(world, slots, known_islands)
        env.step({a: actions[a] for a in env.agents})
        rec.record(scen, world, slots)
        steps += 1
        if render_mode == "human":
            pass                                     # MPE2 renders inside step()
        elif gif_path and steps % frame_every == 0:
            frames.append(raw.render())
    if gif_path:
        frames.append(raw.render())
    env.close()
    summary = rec.summary(scen, steps, controller)
    summary.update({"controller": controller.name, "variant": variant, "seed": seed,
                    "wall_seconds": round(time.time() - t0, 1)})
    if gif_path:
        import imageio.v2 as imageio
        Path(gif_path).parent.mkdir(parents=True, exist_ok=True)
        imageio.mimsave(gif_path, frames, duration=0.06, loop=0)
    if log_dir:
        d = Path(log_dir)
        d.mkdir(parents=True, exist_ok=True)
        stem = "%s__%s__s%d" % (controller.name, Path(str(variant)).stem, seed)
        import pandas as pd
        pd.DataFrame(rec.rows).to_csv(d / (stem + "__timeseries.csv"), index=False)
        with open(d / (stem + "__decisions.jsonl"), "w") as f:
            for dec in controller.decisions:
                f.write(json.dumps(dec, default=_jsonable) + "\n")
        (d / (stem + "__events.json")).write_text(json.dumps(scen.events))
    return summary


def _jsonable(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    return str(o)
