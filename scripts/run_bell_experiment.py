"""Write or validate a local Bell result. Run with python -m scripts.run_bell_experiment."""

from __future__ import annotations

import argparse
from pathlib import Path

from scripts.research_records import ROOT, git_provenance, read_json, write_json
from src.hardware_benchmarking.bell import SCHEMA_VERSION, run_bell, validate_result
from src.hardware_benchmarking.bell_manifest import build_manifest, verify_manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake-backend", action="store_true", help="include the optional local Runtime simulation")
    mode.add_argument("--validate", type=Path, help="check a saved Bell result without executing a circuit")
    parser.add_argument("--output", type=Path, help="output file (defaults to an ignored artifact)")
    parser.add_argument("--write-manifest", type=Path, help="also write a manifest of the inputs and circuits")
    parser.add_argument("--expected-manifest", type=Path, help="compare the saved result to a trusted v2 manifest")
    args = parser.parse_args()
    if args.validate:
        if args.output or args.write_manifest:
            parser.error("--output and --write-manifest apply only when generating a result")
        try:
            record = read_json(args.validate)
            if args.expected_manifest:
                verify_manifest(record, read_json(args.expected_manifest))
            else:
                validate_result(record)
        except (OSError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        print(f"Validated {args.validate}")
        if args.expected_manifest:
            print(f"Input metadata matches {args.expected_manifest}")
        return

    if args.expected_manifest:
        parser.error("--expected-manifest requires --validate")
    arm = "fake" if args.fake_backend else "ideal"
    filename = f"bell-{arm}-v{SCHEMA_VERSION}.json"
    output = args.output or ROOT / "artifacts" / "hardware-benchmarking" / filename
    if args.write_manifest and args.write_manifest.resolve() == output.resolve():
        parser.error("the result and manifest require different output paths")
    revision, dirty = git_provenance()
    try:
        record = run_bell(fake_backend=args.fake_backend, revision=revision, dirty=dirty)
    except ModuleNotFoundError as error:
        if args.fake_backend and error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
            parser.error("--fake-backend requires python -m pip install -r requirements-runtime.txt")
        raise
    write_json(output, record)
    print(f"Wrote validated {output}")
    if args.write_manifest:
        write_json(args.write_manifest, build_manifest(record))
        print(f"Wrote manifest {args.write_manifest}")


if __name__ == "__main__":
    main()
