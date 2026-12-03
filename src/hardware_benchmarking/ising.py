"""Four-site open-chain transverse-field Ising reference and fixed-point benchmark."""

from importlib.metadata import version
from math import pi
import platform
from time import perf_counter

import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit import ParameterVector
from qiskit.exceptions import QiskitError
from qiskit.primitives import StatevectorEstimator
from qiskit.quantum_info import SparsePauliOp, Statevector
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
from scipy.optimize import minimize

from .ghz import LAYOUT, PRIMARY, _snapshot_backend
from .measurements import circuit_fingerprint
from .mitigation import (
    BASE_SEED,
    BLOCKS,
    RANDOMIZATIONS,
    SHOTS,
    _array_data,
    _contains_options,
    _finite,
    _metadata_value,
    _options,
    _stats,
)


SITES = 4
BONDS = ((0, 1), (1, 2), (2, 3))
ANGLE_ROLES = ("gamma_0", "beta_0", "gamma_1", "beta_1")
POINTS = ("zero", "optimized", "perturbed")
ARMS = ("raw", "trex")
GROUPS = ("zz_bonds", "x_fields")
MATRIX_ATOL = 1e-12
ENERGY_ATOL = 1e-10
OPTIMIZER = {"method": "Powell", "seed": 2026, "maxfev": 250, "xtol": 1e-6, "ftol": 1e-9}
PERTURBATION = 0.1
Z = np.diag([1.0, -1.0])
X = np.array([[0.0, 1.0], [1.0, 0.0]])


def hamiltonian_groups(coupling: float = 1, field: float = 1) -> tuple[SparsePauliOp, SparsePauliOp]:
    """Create the two qubit-wise commuting groups for Z and X readout."""
    bonds = SparsePauliOp.from_sparse_list(
        [("ZZ", list(bond), -coupling) for bond in BONDS], num_qubits=SITES,
    )
    fields = SparsePauliOp.from_sparse_list(
        [("X", [site], -field) for site in range(SITES)], num_qubits=SITES,
    )
    return bonds, fields


def dense_hamiltonian(coupling: float = 1, field: float = 1) -> np.ndarray:
    """Construct an independent tensor-product matrix with q0 least significant."""
    identity = np.eye(2)

    def embed(pauli, sites):
        matrix = np.ones((1, 1))
        for site in (3, 2, 1, 0):
            matrix = np.kron(matrix, pauli if site in sites else identity)
        return matrix

    # Write the open chain explicitly, independently of the sparse bond list.
    zz = embed(Z, (0, 1)) + embed(Z, (1, 2)) + embed(Z, (2, 3))
    transverse = sum(embed(X, (site,)) for site in range(4))
    return -coupling * zz - field * transverse


def ansatz() -> QuantumCircuit:
    """Prepare |++++> then alternate each ZZ rotation block with an X block."""
    angles = ParameterVector("theta", 4)
    circuit = QuantumCircuit(SITES, name="ising4")
    circuit.h(range(SITES))
    for gamma, beta in zip(angles[::2], angles[1::2], strict=True):
        for left, right in BONDS:
            circuit.rzz(2 * gamma, left, right)
        circuit.rx(2 * beta, range(SITES))
    return circuit


def _ideal_energy(template: QuantumCircuit, matrix: np.ndarray, angles) -> float:
    state = Statevector.from_instruction(template.assign_parameters(angles))
    return float(np.vdot(state.data, matrix @ state.data).real)


def _optimizer_starts() -> np.ndarray:
    rng = np.random.default_rng(OPTIMIZER["seed"])
    return np.vstack((np.zeros(4), rng.uniform(-pi, pi, size=(2, 4))))


def _fit(template: QuantumCircuit, matrix: np.ndarray) -> list[dict]:
    def energy(angles):
        return _ideal_energy(template, matrix, angles)

    runs = []
    for start in _optimizer_starts():
        fit = minimize(energy, start, method=OPTIMIZER["method"], bounds=[(-pi, pi)] * 4,
                       options={key: OPTIMIZER[key] for key in ("maxfev", "xtol", "ftol")})
        runs.append({
            "start": start.tolist(),
            "angles": fit.x.tolist(),
            "energy": float(fit.fun),
            "function_evaluations": int(fit.nfev),
            "iterations": int(fit.nit),
            "converged": bool(fit.success),
            "status": int(fit.status),
            "message": str(fit.message),
        })
    return runs


