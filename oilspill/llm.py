"""LLM access: DSPy backend from environment variables, an on-disk response cache, and a mock mode.

Environment variables
  LLM_MODE         live | mock | auto (default auto: live if an API key / api base is set, else mock)
  LLM_MODEL        any LiteLLM/DSPy model string, default "openai/gpt-4o-mini"
                   (e.g. "anthropic/claude-haiku-4-5", "ollama_chat/llama3.1")
  LLM_API_KEY      API key (falls back to the provider's own variable, e.g. OPENAI_API_KEY)
  LLM_API_BASE     optional base URL (e.g. http://localhost:11434 for Ollama)
  LLM_TEMPERATURE  default 0.7 (runs with different seeds then also sample different LLM outputs)
  LLM_CACHE_DIR    default ./cache/llm

Every live response is stored as JSON under cache/<model>/<module>/<sha256 of inputs>.json, so re-running
an experiment replays the exact same LLM outputs at no cost.  The mock mode returns a deterministic
heuristic answer computed from the SAME inputs the LLM sees; it exists to test the pipeline offline and
its results must not be reported as LLM results.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from .config import ROOT

try:   # API keys live in ./.env (git-ignored); values already in the environment take precedence
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
except ImportError:
    pass

_LM = None


def mode():
    m = os.environ.get("LLM_MODE", "auto").lower()
    if m != "auto":
        return m
    keys = ("LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "LLM_API_BASE")
    return "live" if any(os.environ.get(k) for k in keys) else "mock"


def model_name():
    return os.environ.get("LLM_MODEL", "openai/gpt-4o-mini")


def get_lm():
    global _LM
    if _LM is None:
        import dspy
        kw = {"temperature": float(os.environ.get("LLM_TEMPERATURE", 0.7)), "max_tokens": 2000, "cache": False}
        if os.environ.get("LLM_API_KEY"):
            kw["api_key"] = os.environ["LLM_API_KEY"]
        if os.environ.get("LLM_API_BASE"):
            base = os.environ["LLM_API_BASE"].rstrip("/")
            # DSPy 3.5's native client talks to Ollama through its OpenAI-compatible API under /v1
            if model_name().startswith("ollama") and not base.endswith("/v1"):
                base += "/v1"
            kw["api_base"] = base
        _LM = dspy.LM(model_name(), **kw)
        dspy.configure(lm=_LM)
    return _LM


def cache_dir():
    d = Path(os.environ.get("LLM_CACHE_DIR", ROOT / "cache" / "llm"))
    return d / re.sub(r"[^A-Za-z0-9_.-]+", "_", model_name())


def call(module_name, predictor, inputs, output_fields, mock_fn, sample_tag=""):
    """Run `predictor(**inputs)` with caching.  Returns (outputs dict or None on failure, meta dict).

    sample_tag distinguishes independent samples of the same prompt (we use the episode seed), so five
    seeds are five independent LLM samples even if two prompts happen to be identical."""
    m = mode()
    if m == "mock":
        return mock_fn(), {"cached": False, "mode": "mock", "seconds": 0.0}
    key_src = json.dumps({"model": model_name(), "module": module_name, "inputs": inputs, "tag": sample_tag},
                         sort_keys=True, default=str)
    key = hashlib.sha256(key_src.encode()).hexdigest()[:32]
    path = cache_dir() / module_name / (key + ".json")
    if path.exists():
        rec = json.loads(path.read_text())
        return rec["outputs"], {"cached": True, "mode": "live", "seconds": 0.0, "error": rec.get("error")}
    get_lm()
    t0 = time.time()
    outputs, err = None, None
    for attempt in range(2):
        try:
            pred = predictor(**inputs)
            outputs = {f: _plain(getattr(pred, f, None)) for f in output_fields}
            if hasattr(pred, "reasoning"):
                outputs["reasoning"] = pred.reasoning
            break
        except Exception as e:
            if not _is_model_output_error(e):
                # connection / server / config problems are NOT model behaviour: never cache, fail loudly
                raise RuntimeError("LLM backend error (not cached): %s: %s" % (type(e).__name__, str(e)[:300])) from e
            err = "%s: %s" % (type(e).__name__, str(e)[:300])   # the model answered but unparseably
    secs = time.time() - t0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"inputs": inputs, "outputs": outputs, "error": err, "seconds": secs,
                                "model": model_name()}, indent=1, default=str))
    return outputs, {"cached": False, "mode": "live", "seconds": secs, "error": err}


def _is_model_output_error(e):
    """True if the model produced a response we could not parse (a legitimate, cacheable model failure)."""
    name = type(e).__name__
    return "Parse" in name or "Adapter" in name or isinstance(e, (ValueError, KeyError, TypeError)) and "LM" not in name


def _plain(v):
    if hasattr(v, "model_dump"):
        return v.model_dump()
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v
