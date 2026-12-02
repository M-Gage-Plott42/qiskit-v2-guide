"""Write or validate a local Bell result. Run with python -m scripts.run_bell_experiment."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile

from src.hardware_benchmarking.bell import run_bell, validate_result


ROOT = Path(__file__).resolve().parents[1]


def _git_provenance() -> tuple[str | None, bool | None]:
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            ["git", "--no-optional-locks", "status", "--porcelain"], cwd=ROOT, text=True,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None, None
    return revision, bool(status)


def _write_result(path: Path, record: dict) -> None:
    data = json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False) as temporary:
        temporary.write(data)
        temporary.close()
        Path(temporary.name).replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake-backend", action="store_true", help="include the optional local Runtime simulation")
    mode.add_argument("--validate", type=Path, help="check a saved Bell result without executing a circuit")
    parser.add_argument("--output", type=Path, help="output file (defaults to an ignored artifact)")
    args = parser.parse_args()
    if args.validate:
        if args.output:
            parser.error("--output applies only when generating a result")
        try:
            validate_result(json.loads(args.validate.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        print(f"Validated {args.validate}")
        return

    filename = "bell-fake-v1.json" if args.fake_backend else "bell-ideal-v1.json"
    output = args.output or ROOT / "artifacts" / "hardware-benchmarking" / filename
    revision, dirty = _git_provenance()
    try:
        record = run_bell(fake_backend=args.fake_backend, revision=revision, dirty=dirty)
    except ModuleNotFoundError as error:
        if args.fake_backend and error.name in {"qiskit_ibm_runtime", "qiskit-ibm-runtime"}:
            parser.error("--fake-backend requires python -m pip install -r requirements-runtime.txt")
        raise
    _write_result(output, record)
    print(f"Wrote validated {output}")


if __name__ == "__main__":
    main()