def _points(runs: list[dict]) -> np.ndarray:
    best = min(runs, key=lambda run: run["energy"])["angles"]
    shifted = best.copy()
    shifted[0] = (shifted[0] + PERTURBATION + pi) % (2 * pi) - pi
    return np.array([[0] * 4, best, shifted])


def _group_reference(template: QuantumCircuit, points: np.ndarray) -> np.ndarray:
    matrices = (dense_hamiltonian(1, 0), dense_hamiltonian(0, 1))
    return np.array([[_ideal_energy(template, matrix, angles) for angles in points] for matrix in matrices])


def _preparation_durations(isa: QuantumCircuit, points: np.ndarray, target) -> list[dict]:
    durations = []
    for angles in points:
        try:
            value = float(isa.assign_parameters(angles).estimate_duration(target, unit="s"))
        except QiskitError:
            durations.append({"seconds": None, "unavailable_reason": "Target instruction timing unavailable"})
        else:
            durations.append({"seconds": value, "unavailable_reason": None})
    return durations


def _run_snapshot(template: QuantumCircuit, groups: tuple, points: np.ndarray, ideal: list[float]) -> dict:
    from qiskit_ibm_runtime.executor_estimator import Estimator
    from qiskit_ibm_runtime.fake_provider.local_runtime_job import LocalRuntimeJob

    if version("qiskit-ibm-runtime") != "0.51.0":
        raise ValueError("Install the pinned Runtime 0.51.0 environment")
    backend, target = _snapshot_backend()
    target["primitive"] = "qiskit_ibm_runtime.executor_estimator.Estimator"
    level, seed = PRIMARY
    layout = list(LAYOUT[:SITES])
    isa = generate_preset_pass_manager(
        optimization_level=level, target=backend.target, initial_layout=layout, seed_transpiler=seed,
    ).run(template)
    if isa.layout.final_index_layout() != layout or list(isa.parameters) != list(template.parameters):
        raise ValueError("Ising compilation changed the fixed layout or parameter order")
    mapped = [op.apply_layout(isa.layout) for op in groups]
    # Columns broadcast as (group, point) so the returned energies retain both axes.
    pub = (isa, [[op] for op in mapped], points)
    exact = StatevectorEstimator().run([pub]).result()[0].data.evs
    if not np.allclose(exact, _group_reference(template, points), atol=ENERGY_ATOL, rtol=0):
        raise ValueError("Mapped Ising expectations disagreed with the dense reference")

    blocks = []
    for index in range(BLOCKS):
        runs = {}
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        for arm in order:
            requested = _options(arm, BASE_SEED + 100 * index + ARMS.index(arm))
            start = perf_counter()
            estimator = Estimator(mode=backend, options=requested)
            job = estimator.run([pub])
            if not isinstance(job, LocalRuntimeJob):
                raise RuntimeError("Expected a local Runtime job for the fake snapshot")
            program = job.inputs
            binding_sizes = [int(item.size()) for item in program.items]
            result = job.result()
            (estimate,) = result
            data, nonfinite = _array_data(estimate.data)
            runs[arm] = {
                "requested_options": requested,
                "metadata": _metadata_value(result.metadata),
                "pub_metadata": _metadata_value(estimate.metadata),
                "shots_per_binding": int(program.shots),
                "binding_sizes": binding_sizes,
                "expanded_executions": sum(binding_sizes) * int(program.shots),
                "data": data,
                "nonfinite": nonfinite,
                "elapsed_seconds": perf_counter() - start,
            }
        blocks.append({"index": index, "order": list(order), "runs": runs})
    return {
        "source": "calibration_snapshot_simulation",
        "target": target,
        "isa_sha256": circuit_fingerprint(isa),
        "initial_layout": isa.layout.initial_index_layout(filter_ancillas=True),
        "final_layout": isa.layout.final_index_layout(),
        "compiler": {"optimization_level": level, "seed": seed},
        "depth": isa.depth(),
        "native_cx": int(isa.count_ops().get("cx", 0)),
        "preparation_durations": _preparation_durations(isa, points, backend.target),
        "mapped_groups": {name: group.paulis.to_labels() for name, group in zip(GROUPS, mapped, strict=True)},
        "ideal_mapped_group_expectations": exact.tolist(),
        "blocks": blocks,
        "summary": _snapshot_summary(blocks, ideal),
    }


