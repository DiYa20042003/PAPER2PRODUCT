"""Plot per-epoch loss and accuracy curves from a run's metrics.json (PNG).

    python scripts/plot_curves.py <run_dir>/metrics.json --out docs/endsem/curves \
        [--reference-error-percent 0.95 --reference-quote "..."]

Every plotted value is read from metrics.json. A reference line is drawn only
when its value is passed explicitly (taken from the report's PDF quote).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SERIES_1 = "#257de0"  # train
SERIES_2 = "#f47230"  # test
REFERENCE = "#8a94a3"
TEXT = "#4b5666"


def style(ax: plt.Axes, ylabel: str) -> None:
    """Recessive grid and axes, integer epoch ticks."""
    ax.set_xlabel("Epoch", color=TEXT)
    ax.set_ylabel(ylabel, color=TEXT)
    ax.grid(axis="y", color="#eef1f5", linewidth=1)
    ax.tick_params(colors=TEXT)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#d0d6de")


def main() -> int:
    """Write loss.png and accuracy.png next to each other in --out."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference-error-percent", type=float)
    parser.add_argument("--title", default="")
    args = parser.parse_args()
    metrics = json.loads(args.metrics.read_text(encoding="utf-8"))
    epochs = metrics["epochs"]
    xs = [e["epoch"] for e in epochs]
    args.out.mkdir(parents=True, exist_ok=True)
    subtitle = f"run {metrics['run_id']} · {metrics['training_samples']:,} train / {metrics['test_samples']:,} test · {metrics['device']}"

    fig, ax = plt.subplots(figsize=(7, 4.2), dpi=160)
    ax.plot(xs, [e["train_loss"] for e in epochs], color=SERIES_1, lw=2, marker="o", ms=6, label="Train loss")
    ax.plot(xs, [e["test_loss"] for e in epochs], color=SERIES_2, lw=2, marker="o", ms=6, label="Test loss")
    style(ax, "Cross-entropy loss")
    ax.set_xticks(xs)
    ax.set_title(f"{args.title}Loss per epoch\n{subtitle}", fontsize=10, color="#18202b", loc="left")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(args.out / "loss.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4.2), dpi=160)
    if all("train_accuracy" in e for e in epochs):
        ax.plot(
            xs,
            [e["train_accuracy"] * 100 for e in epochs],
            color=SERIES_1,
            lw=2,
            marker="o",
            ms=6,
            label="Train accuracy",
        )
    ax.plot(
        xs, [e["test_accuracy"] * 100 for e in epochs], color=SERIES_2, lw=2, marker="o", ms=6, label="Test accuracy"
    )
    if args.reference_error_percent is not None:
        reference_accuracy = 100 - args.reference_error_percent
        ax.axhline(
            reference_accuracy,
            color=REFERENCE,
            lw=1.5,
            ls="--",
            label=f"Paper: {args.reference_error_percent}% error = {reference_accuracy:.2f}% accuracy",
        )
    style(ax, "Accuracy (%)")
    ax.set_xticks(xs)
    ax.set_title(f"{args.title}Accuracy per epoch\n{subtitle}", fontsize=10, color="#18202b", loc="left")
    ax.legend(frameon=False, loc="lower right")
    fig.tight_layout()
    fig.savefig(args.out / "accuracy.png")
    plt.close(fig)
    print(f"saved {args.out / 'loss.png'} and {args.out / 'accuracy.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
