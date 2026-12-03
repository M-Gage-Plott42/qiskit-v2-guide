"""Generate or validate local GHZ JSON. Run with python -m scripts.run_ghz_experiment."""

import argparse
from pathlib import Path

from scripts.research_records import ROOT, git_provenance, read_json, write_json
from src.hardware_benchmarking.ghz import replay_ghz_compilation, run_ghz, validate_ghz


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake-backend", action="store_true", help="add the local fake-target sweep and sampling")
    mode.add_argument("--validate", type=Path, help="check a saved GHZ record")
    parser.add_argument("--replay-compilation", action="store_true", help="recompile and check a saved fake-target sweep")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.replay_compilation and not args.validate:
        parser.error("--replay-compilation requires --validate")
    if args.validate:
        if args.output:
            parser.error("--output applies only when generating a result")
        try:
            record = read_json(args.validate)
            if args.replay_compilation:
                count = replay_ghz_compilation(record)
                print(f"Replayed {count} compiled circuits against analytic distributions and saved resources")
            else:
                validate_ghz(record)
        except (OSError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        except ModuleNotFoundError as error:
            if args.replay_compilation and error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
                parser.error("--replay-compilation requires python -m pip install -r requirements-runtime.txt")
            raise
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
