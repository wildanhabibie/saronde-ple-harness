#!/usr/bin/env python3
"""Generate the 3 required Writeup figures.

Figure 1 (architecture) is drawn from the harness design.
Figures 2-3 read real dev-run data from ../artifacts/manifest.json when it
exists; without a dev run they render clearly-labelled draft placeholders.
Never present placeholder numbers as dev-set results.
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "..", "artifacts", "manifest.json")


def architecture():
    fig, ax = plt.subplots(figsize=(10, 5.2))
    ax.set_xlim(0, 10); ax.set_ylim(0, 5.2); ax.axis("off")
    boxes = [
        (0.2, 2.0, 1.9, 1.4, "Evaluator\n(task container)\nexec / files / MCP"),
        (2.7, 2.0, 1.9, 1.4, "Forced inventory\n+ constraint\nregister"),
        (5.2, 2.0, 1.9, 1.4, "Model loop\n(units discipline,\ndouble calculation)"),
        (7.7, 2.0, 1.9, 1.4, "Audit gate\nfinish refused\nuntil verified"),
        (5.2, 0.3, 1.9, 1.1, "Worklog on disk\n(context compaction)"),
        (2.7, 0.3, 1.9, 1.1, "Usage + cost\nreporting per call"),
    ]
    for x, y, w, h, label in boxes:
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.08",
                                    fc="#eef3fb", ec="#2456a6", lw=1.4))
        ax.text(x + w / 2, y + h / 2, label, ha="center", va="center", fontsize=9)
    for x0, x1 in [(2.1, 2.7), (4.6, 5.2), (7.1, 7.7)]:
        ax.annotate("", xy=(x1, 2.7), xytext=(x0, 2.7),
                    arrowprops=dict(arrowstyle="->", lw=1.6, color="#2456a6"))
    ax.annotate("", xy=(6.15, 2.0), xytext=(6.15, 1.4),
                arrowprops=dict(arrowstyle="<->", lw=1.2, color="#666666"))
    ax.set_title("Saronde Verify-First harness architecture", fontsize=13, weight="bold")
    fig.tight_layout(); fig.savefig(os.path.join(HERE, "fig1_architecture.png"), dpi=200)
    plt.close(fig)


def dev_data():
    if not os.path.exists(MANIFEST):
        return None
    with open(MANIFEST) as f:
        manifest = json.load(f)
    tasks = manifest.get("tasks") or {}
    rewards = [t.get("reward") for t in tasks.values() if isinstance(t.get("reward"), (int, float))]
    return rewards or None


def score_vs_cost(rewards):
    fig, ax = plt.subplots(figsize=(8, 4.6))
    if rewards:
        ax.scatter(range(1, len(rewards) + 1), rewards)
        ax.axhline(sum(rewards) / len(rewards), ls="--",
                   label=f"mean {sum(rewards)/len(rewards):.3f}")
        ax.set_xlabel("Dev task (manifest order)"); ax.set_ylabel("Score 0-1")
        ax.set_title("Dev-set score per task (from artifacts/manifest.json)")
        ax.legend()
    else:
        ax.text(0.5, 0.5, "DRAFT PLACEHOLDER\nNo dev run yet: score-vs-cost\nwill be plotted from artifacts/manifest.json",
                ha="center", va="center", fontsize=12, color="#aa3333")
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title("Score vs cost (awaiting dev run)")
    fig.tight_layout(); fig.savefig(os.path.join(HERE, "fig2_score_vs_cost.png"), dpi=200)
    plt.close(fig)


def failure_breakdown(rewards):
    fig, ax = plt.subplots(figsize=(8, 4.6))
    if rewards:
        bins = [sum(1 for r in rewards if r == 0),
                sum(1 for r in rewards if 0 < r < 0.138),
                sum(1 for r in rewards if 0.138 <= r < 0.5),
                sum(1 for r in rewards if r >= 0.5)]
        ax.bar(["0", "0-0.138", "0.138-0.5", ">=0.5"], bins, color="#2456a6")
        ax.set_ylabel("Dev tasks"); ax.set_xlabel("Score band")
        ax.set_title("Dev-set failure breakdown (from artifacts/manifest.json)")
    else:
        ax.text(0.5, 0.5, "DRAFT PLACEHOLDER\nNo dev run yet: failure breakdown\nwill be counted from artifacts/manifest.json",
                ha="center", va="center", fontsize=12, color="#aa3333")
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title("Failure breakdown (awaiting dev run)")
    fig.tight_layout(); fig.savefig(os.path.join(HERE, "fig3_failure_breakdown.png"), dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    rewards = dev_data()
    architecture(); score_vs_cost(rewards); failure_breakdown(rewards)
    print("figures written;", "dev rewards found" if rewards else "no dev manifest yet (draft placeholders)")
