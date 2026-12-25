"""Run a single mission.

  python run.py --controller method --variant variant_a --seed 0 --gif results/gifs/demo.gif
  python run.py --controller handcoded --variant variant_b --human        # live window (local machine)
"""
import argparse
import json

from oilspill.llm import mode, model_name
from oilspill.registry import CONTROLLERS, make
from oilspill.runner import run_episode

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--controller", default="method", choices=sorted(CONTROLLERS))
    ap.add_argument("--variant", default="variant_a", help="config name in configs/ or a path to a JSON file")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--gif", default=None, help="save an animated GIF (rgb_array rendering)")
    ap.add_argument("--human", action="store_true", help="render in a window (render_mode='human')")
    ap.add_argument("--log-dir", default="results/scratch")
    a = ap.parse_args()
    print("LLM mode: %s (model %s)" % (mode(), model_name()))
    s = run_episode(make(a.controller), a.variant, a.seed, render_mode="human" if a.human else None,
                    gif_path=a.gif, log_dir=a.log_dir, verbose=True)
    print(json.dumps(s, indent=1))