def _snapshot_summary(blocks: list[dict], ideal: list[float]) -> dict:
    summary = {}
    for arm in ARMS:
        energies = np.array([block["runs"][arm]["data"]["evs"] for block in blocks], dtype=float).sum(axis=1)
        summary[arm] = {}
        for point, estimates, reference in zip(POINTS, energies.T, ideal, strict=True):
            values = [float(energy) for energy in estimates if np.isfinite(energy)]
            difference = _stats(value - reference for value in values)
            summary[arm][point] = {
                "energy": _stats(values),
                "energy_minus_ideal": difference["mean"],
                "block_energies": [float(value) if np.isfinite(value) else None for value in estimates],
            }
    return summary


def run_ising(*, fake_backend: bool = False, revision: str | None = None, dirty: bool | None = None) -> dict:
    """Optimize locally and optionally evaluate the frozen points against a local fake target."""
    groups = hamiltonian_groups()
    matrix = dense_hamiltonian()
    if not np.allclose((groups[0] + groups[1]).to_matrix(), matrix, atol=MATRIX_ATOL, rtol=0):
        raise ValueError("Pauli and dense Ising Hamiltonians disagree")
    eigvals = np.linalg.eigvalsh(matrix)
    ground = float(eigvals[0])
    template = ansatz()
    fits = _fit(template, matrix)
    points = _points(fits)
    ideal = [_ideal_energy(template, matrix, angles) for angles in points]
    packages = {name: version(name) for name in ("qiskit", "numpy", "scipy")}
    record = {
        "schema_version": 1,
        "experiment": "four_site_open_tfim",
        "model": {"sites": SITES, "J": 1.0, "h": 1.0, "boundary": "open", "angle_order": list(ANGLE_ROLES)},
        "provenance": {
            "git_revision": revision, "git_dirty_at_start": dirty,
            "python": platform.python_version(), "platform": f"{platform.system()} {platform.machine()}",
            "packages": packages,
        },
        "reference": {"ground_energy": ground, "eigenvalues": eigvals.tolist()},
        "logical_sha256": circuit_fingerprint(template),
        "optimizer": {**OPTIMIZER, "angle_bounds": [-pi, pi], "runs": fits},
        "points": {
            name: {"angles": angles.tolist(), "ideal_energy": energy, "ideal_minus_ground": energy - ground}
            for name, angles, energy in zip(POINTS, points, ideal, strict=True)
        },
    }
    if fake_backend:
        packages.update({name: version(name) for name in ("qiskit-aer", "qiskit-ibm-runtime")})
        record["snapshot"] = _run_snapshot(template, groups, points, ideal)
    validate_ising(record)
    return record


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise ValueError(f"Invalid Ising result: {field}")


def _close(value, reference: float) -> bool:
    return _finite(value) and abs(value - reference) <= ENERGY_ATOL


def _vector_matches(values, expected) -> bool:
    return isinstance(values, list) and len(values) == len(expected) and all(
        _close(value, reference) for value, reference in zip(values, expected)
    )


def _valid_angles(angles) -> bool:
    return isinstance(angles, list) and len(angles) == 4 and all(
        _finite(angle) and -pi <= angle <= pi for angle in angles
    )


