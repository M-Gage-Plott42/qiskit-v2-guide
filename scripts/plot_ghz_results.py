"""Plot GHZ+ estimates and one-sided lower limits from a validated local record."""

import argparse
from pathlib import Path

import matplotlib

from scripts.research_records import ROOT, read_json
from src.hardware_benchmarking.ghz import WIDTHS, validate_ghz


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/hardware-benchmarking/ghz-benchmark.png")
    args = parser.parse_args()
    try:
        record = read_json(args.record)
        validate_ghz(record)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    if record["target"] is None:
        parser.error("the plot requires a record produced with --fake-backend")

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axis = plt.subplots(figsize=(8.0, 4.8), layout="constrained")
    for arm, offset, label, style in (
        ("ideal", -0.08, "Ideal simulation", {"color": "#175e87", "marker": "o"}),
        ("snapshot", 0.08, "Calibration-snapshot simulation", {"color": "#a8431b", "marker": "s"}),
    ):
        estimates, lower = [], []
        for width in WIDTHS:
            summary = record["widths"][str(width)][arm]["summary"]["plus"]
            estimates.append(summary["fidelity_lower_bound_estimate"])
            lower.append(summary["fidelity_lower_confidence_bound_95"])
        x = [width + offset for width in WIDTHS]
        axis.vlines(x, lower, estimates, color=style["color"], linewidth=2)
        axis.scatter(x, estimates, s=48, label=label, **style, zorder=3)
    axis.set_xticks(WIDTHS)
    axis.set_ylim(0, 1.06)
    axis.set_xlabel("Prepared qubits")
    axis.set_ylabel("Two-setting fidelity bound")
    axis.grid(axis="y", alpha=0.25)
    axis.legend(loc="lower left", frameon=False)
    figure.suptitle("GHZ+ benchmark · simulated results only", fontsize=15, fontweight="bold")
    axis.set_title("Dots are estimates. Lines extend to per-state 95% lower confidence limits.", fontsize=10)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.output, dpi=180)
    plt.close(figure)
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
