"""Prepare a private Bell workload proposal without submitting or reserving work."""

import argparse
from getpass import GetPassWarning, getpass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import sys
import warnings

from scripts.check_ibm_authentication import RUNTIME_VERSION, ReadinessError, read_open_instance
from src.hardware_benchmarking.physical_bell import plan_bell
from src.hardware_benchmarking.physical_campaign import CampaignError, approval_proposal, save_manifest


def _discover():
    from qiskit_ibm_runtime import QiskitRuntimeService

    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        token = getpass("IBM Quantum API key (hidden): ")
        crn = getpass("Exact Open instance CRN (hidden): ")

    def plan_on_verified_targets(_service, backends):
        try:
            return plan_bell(backends, crn)
        except CampaignError as error:
            raise ReadinessError(str(error)) from None

    return read_open_instance(token, crn, QiskitRuntimeService, plan_on_verified_targets)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="prepare and price the fake target offline")
    mode.add_argument("--discover", action="store_true", help="owner-operated read-only planning with hidden prompts")
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".local/state/qiskit-hardware-research")
    args = parser.parse_args()
    if not (args.preview or args.discover):
        print("Planner inactive. Select --preview for the offline proof or --discover for private target pricing.")
        return 0
    if args.discover and not sys.stdin.isatty():
        parser.exit(1, "Read-only discovery requires a private interactive terminal.\n")
    try:
        if version("qiskit-ibm-runtime") != RUNTIME_VERSION:
            raise CampaignError("Install the pinned requirements-runtime.txt environment.")
        if args.preview:
            from qiskit_ibm_runtime.fake_provider import FakeManilaV2

            manifest = plan_bell([FakeManilaV2()])
        else:
            manifest = _discover()
        path = save_manifest(args.state_dir, manifest)
        if args.discover:
            proposal = save_manifest(args.state_dir, approval_proposal([manifest]))
    except PackageNotFoundError:
        parser.exit(1, "Install the pinned requirements-runtime.txt environment.\n")
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        parser.exit(1, "Hidden credential entry was cancelled or unavailable.\n")
    except (ReadinessError, CampaignError) as error:
        parser.exit(1, f"{error}\n")
    except OSError:
        parser.exit(1, "The private manifest could not be persisted.\n")

    label = "Fake-target preview" if args.preview else "Open-instance read-only plan"
    price = manifest["pricing"]
    print(f"{label} · 768 executions · {price['nominal_seconds']:.4f} s nominal · "
          f"{price['sensitivity_seconds']:.4f} s sensitivity")
    print(f"Private manifest {path}")
    if args.discover:
        print(f"Bell-only approval proposal {proposal}")
        print("Recheck regular quota and pending workloads when a separately approved pilot is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