def _validate_measurement(run: dict, arm: str, index: int) -> None:
    expected = _options(arm, BASE_SEED + 100 * index + ARMS.index(arm))
    _require(isinstance(run, dict) and run.get("requested_options") == expected
             and _contains_options(run["requested_options"], expected), f"{arm} options")
    per_binding = SHOTS if arm == "raw" else SHOTS // RANDOMIZATIONS
    signal = len(POINTS) * len(GROUPS)
    sizes = [signal] if arm == "raw" else [signal * RANDOMIZATIONS, RANDOMIZATIONS]
    _require(type(run.get("shots_per_binding")) is int and run["shots_per_binding"] == per_binding
             and run.get("binding_sizes") == sizes and run.get("expanded_executions") == per_binding * sum(sizes),
             f"{arm} expanded execution count")
    _require(_finite(run.get("elapsed_seconds")) and run["elapsed_seconds"] >= 0, f"{arm} wall time")
    metadata = run.get("metadata")
    _require(isinstance(metadata, dict) and metadata.get("shots") == SHOTS
             and isinstance(metadata.get("options"), dict) and isinstance(run.get("pub_metadata"), dict),
             f"{arm} metadata")
    _require(_contains_options(metadata["options"], expected), f"{arm} returned options")

    data = run.get("data")
    _require(isinstance(data, dict) and data.keys() == {"evs", "stds", "ensemble_standard_error"}, f"{arm} data")
    missing = set()
    for field, array in data.items():
        values = np.asarray(array, dtype=object)
        _require(values.shape == (len(GROUPS), len(POINTS)), f"{arm} {field} shape")
        for position, value in np.ndenumerate(values):
            if value is None:
                missing.add((field, position))
            else:
                _require(_finite(value) and (field == "evs" or value >= 0), f"{arm} {field} value")
    markers = run.get("nonfinite")
    _require(isinstance(markers, list), f"{arm} nonfinite markers")
    for marker in markers:
        _require(isinstance(marker, dict) and isinstance(marker.get("field"), str)
                 and isinstance(marker.get("index"), list) and all(type(i) is int for i in marker["index"])
                 and marker.get("value") in ("inf", "-inf", "nan"), f"{arm} nonfinite marker")
        key = (marker["field"], tuple(marker["index"]))
        _require(key in missing, f"{arm} nonfinite marker location")
        missing.remove(key)
    _require(not missing, f"{arm} unreported nonfinite values")


def _validate_snapshot(snapshot, ideal: list[float], expected_groups: np.ndarray) -> None:
    _require(isinstance(snapshot, dict) and snapshot.get("source") == "calibration_snapshot_simulation",
             "snapshot source")
    target = snapshot.get("target")
    _require(isinstance(target, dict) and target.get("name") == "fake_manila"
             and target.get("primitive") == "qiskit_ibm_runtime.executor_estimator.Estimator"
             and isinstance(target.get("calibration_utc"), str) and target["calibration_utc"], "snapshot target")
    layout = list(LAYOUT[:SITES])
    _require(all(isinstance(snapshot.get(key), list) and snapshot[key] == layout
                 and all(type(index) is int for index in snapshot[key])
                 for key in ("initial_layout", "final_layout"))
             and snapshot.get("compiler") == {"optimization_level": PRIMARY[0], "seed": PRIMARY[1]}, "fixed layout")
    _require(snapshot.get("mapped_groups") == {
        "zz_bonds": ["ZZIII", "IZZII", "IIZZI"], "x_fields": ["XIIII", "IXIII", "IIXII", "IIIXI"],
    }, "mapped group labels and order")
    digest = snapshot.get("isa_sha256")
    _require(isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest),
             "ISA circuit fingerprint")
    _require(type(snapshot.get("depth")) is int and snapshot["depth"] > 0
             and type(snapshot.get("native_cx")) is int and snapshot["native_cx"] >= 0, "compiled resources")
    durations = snapshot.get("preparation_durations")
    _require(isinstance(durations, list) and len(durations) == len(POINTS), "preparation durations")
    for entry in durations:
        _require(isinstance(entry, dict), "preparation duration")
        seconds, reason = entry.get("seconds"), entry.get("unavailable_reason")
        _require((_finite(seconds) and seconds >= 0 and reason is None)
                 or (seconds is None and isinstance(reason, str) and reason), "preparation duration")
    mapped = snapshot.get("ideal_mapped_group_expectations")
    _require(isinstance(mapped, list) and len(mapped) == len(GROUPS)
             and all(_vector_matches(got, expected) for got, expected in zip(mapped, expected_groups)),
             "mapped group energy references")
    blocks = snapshot.get("blocks")
    _require(isinstance(blocks, list) and len(blocks) == BLOCKS, "snapshot blocks")
    for index, block in enumerate(blocks):
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        _require(isinstance(block, dict) and type(block.get("index")) is int and block["index"] == index
                 and block.get("order") == list(order)
                 and isinstance(block.get("runs"), dict) and block["runs"].keys() == set(ARMS), "snapshot block design")
        for arm, run in block["runs"].items():
            _validate_measurement(run, arm, index)
    _require(snapshot.get("summary") == _snapshot_summary(blocks, ideal), "snapshot summary from measured groups")


