"""Run or validate the pinned offline GHZ3 comparison."""

import argparse
from pathlib import Path

from scripts.research_records import ROOT, git_provenance, read_json, write_json
from src.hardware_benchmarking.mitigation import run_mitigation, validate_mitigation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", type=Path, help="validate a saved result without running Qiskit circuits")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.validate and args.output:
        parser.error("--output applies only when generating a result")
    path = args.output or ROOT / "artifacts" / "hardware-benchmarking" / "ghz3-mitigation-v1.json"
    try:
        if args.validate:
            validate_mitigation(read_json(args.validate))
            print(f"Validated {args.validate}")
        else:
            revision, dirty = git_provenance()
            write_json(path, run_mitigation(revision=revision, dirty=dirty))
            print(f"Wrote validated {path}")
    except ModuleNotFoundError as error:
        if error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
            parser.error("Install the pinned optional requirements-runtime.txt environment")
        raise
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
