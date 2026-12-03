"""Circuit fingerprints, mapped observables, and one-sided binomial limits."""

import hashlib

from qiskit import QuantumCircuit, qasm3
from qiskit.quantum_info import SparsePauliOp
from scipy.stats import beta


def circuit_fingerprint(circuit: QuantumCircuit) -> str:
    # QPY can serialize equivalent layout metadata in varying order. Hash the circuit text
    # and keep the logical-to-physical permutation as separate record metadata.
    return hashlib.sha256(qasm3.dumps(circuit).encode("utf-8")).hexdigest()


def binomial_lower_limit(successes: int, shots: int) -> float:
    # Bonferroni splits the 5% error budget across the Z and X settings.
    return float(beta.ppf(0.025, successes, shots - successes + 1)) if successes else 0.0


def mapped_observable_pub(circuit: QuantumCircuit, labels: tuple[str, ...]) -> tuple:
    return circuit, [SparsePauliOp(label).apply_layout(circuit.layout) for label in labels]