def validate_ising(record) -> None:
    """Verify the reference, frozen ideal points and optional snapshot record."""
    _require(isinstance(record, dict) and type(record.get("schema_version")) is int
             and record["schema_version"] == 1 and record.get("experiment") == "four_site_open_tfim", "schema")
    model = record.get("model")
    _require(model == {
        "sites": SITES, "J": 1.0, "h": 1.0, "boundary": "open", "angle_order": list(ANGLE_ROLES),
    } and _finite(model["J"]) and _finite(model["h"]), "model")
    matrix = dense_hamiltonian()
    eigvals = np.linalg.eigvalsh(matrix)
    ground = float(eigvals[0])
    reference = record.get("reference")
    _require(isinstance(reference, dict) and _close(reference.get("ground_energy"), ground)
             and _vector_matches(reference.get("eigenvalues"), eigvals), "exact reference")
    template = ansatz()
    _require(record.get("logical_sha256") == circuit_fingerprint(template), "logical circuit identity")
    fit_config = record.get("optimizer")
    _require(isinstance(fit_config, dict) and all(fit_config.get(key) == value for key, value in OPTIMIZER.items())
             and fit_config.get("angle_bounds") == [-pi, pi], "optimizer configuration")
    fits = fit_config.get("runs")
    starts = _optimizer_starts()
    _require(isinstance(fits, list) and len(fits) == len(starts), "optimizer runs")
    for run, start in zip(fits, starts, strict=True):
        _require(isinstance(run, dict) and _vector_matches(run.get("start"), start)
                 and _valid_angles(run.get("angles")), "optimizer angles and starts")
        evaluations = run.get("function_evaluations")
        _require(type(evaluations) is int and 1 <= evaluations <= OPTIMIZER["maxfev"]
                 and type(run.get("iterations")) is int and run["iterations"] >= 0
                 and type(run.get("converged")) is bool and type(run.get("status")) is int
                 and run["converged"] == (run["status"] == 0) and bool(run.get("message")), "optimizer status")
        _require(_close(run.get("energy"), _ideal_energy(template, matrix, run["angles"])), "optimizer energy")
    expected_points = _points(fits)
    saved = record.get("points")
    _require(isinstance(saved, dict) and saved.keys() == set(POINTS), "fixed points")
    ideal = []
    for name, angles in zip(POINTS, expected_points, strict=True):
        point = saved[name]
        _require(isinstance(point, dict) and _valid_angles(point.get("angles"))
                 and _vector_matches(point["angles"], angles), f"{name} angles")
        energy = _ideal_energy(template, matrix, point["angles"])
        _require(_close(point.get("ideal_energy"), energy) and energy >= ground - ENERGY_ATOL
                 and _close(point.get("ideal_minus_ground"), energy - ground), f"{name} variational energy")
        ideal.append(energy)
    _require(_close(ideal[0], -4) and ideal[1] < ideal[0], "zero and optimized energy controls")
    provenance = record.get("provenance")
    packages = ("qiskit", "numpy", "scipy", "qiskit-aer", "qiskit-ibm-runtime") if "snapshot" in record else (
        "qiskit", "numpy", "scipy",
    )
    _require(isinstance(provenance, dict) and isinstance(provenance.get("packages"), dict)
             and provenance["packages"].keys() == set(packages)
             and all(isinstance(value, str) and value for value in provenance["packages"].values()), "provenance")
    if "snapshot" in record:
        _validate_snapshot(record["snapshot"], ideal, _group_reference(template, expected_points))
