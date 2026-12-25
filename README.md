# LLM-guided oil spill containment

Five simulated response boats drag a containment boom between them to catch a drifting, spreading oil slick
before it reaches a protected coastline. There are islands in the way, and one boat breaks down partway through
the mission. An LLM (`openai/gpt-4o-mini`) picks the formations at the mission level, a verifier checks and repairs
every plan, and a simple deterministic controller drives the boats.

| My method | Hand-coded baseline |
|---|---|
| ![My method on variant A, seed 0](docs/method_dev.gif) | ![Hand-coded baseline on variant A, seed 0](docs/handcoded_dev.gif) |

**Oil contained (mean of 5 runs):** 85% vs. 66% hand-coded on the map I developed on, and 63% vs. 54% on a held-out
map. On the held-out map, the verifier on its own did about as well as the full method (see [Results](#6-results-gpt-4o-mini-5-seeds-per-setting)).

This was my final project for a robotics course at McGill (December 2026). The problem it tackles is coordinated
formation control and obstacle avoidance.

## 1. Install

I used Python 3.13 on macOS. The versions in `requirements.txt` are pinned to exactly what I ran.

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

You only need an API key if you want **new** LLM calls. All the results can be reproduced without one (see section 4).

If you do want new calls, put your key in a `.env` file in the repo root:
```
OPENAI_API_KEY=sk-...
```
`.env` is git-ignored. It gets loaded automatically with python-dotenv.

## 2. Run one mission

```
python run.py --controller method --variant variant_a --seed 0 --gif results/gifs/method_a.gif
python run.py --controller handcoded --variant variant_b --human      # opens a window (local only)
```

This prints the metrics as JSON. `--gif` saves an animation, and `--human` shows it live.

**Controllers:**
- `handcoded`: no LLM, a fixed U formation plus potential-field avoidance.
- `naive_llm`: the naive baseline. Every 25 steps it gets the state as plain text and returns raw waypoints.
- `method`: my method (see below).
- Ablations, each with one part of my method removed:
  - `abl_fixed_interval` (no event triggers)
  - `abl_flat_text` (no scene graph)
  - `abl_raw_waypoints` (no primitive library)
  - `abl_no_verifier`
- `repair_only`: a control with no LLM at all. The planner always gives the same dumb answer, so the verifier does all the work.

**LLM settings (environment variables):**
- `LLM_MODEL`: default `openai/gpt-4o-mini`. This is the model used for every LLM controller in my results.
- `LLM_MODE`:
  - `live`: real LLM, with the cache checked first.
  - `mock`: an offline heuristic, only for testing the code. It is **not** an LLM result.
  - `auto` (default): `live` if a key is set, otherwise `mock`.
- `LLM_API_BASE`: optional, e.g. for a local Ollama server.

## 3. Environment variants

* `configs/variant_a.json`: the variant I **developed** on.
  * Harbour in the west, coast in the south, current pushing the oil south.
  * A big island sits between the harbour and the slick.
* `configs/variant_b.json`: **held-out** test variant (I didn't tune anything on it).
  * Harbour in the north, coast in the east, stronger current flowing east.
  * The slick starts in the west, there are 5 islands in different spots, and a random boat breaks down.
* The `--seed` jitters the island positions, the slick start, the current direction, the breakdown time and the
  noisy "spill reported near (x, y)" message.
* To make a brand-new random layout:
  ```
  python generate_variant.py --seed 7 --out configs/variant_rand7.json
  python run.py --controller method --variant configs/variant_rand7.json
  ```

## 4. Reproduce the results and plots (no API key needed)

**Just the plots and tables** (fastest, takes a few seconds, no LLM involved). This rebuilds
`results/live/figures/fig1-4`, `results/live/summary.md` and the transcript from `runs.csv` and the per-run logs:
```
python make_plots.py results/live
python make_transcript.py --results results/live --controller method --variant variant_a --seed 0
```

**Re-running the whole experiment from the LLM cache.** Every gpt-4o-mini response I got is saved in
`cache/llm/openai_gpt-4o-mini/` (one JSON per call, keyed by the model name plus the exact prompt plus the seed).
The simulation is deterministic, so a re-run sends exactly the same prompts and every answer comes out of the
cache. You need no key and it costs nothing:
```
LLM_MODE=live LLM_MODEL=openai/gpt-4o-mini python run_experiments.py --out results/replay --workers 4
LLM_MODE=mock python run_experiments.py --controllers repair_only --out results/replay --append
```
(The `repair_only` control never calls an LLM, so it is run separately.) If a prompt ever misses the cache and
there's no key, the run stops with an error instead of quietly faking an answer.

## 5. How it works

```
FleetKnowledge (only what the boats have observed)
   |
   v                                                       every tick
Controller.plan(snapshot) --> Plan{slots, boom order} --> potential-field controller --> MPE2 step
```

* **Oil:** 300 particles. They drift with the current, spread out, slide around islands and beach on the coast.
* **Boom:** a link between consecutive working boats. It breaks if they're more than 0.32 apart.
  Oil crossing an intact link is caught, unless it crosses too fast, in which case it slips under the boom
  (that's how real booms fail).
* **Partial observability:** boats only see oil and islands within 0.45 of themselves. `oilspill/knowledge.py`
  is the only file that reads the true world state, and every prompt is built from its snapshot. Unseen islands
  are drawn faded in the GIFs, just for whoever is watching.
* **My method** (`oilspill/controllers/method.py`):
  * **When it calls the LLM:** only on events (start, slick spotted, new island near the formation, boat lost,
    slick escaping, slick lost, heartbeat).
  * **What the LLM sees:** a JSON scene graph of what's been observed, plus a short history of its own past decisions.
  * **What it returns:** a typed DSPy `ChainOfThought` signature with a formation primitive (U_SWEEP, J_DEFLECT,
    ENCIRCLE, LINE_ABREAST, COLUMN, HOLD), its parameters and the boat order.
  * **The verifier** (`oilspill/verifier.py`) runs before anything moves:
    * clips the spacing;
    * fixes the boat list;
    * shifts formations off islands and land;
    * runs a relevance check. If the formation is far from where the oil is heading, the LLM gets one retry with
      the reason. If the retry is still bad, the centre is moved onto the predicted oil path.
* **Metrics** (`oilspill/metrics.py`):
  * % of oil contained / beached;
  * boom integrity and formation error over time;
  * minimum boat-boat and boat-island gaps;
  * collisions and near-misses;
  * steps to finish, LLM calls, verifier repairs.

## 6. Results (gpt-4o-mini, 5 seeds per setting)

Full tables are in `results/live/summary.md`, plots in `results/live/figures/`, and an annotated LLM transcript is in
`results/live/transcript_method_variant_a_s0.md`.

| oil contained % (mean ± sd) | variant A (dev) | variant B (held-out) |
|---|---|---|
| hand-coded | 65.5 ± 10.9 | 54.4 ± 20.2 |
| naive LLM | 0.0 ± 0.0 | 0.0 ± 0.0 |
| method | 85.1 ± 12.7 | 62.9 ± 16.7 |
| repair-only (no LLM) | 60.1 ± 9.0 | 61.5 ± 17.8 |
| method without verifier | 6.1 ± 13.6 | 12.0 ± 17.9 |

What I take from this, honestly:
* **Naive LLM:** it basically re-sends the boats to where they already are, so they never reach the oil.
* **Development variant:** my method clearly wins.
* **Held-out variant:** it is only about as good as the verifier on its own (the repair-only control).
* **The verifier** is the part that matters most.
* **Primitives:** gpt-4o-mini picked J_DEFLECT for almost every decision, so the primitive library was barely used.

## Files

```
oilspill/   env.py oil.py render.py knowledge.py prompts.py primitives.py control.py verifier.py
            llm.py metrics.py runner.py registry.py config.py
            controllers/  base.py handcoded.py naive_llm.py method.py
configs/    variant_a.json variant_b.json
cache/llm/openai_gpt-4o-mini/   all cached LLM responses
results/live/                   runs.csv, summary.md, figures/, transcript, logs/ (per-step time series, prompts, replies)
run.py  run_experiments.py  make_plots.py  make_transcript.py  generate_variant.py  tests/
```

Only two GIFs are included, to keep the repo small. `run.py --gif ...` makes more.

## Simplifications

* Boats are point masses: no heading or turning.
* Captured oil just disappears (as if it was skimmed).
* The boom only has a length limit and the crossing-speed rule, no real physics.
* The coast is a straight line.

## AI tools used

I used Claude, including Claude Code, throughout the project to assist with coding, debugging, and refining the
implementation. Claude was also used to brainstorm project ideas, assess feasibility, and help organize the report
structure. The final project topic and overall direction were primarily my own, with Claude providing feedback and
guidance during the planning process.
