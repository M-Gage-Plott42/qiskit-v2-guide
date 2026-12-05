"""Manually verify access to a specific IBM Quantum Open instance without submitting work."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from getpass import GetPassWarning, getpass
from importlib.metadata import PackageNotFoundError, version
import logging
import os
import re
import sys
import warnings


RUNTIME_VERSION = "0.51.0"
OPEN_INSTANCE_CRN = re.compile(
    r"crn:v1:bluemix:public:quantum-computing:us-east:a/[0-9a-f]{32}:[A-Za-z0-9-]+::"
)


class ReadinessError(ValueError):
    """A diagnostic that is safe to show without a traceback."""


def read_open_instance(token: str, instance_crn: str, service_factory, read_data, *, discover_backends=True):
    """Run a read-only callback against an explicitly verified Open instance."""
    if not token or any(character.isspace() for character in token):
        raise ReadinessError("Supply a nonempty API key without whitespace.")
    if not OPEN_INSTANCE_CRN.fullmatch(instance_crn):
        raise ReadinessError("Supply the full us-east IBM Quantum instance CRN from the dashboard.")

    unmatched = "Could not verify the exact authorized Open instance."
    previous_logging_disable = logging.root.manager.disable
    try:
        # Runtime 0.51 may emit account identifiers in logs, warnings or chained exceptions.
        # Confine this silencing to the credentialed vendor calls in this manual process.
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w", encoding="utf-8") as sink, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with redirect_stdout(sink), redirect_stderr(sink):
                service = service_factory(
                    channel="ibm_quantum_platform", token=token, instance=instance_crn, verify=True,
                )
                entries = [
                    entry for entry in service.instances() if isinstance(entry, dict) and entry.get("crn") == instance_crn
                ]
                if len(entries) != 1 or entries[0].get("plan") != "open" or service.active_instance() != instance_crn:
                    raise ReadinessError(unmatched)
                backends = []
                if discover_backends:
                    backends = service.backends(
                        instance=instance_crn, operational=True, simulator=False, include_mocks=False,
                    )
                    if not backends:
                        raise ReadinessError("No operational physical backend was returned for this instance.")
                result = read_data(service, backends)
                if service.active_instance() != instance_crn:
                    raise ReadinessError(unmatched)
                return result
    except ReadinessError:
        raise
    except Exception:
        # Do not chain an SDK failure. Its response may include private values.
        pass
    finally:
        logging.disable(previous_logging_disable)
    raise ReadinessError("The read-only SDK request failed. Check local connectivity and dashboard access.")


def check_access(token: str, instance_crn: str, service_factory) -> int:
    """Return the count of operational physical backends scoped to that Open instance."""
    return read_open_instance(token, instance_crn, service_factory, lambda _service, backends: len(backends))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authenticate", action="store_true", help="opt in to read-only IBM cloud requests")
    if not parser.parse_args().authenticate:
        print("Read-only IBM check is inactive. Use --authenticate in a private terminal.")
        return 0
    if not sys.stdin.isatty():
        parser.exit(1, "The read-only check requires a private interactive terminal.\n")
    try:
        installed_version = version("qiskit-ibm-runtime")
    except PackageNotFoundError:
        installed_version = None
    if installed_version != RUNTIME_VERSION:
        parser.exit(1, "Install the repository's pinned requirements-runtime.txt first.\n")

    from qiskit_ibm_runtime import QiskitRuntimeService

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            token = getpass("IBM Quantum API key (hidden): ")
            instance_crn = getpass("Exact Open instance CRN (hidden): ")
        count = check_access(token, instance_crn, QiskitRuntimeService)
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        parser.exit(1, "Hidden credential entry was cancelled or unavailable.\n")
    except ReadinessError as error:
        parser.exit(1, f"{error}\n")
    print(f"Verified the supplied Open instance. Operational physical backends visible: {count}.")
    print("Recheck regular quota and pending workloads in the dashboard before any separately approved pilot.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
