"""Run or validate the local four-site transverse-field Ising benchmark."""

import argparse
from pathlib import Path

from scripts.research_records import ROOT, git_provenance, read_json, write_json
from src.hardware_benchmarking.ising import run_ising, validate_ising


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake-backend", action="store_true", help="evaluate fixed points on the local fake snapshot")
    mode.add_argument("--validate", type=Path, help="validate a saved result without sampling")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.validate and args.output:
        parser.error("--output applies only when generating a result")
    arm = "fake" if args.fake_backend else "ideal"
    path = args.output or ROOT / "artifacts" / "hardware-benchmarking" / f"ising4-{arm}-v1.json"
    try:
        if args.validate:
            validate_ising(read_json(args.validate))
            print(f"Validated {args.validate}")
        else:
            revision, dirty = git_provenance()
            record = run_ising(fake_backend=args.fake_backend, revision=revision, dirty=dirty)
            write_json(path, record)
            print(f"Wrote validated {path}")
    except ModuleNotFoundError as error:
        if args.fake_backend and error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
            parser.error("--fake-backend requires the pinned optional requirements-runtime.txt environment")
        raise
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
