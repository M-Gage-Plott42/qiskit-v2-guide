"""Generate or validate local GHZ JSON. Run with python -m scripts.run_ghz_experiment."""

import argparse
from pathlib import Path

from scripts.research_records import ROOT, git_provenance, read_json, write_json
from src.hardware_benchmarking.ghz import run_ghz, validate_ghz


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake-backend", action="store_true", help="add the local fake-target sweep and sampling")
    mode.add_argument("--validate", type=Path, help="check a saved GHZ record without running circuits")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.validate:
        if args.output:
            parser.error("--output applies only when generating a result")
        try:
            validate_ghz(read_json(args.validate))
        except (OSError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        print(f"Validated {args.validate}")
        return

    arm = "fake" if args.fake_backend else "ideal"
    path = args.output or ROOT / "artifacts" / "hardware-benchmarking" / f"ghz-{arm}-v1.json"
    revision, dirty = git_provenance()
    try:
        result = run_ghz(fake_backend=args.fake_backend, revision=revision, dirty=dirty)
    except ModuleNotFoundError as error:
        if args.fake_backend and error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
            parser.error("--fake-backend requires python -m pip install -r requirements-runtime.txt")
        raise
    write_json(path, result)
    print(f"Wrote validated {path}")


if __name__ == "__main__":
    main()
