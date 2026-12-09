"""Backend discovery helpers for IBM Runtime smoke tests.

This module intentionally avoids hardcoded backend names and supports:
- Process environment or repository-root .env credentials
- Existing saved local account (QiskitRuntimeService default init)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, List

from dotenv import dotenv_values


class MissingCredentialsError(RuntimeError):
    """Raised when Runtime credentials are unavailable or invalid."""


class BackendSelectionError(RuntimeError):
    """Raised when no suitable backend can be selected."""


@dataclass(frozen=True)
class RuntimeConfig:
    """Configuration values used to initialize ``QiskitRuntimeService``."""

    channel: str = "ibm_quantum_platform"
    token: str | None = field(default=None, repr=False)
    instance: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, dotenv_path: str | Path | None = None) -> "RuntimeConfig":
        """Read process variables, then the repository-root ``.env`` file.

        A nonempty process value takes precedence over every file alias for
        the same setting. Within each source the aliases below are checked
        in order. Empty/whitespace-only values are ignored. The file path is
        independent of the working directory; callers can supply an explicit
        path instead. Parsing neither modifies ``os.environ`` nor expands
        ``${...}`` expressions in credential values.

        Recognized variables:
        - QISKIT_IBM_TOKEN (preferred), API_KEY, or IBM_QUANTUM_API_KEY
        - QISKIT_IBM_INSTANCE (preferred), INSTANCE, or IBM_QUANTUM_INSTANCE
        - QISKIT_IBM_CHANNEL (preferred) or CHANNEL
          (optional, defaults to ibm_quantum_platform)
        """

        path = Path(dotenv_path) if dotenv_path is not None else Path(__file__).resolve().parents[1] / ".env"
        file_values = dotenv_values(path, interpolate=False)

        def setting(*names: str) -> str | None:
            for source in (os.environ, file_values):
                for name in names:
                    value = _clean(source.get(name))
                    if value is not None:
                        return value
            return None

        token = setting("QISKIT_IBM_TOKEN", "API_KEY", "IBM_QUANTUM_API_KEY")
        instance = setting("QISKIT_IBM_INSTANCE", "INSTANCE", "IBM_QUANTUM_INSTANCE")
        channel = setting("QISKIT_IBM_CHANNEL", "CHANNEL") or "ibm_quantum_platform"
        return cls(channel=channel, token=token, instance=instance)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _is_placeholder(value: str | None) -> bool:
    if not value:
        return False
    upper = value.upper()
    return upper.startswith("YOUR_") or upper.endswith("_HERE")


def _runtime_service_class() -> Any:
    try:
        from qiskit_ibm_runtime import QiskitRuntimeService  # pylint: disable=import-outside-toplevel
        return QiskitRuntimeService
    except Exception:  # noqa: BLE001
        pass
    raise MissingCredentialsError(
        "Could not import qiskit-ibm-runtime. Check the optional Runtime installation."
    )


def legacy_hardware_smoke_enabled() -> bool:
    """Check the explicit process opt-in for the two legacy cloud notebooks."""
    return os.environ.get("QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE") == "1"


def initialize_service(config: RuntimeConfig | None = None, *, allow_saved_account: bool = True) -> Any:
    """Use explicit credentials or the saved account when fallback is allowed."""
    cfg = config or RuntimeConfig.from_env()
    cfg = RuntimeConfig(channel=cfg.channel, token=_clean(cfg.token), instance=_clean(cfg.instance))
    explicit_credentials = all(value and not _is_placeholder(value) for value in (cfg.token, cfg.instance))
    if not explicit_credentials and not allow_saved_account:
        raise MissingCredentialsError(
            "Supply both QISKIT_IBM_TOKEN and QISKIT_IBM_INSTANCE through the process environment "
            "or repository-root .env. This path requires an explicit instance."
        )

    runtime_service_cls = _runtime_service_class()

    # SDK exceptions can include credential text. Raise after the handler so the
    # replacement error has no SDK exception or traceback attached.
    if explicit_credentials:
        try:
            return runtime_service_cls(channel=cfg.channel, token=cfg.token, instance=cfg.instance)
        except Exception:  # noqa: BLE001
            pass
        raise MissingCredentialsError(
            "Could not initialize IBM Runtime from supplied credentials. "
            "Check explicit RuntimeConfig values, or QISKIT_IBM_TOKEN/QISKIT_IBM_INSTANCE "
            "in the process environment and repository-root .env. "
            "Nonempty process environment values take precedence over .env values."
        )

    try:
        return runtime_service_cls()
    except Exception:  # noqa: BLE001
        pass
    raise MissingCredentialsError(
        "No usable IBM Runtime credentials found. Set QISKIT_IBM_TOKEN and "
        "QISKIT_IBM_INSTANCE in .env, "
        "or save an account locally. For no-account testing, run "
        "notebooks/00_local_statevector_smoke.ipynb and notebooks/01_local_aer_smoke.ipynb."
    )


def list_candidate_backends(service: Any, min_num_qubits: int = 5) -> List[object]:
    """Return available non-simulator operational backends."""

    try:
        return list(
            service.backends(
                simulator=False,
                operational=True,
                min_num_qubits=min_num_qubits,
            )
        )
    except Exception:  # noqa: BLE001
        pass
    raise BackendSelectionError("Could not list operational IBM Runtime hardware backends.")


def select_least_busy_backend(service: Any, min_num_qubits: int = 5) -> object:
    """Select a backend using IBM Runtime least-busy logic."""

    candidates = list_candidate_backends(service=service, min_num_qubits=min_num_qubits)
    if not candidates:
        raise BackendSelectionError(
            "No operational hardware backends found for the requested filters "
            f"(simulator=False, operational=True, min_num_qubits={min_num_qubits})."
        )

    try:
        return service.least_busy(
            simulator=False,
            operational=True,
            min_num_qubits=min_num_qubits,
        )
    except Exception:  # noqa: BLE001
        pass
    raise BackendSelectionError("Failed to select least-busy backend from candidates.")


def summarize_backends(backends: Iterable[object], limit: int = 10) -> List[str]:
    """Create readable backend summary lines for notebook output."""

    lines: List[str] = []
    for backend in list(backends)[:limit]:
        name = getattr(backend, "name", "unknown")
        qubits = getattr(backend, "num_qubits", "?")
        pending = "?"
        try:
            status_fn = getattr(backend, "status", None)
            if callable(status_fn):
                status = status_fn()
                pending = getattr(status, "pending_jobs", "?")
        except Exception:  # noqa: BLE001
            pass
        lines.append(f"{name} | qubits={qubits} | pending_jobs={pending}")
    return lines
