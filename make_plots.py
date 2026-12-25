"""Plots + summary tables from results/runs.csv and results/logs/*__timeseries.csv.

  python make_plots.py [results_dir]

Every bar is the mean over seeds, the error bar is +-1 std, and every individual run is drawn as a dot,
so the variability is visible rather than hidden in an average.
"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from oilspill.registry import ABLATIONS, MAIN

# fixed colour per controller (categorical slots in fixed order; colour follows the entity)
COLORS = {"method": "#257de0", "naive_llm": "#f47230", "handcoded": "#00b894",
          "abl_fixed_interval": "#f2a600", "abl_flat_text": "#ee7fac", "abl_raw_waypoints": "#008a17",
          "abl_no_verifier": "#6a4ce2", "repair_only": "#ec4647"}
LABELS = {"method": "method\n(ours)", "naive_llm": "naive\nLLM", "handcoded": "hand-\ncoded",
          "abl_fixed_interval": "no\nevents", "abl_flat_text": "no scene\ngraph",
          "abl_raw_waypoints": "no\nprimitives", "abl_no_verifier": "no\nverifier", "repair_only": "repair\nonly"}
VARIANT_LABEL = {"variant_a": "variant A (development)", "variant_b": "variant B (held-out)"}
TEXT = "#333333"

plt.rcParams.update({"font.size": 9, "axes.edgecolor": "#999999", "axes.labelcolor": TEXT, "xtick.color": TEXT,
                     "ytick.color": TEXT, "axes.titlesize": 10, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6, "axes.axisbelow": True})


def _bars(ax, df, controllers, metric, title):
    xs = np.arange(len(controllers))
    for x, c in zip(xs, controllers):
        v = df.loc[df.controller == c, metric].dropna().astype(float).values
        if not len(v):
            continue
        ax.bar(x, v.mean(), width=0.6, color=COLORS[c], alpha=0.85, edgecolor="white", linewidth=2)
        sd = v.std(ddof=0)
        ax.errorbar(x, v.mean(), yerr=[[min(sd, v.mean() - min(0, v.min()))], [sd]], color=TEXT, capsize=3, lw=1)
        jit = np.linspace(-0.15, 0.15, len(v)) if len(v) > 1 else [0]
        ax.scatter(x + np.asarray(jit), v, s=12, color="white", edgecolor=TEXT, linewidth=0.7, zorder=3)
    ax.set_xticks(xs)
    ax.set_xticklabels([LABELS[c] for c in controllers], fontsize=7.5)
    ax.set_title(title)


def bar_grid(df, controllers, metrics, fname, suptitle):
    variants = [v for v in ["variant_a", "variant_b"] if v in set(df.variant)]
    fig, axes = plt.subplots(len(variants), len(metrics), figsize=(max(3.1, 0.72 * len(controllers)) * len(metrics), 2.9 * len(variants)), squeeze=False)
    for r, v in enumerate(variants):
        d = df[df.variant == v]
        for k, (m, t) in enumerate(metrics):
            _bars(axes[r][k], d, [c for c in controllers if c in set(df.controller)], m, t)
        axes[r][0].set_ylabel(VARIANT_LABEL.get(v, v), fontsize=9, fontweight="bold")
    fig.suptitle(suptitle, fontsize=11)
    fig.tight_layout()
    fig.savefig(fname, dpi=140)
    plt.close(fig)


def timeseries(out, df, controllers, fname, suptitle):
    variants = [v for v in ["variant_a", "variant_b"] if v in set(df.variant)]
    mets = [("formation_error", "formation error (mean dist. to slot)"), ("boom_integrity", "boom integrity (intact links)"),
            ("captured", "oil captured (particles)")]
    fig, axes = plt.subplots(len(variants), len(mets), figsize=(4.2 * len(mets), 2.9 * len(variants)), squeeze=False)
    for r, v in enumerate(variants):
        for c in controllers:
            series = []
            for f in sorted((out / "logs").glob("%s__%s__s*__timeseries.csv" % (c, v))):
                series.append(pd.read_csv(f).set_index("t"))
            if not series:
                continue
            T = max(s.index.max() for s in series)
            for k, (m, t) in enumerate(mets):
                # after an episode ends its last value is carried forward
                M = np.array([s[m].reindex(range(1, T + 1)).ffill().values for s in series], float)
                mu, sd = np.nanmean(M, 0), np.nanstd(M, 0)
                ax = axes[r][k]
                ax.plot(range(1, T + 1), mu, color=COLORS[c], lw=2, label=LABELS[c].replace("\n", " "))
                ax.fill_between(range(1, T + 1), mu - sd, mu + sd, color=COLORS[c], alpha=0.15, lw=0)
                ax.set_title(t)
                ax.set_xlabel("step")
        axes[r][0].set_ylabel(VARIANT_LABEL.get(v, v), fontsize=9, fontweight="bold")
    axes[0][0].legend(fontsize=7.5, frameon=False)
    fig.suptitle(suptitle, fontsize=11)
    fig.tight_layout()
    fig.savefig(fname, dpi=140)
    plt.close(fig)


def summary_table(df, controllers, metrics):
    lines = []
    for v in sorted(set(df.variant)):
        lines.append("\n### %s\n" % VARIANT_LABEL.get(v, v))
        lines.append("| controller | " + " | ".join(t for _, t in metrics) + " |")
        lines.append("|---" * (len(metrics) + 1) + "|")
        for c in controllers:
            d = df[(df.variant == v) & (df.controller == c)]
            if d.empty:
                continue
            cells = []
            for m, _ in metrics:
                x = d[m].astype(float)
                cells.append("%.2f ± %.2f [%.2f, %.2f]" % (x.mean(), x.std(ddof=0), x.min(), x.max()))
            lines.append("| %s (n=%d) | " % (LABELS[c].replace("\n", " "), len(d)) + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(out="results"):
    out = Path(out)
    df = pd.read_csv(out / "runs.csv")
    if "error" in df:
        bad = df[df["error"].notna()]
        if len(bad):
            print("WARNING: %d runs failed and are excluded" % len(bad))
        df = df[df["error"].isna()]
    meta = json.loads((out / "meta.json").read_text()) if (out / "meta.json").exists() else {}
    tag = "  [LLM: %s%s]" % (meta.get("llm_model", "?"), ", MOCK - NOT REAL LLM RESULTS" if meta.get("llm_mode") == "mock" else "")
    figs = out / "figures"
    figs.mkdir(exist_ok=True)
    main_c = [c for c in MAIN if c in set(df.controller)]
    abl_c = [c for c in ABLATIONS if c in set(df.controller)]
    bar_grid(df, main_c, [("contained_pct", "oil contained (%)"), ("beached_pct", "oil reaching coast (%)"),
                          ("boom_integrity_mean", "boom integrity (t>=60)"), ("collisions", "collisions")],
             figs / "fig1_main_outcomes.png", "Baselines vs method: outcome per run (bar = mean, whisker = ±1 SD, dots = seeds)" + tag)
    bar_grid(df, main_c, [("formation_error_mean", "formation error (t>=60)"), ("min_vv_gap", "min vessel-vessel gap"),
                          ("min_vi_gap", "min vessel-island gap"), ("near_misses", "near-misses"),
                          ("steps", "steps to finish"), ("llm_calls", "LLM calls")],
             figs / "fig2_safety_efficiency.png", "Formation, safety and cost per run" + tag)
    timeseries(out, df, main_c, figs / "fig3_timeseries.png", "Over time: mean ± 1 SD across seeds" + tag)
    if len(abl_c) > 1:
        bar_grid(df, abl_c, [("contained_pct", "oil contained (%)"), ("boom_integrity_mean", "boom integrity (t>=60)"),
                             ("collisions", "collisions"), ("llm_calls", "LLM calls")],
                 figs / "fig4_ablation.png", "Ablation: method with one component removed; repair-only = no LLM, fixed answer + verifier" + tag)
    metrics = [("contained_pct", "contained %"), ("beached_pct", "beached %"), ("boom_integrity_mean", "boom integrity"),
               ("formation_error_mean", "formation err"), ("min_vv_gap", "min v-v gap"), ("min_vi_gap", "min v-island gap"),
               ("collisions", "collisions"), ("near_misses", "near-misses"), ("steps", "steps"), ("llm_calls", "LLM calls"),
               ("verifier_repairs", "verifier repairs")]
    md = ["# Results summary%s\n" % tag, "Cells: mean ± std [min, max] over seeds.\n", "## Baselines vs method",
          summary_table(df, main_c, metrics)]
    if len(abl_c) > 1:
        md += ["\n## Ablation", summary_table(df, abl_c, metrics)]
    succ = df.groupby(["variant", "controller"])["success"].mean().unstack(0).round(2)
    md += ["\n## Success rate (contained >= 60% and zero collisions)\n", succ.to_markdown() if hasattr(succ, "to_markdown") else succ.to_string()]
    (out / "summary.md").write_text("\n".join(md) + "\n")
    print("wrote figures to %s and %s" % (figs, out / "summary.md"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results")
