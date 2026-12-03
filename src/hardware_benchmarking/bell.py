"""Reproduce a bounded Bell experiment with Qiskit V2 primitives."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib.metadata import version
import math
import platform
import re

import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit
from qiskit.primitives import StatevectorSampler
from qiskit.quantum_info import Statevector
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager


from .measurements import binomial_lower_limit, circuit_fingerprint, mapped_observable_pub


SHOTS = 256
SIMULATOR_SEED = 2026
TRANSPILER_SEED = 2026
INITIAL_LAYOUT = (1, 0)
OPTIMIZATION_LEVEL = 1
SCHEMA_VERSION = 2
CIRCUIT_SERIALIZER = "qiskit.qasm3.dumps (OpenQASM 3)"
BIT_ORDER = "c1c0; logical q0->c0, q1->c1"
OUTCOMES = ("00", "01", "10", "11")
EXPECTED = {
    "bell_z": {"00": 0.5, "01": 0.0, "10": 0.0, "11": 0.5},
    "bell_x": {"00": 0.5, "01": 0.0, "10": 0.0, "11": 0.5},
    "x_q0_z": {"00": 0.0, "01": 1.0, "10": 0.0, "11": 0.0},
}
ANALYTIC_AMPLITUDES = (1 / math.sqrt(2), 0.0, 0.0, 1 / math.sqrt(2))
ESTIMATOR_LABELS = {"bell": ("ZZ", "XX"), "control": ("IZ",)}


def _circuits() -> dict[str, QuantumCircuit]:
    bell_z = QuantumCircuit(2, name="bell_z")
    bell_z.h(0)
    bell_z.cx(0, 1)
    bell_x = bell_z.copy(name="bell_x")
    bell_x.h([0, 1])
    control = QuantumCircuit(2, name="x_q0_z")
    control.x(0)
    return {"bell_z": bell_z, "bell_x": bell_x, "x_q0_z": control}


def _summarize_counts(measurements: dict) -> dict:
    """Compute Bell correlators and a two-setting fidelity lower bound."""
    z_counts = measurements["bell_z"]["counts"]
    x_counts = measurements["bell_x"]["counts"]
    matches = [counts["00"] + counts["11"] for counts in (z_counts, x_counts)]
    z_matches, x_matches = (count / SHOTS for count in matches)
    lower_z, lower_x = (binomial_lower_limit(count, SHOTS) for count in matches)
    return {
        "zz": 2 * z_matches - 1,
        "xx": 2 * x_matches - 1,
        "fidelity_lower_bound_estimate": max(0.0, z_matches + x_matches - 1),
        "fidelity_lower_confidence_bound_95": max(0.0, lower_z + lower_x - 1),
        "control_01_fraction": measurements["x_q0_z"]["counts"]["01"] / SHOTS,
    }


def _sample(sampler, circuits: dict[str, QuantumCircuit], target=None) -> dict:
    results = sampler.run(list(circuits.values()), shots=SHOTS).result()
    if len(results) != len(circuits):
        raise ValueError("Sampler returned an unexpected number of measurement results")
    measurements = {}
    for (name, circuit), pub in zip(circuits.items(), results, strict=True):
        bits = pub.data.c
        counts = bits.get_counts()
        measurements[name] = {
            "counts": {**dict.fromkeys(OUTCOMES, 0), **counts},
            "shots": bits.num_shots,
            "circuit_sha256": circuit_fingerprint(circuit),
            "depth": circuit.depth(),
            "two_qubit_gates": sum(
                len(instruction.qubits) == 2 and instruction.operation.name != "barrier"
                for instruction in circuit.data
            ),
            "final_layout": [0, 1] if target is None else circuit.layout.final_index_layout(),
            "estimated_duration_s": None if target is None else float(circuit.estimate_duration(target, unit="s")),
        }
    return {"measurements": measurements, "summary": _summarize_counts(measurements)}


def run_bell(*, fake_backend: bool = False, revision: str | None = None, dirty: bool | None = None) -> dict:
    """Return exact and sampled results, with an optional local fake-target run."""
    circuits = _circuits()
    exact = {name: Statevector.from_instruction(circuit) for name, circuit in circuits.items()}
    measured = {name: circuit.copy() for name, circuit in circuits.items()}
    for circuit in measured.values():
        circuit.add_register(ClassicalRegister(2, "c"))
        circuit.measure([0, 1], [0, 1])
    # A shared Generator advances across settings. An integer seed resets the stream for each PUB.
    ideal = _sample(StatevectorSampler(seed=np.random.default_rng(SIMULATOR_SEED)), measured)
    versions = {package: version(package) for package in ("numpy", "qiskit", "scipy")}
    record = {
        "schema_version": SCHEMA_VERSION,
        "experiment": "bell_phi_plus",
        "provenance": {
            "git_revision": revision,
            "git_dirty": dirty,
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.machine()}",
            "circuit_serializer": CIRCUIT_SERIALIZER,
            "versions": versions,
        },
        "configuration": {
            "bit_order": BIT_ORDER,
            "shots_per_setting": SHOTS,
            "simulator_seed": SIMULATOR_SEED,
        },
        "reference": {
            "analytic_bell_amplitudes": list(ANALYTIC_AMPLITUDES),
            "exact_bell_amplitudes": [[float(a.real), float(a.imag)] for a in exact["bell_z"].data],
            "exact_probabilities": {
                name: dict(zip(OUTCOMES, state.probabilities().tolist(), strict=True))
                for name, state in exact.items()
            },
        },
        "ideal": {"source": "ideal_simulation", **ideal},
    }
    if fake_backend:
        versions.update({package: version(package) for package in ("qiskit-aer", "qiskit-ibm-runtime")})
        record["fake"] = _run_fake(circuits, measured)

    validate_result(record)
    return record


def _run_fake(circuits: dict[str, QuantumCircuit], measured: dict[str, QuantumCircuit]) -> dict:
    # These explicit imports select the Executor-backed clients in Runtime 0.51.
    from qiskit_ibm_runtime.executor_estimator import Estimator
    from qiskit_ibm_runtime.executor_sampler import Sampler
    from qiskit_ibm_runtime.fake_provider import FakeManilaV2

    backend = FakeManilaV2()
    pass_manager = generate_preset_pass_manager(
        optimization_level=OPTIMIZATION_LEVEL, backend=backend,
        initial_layout=list(INITIAL_LAYOUT), seed_transpiler=TRANSPILER_SEED,
    )
    compiled = {name: pass_manager.run(circuit) for name, circuit in measured.items()}
    sampler_options = {
        "default_shots": SHOTS,
        "simulator": {"seed_simulator": SIMULATOR_SEED},
        "dynamical_decoupling": {"enable": False},
        "twirling": {"enable_gates": False, "enable_measure": False},
    }
    estimator_options = {
        **sampler_options, "resilience_level": 0,
        "resilience": {"measure_mitigation": False, "zne_mitigation": False, "pec_mitigation": False},
    }
    sampler = Sampler(mode=backend, options=sampler_options)
    estimator = Estimator(mode=backend, options=estimator_options)
    sampled = _sample(sampler, compiled, backend.target)
    unmeasured = {"bell": pass_manager.run(circuits["bell_z"]), "control": pass_manager.run(circuits["x_q0_z"])}
    pubs = [mapped_observable_pub(circuit, ESTIMATOR_LABELS[name]) for name, circuit in unmeasured.items()]
    estimates = {}
    for (name, circuit), pub in zip(unmeasured.items(), estimator.run(pubs).result(), strict=True):
        estimates[name] = {
            "observables": list(ESTIMATOR_LABELS[name]),
            "circuit_sha256": circuit_fingerprint(circuit),
            "evs": pub.data.evs.tolist(),
            "stds": pub.data.stds.tolist(),
            "shots": pub.metadata["executor"]["shots"],
            "layout": circuit.layout.final_index_layout(),
        }
    return {
        "source": "calibration_snapshot_simulation",
        "target": backend.name,
        "calibration_utc": backend.properties().last_update_date.astimezone(UTC).isoformat(),
        "compiler": {
            "optimization_level": OPTIMIZATION_LEVEL, "seed": TRANSPILER_SEED,
            "initial_layout": list(INITIAL_LAYOUT),
        },
        "sampler_options": sampler.finalize_options().model_dump(mode="json"),
        "estimator_options": estimator.finalize_options().model_dump(mode="json"),
        "estimator": estimates,
        **sampled,
    }


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise ValueError(f"Invalid Bell result: {field}")


def _fields(value, names: str, label: str) -> None:
    _require(isinstance(value, dict) and value.keys() == set(names.split()), label)


def _number(value, lower: float, upper: float) -> bool:
    return type(value) in (int, float) and lower <= value <= upper


def _close(value, expected: float) -> bool:
    return _number(value, -1, 1) and math.isclose(value, expected, rel_tol=0, abs_tol=1e-12)


def _digest(value, size: int) -> bool:
    return isinstance(value, str) and len(value) == size and bool(re.fullmatch(r"[0-9a-f]+", value))


def _layout_matches(value, expected: tuple[int, ...]) -> bool:
    return isinstance(value, list) and all(type(index) is int for index in value) and tuple(value) == expected


def _validate_measurements(run: dict, *, fake: bool) -> None:
    measurements = run["measurements"]
    _fields(measurements, " ".join(EXPECTED), "measurement cases")
    for name, observation in measurements.items():
        _fields(observation, "counts shots circuit_sha256 depth two_qubit_gates final_layout estimated_duration_s", name)
        counts = observation["counts"]
        _fields(counts, " ".join(OUTCOMES), f"{name} counts")
        _require(all(type(count) is int and count >= 0 for count in counts.values()), f"{name} count values")
        _require(type(observation["shots"]) is int and observation["shots"] == sum(counts.values()) == SHOTS,
                 f"{name} shot total")
        _require(_digest(observation["circuit_sha256"], 64), f"{name} fingerprint")
        depth, gates = observation["depth"], observation["two_qubit_gates"]
        _require(type(depth) is int and depth > 0 and type(gates) is int and gates >= 0, f"{name} gate resources")
        duration = observation["estimated_duration_s"]
        if fake:
            _require(_layout_matches(observation["final_layout"], INITIAL_LAYOUT), f"{name} physical layout")
            _require(type(duration) is float and 0 < duration < math.inf, f"{name} duration")
        else:
            _require(_layout_matches(observation["final_layout"], (0, 1)) and duration is None,
                     f"{name} logical circuit metadata")
            _require(all(not count or EXPECTED[name][bit] > 0 for bit, count in counts.items()),
                     f"{name} ideal outcome support")
    _require(measurements["x_q0_z"]["counts"]["01"] > SHOTS // 2, "asymmetric control expected logical 01")
    summary = _summarize_counts(measurements)
    _fields(run["summary"], " ".join(summary), "summary fields")
    _require(all(_close(run["summary"][key], value) for key, value in summary.items()), "summary from counts")


def _validate_fake(fake: dict, schema: int) -> None:
    _fields(fake, "source target calibration_utc compiler sampler_options estimator_options estimator measurements summary",
            "fake run fields")
    _require(fake["source"] == "calibration_snapshot_simulation" and fake["target"] == "fake_manila", "fake source")
    calibration = fake["calibration_utc"]
    try:
        _require(datetime.fromisoformat(calibration).utcoffset() == UTC.utcoffset(None), "UTC calibration time")
    except (TypeError, ValueError):
        raise ValueError("Invalid Bell result: UTC calibration time") from None
    compiler = fake["compiler"]
    _fields(compiler, "optimization_level seed initial_layout", "compiler fields")
    _require(type(compiler["optimization_level"]) is int and compiler["optimization_level"] == OPTIMIZATION_LEVEL
             and type(compiler["seed"]) is int and compiler["seed"] == TRANSPILER_SEED
             and _layout_matches(compiler["initial_layout"], INITIAL_LAYOUT), "compiler settings")
    _validate_measurements(fake, fake=True)
    for options_field in ("sampler_options", "estimator_options"):
        try:
            options = fake[options_field]
            _require(type(options["default_shots"]) is int and options["default_shots"] == SHOTS
                     and type(options["simulator"]["seed_simulator"]) is int
                     and options["simulator"]["seed_simulator"] == SIMULATOR_SEED
                     and options["dynamical_decoupling"]["enable"] is False
                     and options["twirling"]["enable_gates"] is False
                     and options["twirling"]["enable_measure"] is False, options_field)
            if options_field == "estimator_options":
                _require(type(options["resilience_level"]) is int and options["resilience_level"] == 0 and all(
                    options["resilience"][key] is False
                    for key in ("measure_mitigation", "zne_mitigation", "pec_mitigation")
                ), options_field)
        except (KeyError, TypeError):
            raise ValueError(f"Invalid Bell result: {options_field}") from None

    _fields(fake["estimator"], "bell control", "Estimator cases")
    for name, labels in ESTIMATOR_LABELS.items():
        result = fake["estimator"][name]
        fields = "evs stds shots layout"
        if schema == SCHEMA_VERSION:
            fields += " observables circuit_sha256"
        _fields(result, fields, f"Estimator {name} fields")
        _require(type(result["shots"]) is int and result["shots"] == SHOTS
                 and _layout_matches(result["layout"], INITIAL_LAYOUT), f"Estimator {name} metadata")
        if schema == SCHEMA_VERSION:
            _require(result["observables"] == list(labels), f"Estimator {name} observable order")
            _require(_digest(result["circuit_sha256"], 64), f"Estimator {name} fingerprint")
        for key, lower in (("evs", -1), ("stds", 0)):
            values = result[key]
            _require(isinstance(values, list) and len(values) == len(labels)
                     and all(_number(value, lower, 1) for value in values), f"Estimator {name} {key}")
    _require(fake["estimator"]["control"]["evs"][0] < 0, "mapped logical Z on the flipped qubit")


def validate_result(record) -> None:
    """Check Bell schema and internal consistency for v1 and v2 records."""
    has_fake = isinstance(record, dict) and "fake" in record
    _fields(record, "schema_version experiment provenance configuration reference ideal" + (" fake" if has_fake else ""),
            "record fields")
    schema = record["schema_version"]
    _require(type(schema) is int and schema in (1, SCHEMA_VERSION)
             and record["experiment"] == "bell_phi_plus", "schema version and experiment")
    config = record["configuration"]
    _fields(config, "bit_order shots_per_setting simulator_seed", "configuration fields")
    _require(config["bit_order"] == BIT_ORDER and type(config["shots_per_setting"]) is int
             and config["shots_per_setting"] == SHOTS and type(config["simulator_seed"]) is int
             and config["simulator_seed"] == SIMULATOR_SEED, "configuration")
    provenance = record["provenance"]
    provenance_fields = "git_revision git_dirty python platform versions"
    if schema == SCHEMA_VERSION:
        provenance_fields += " circuit_serializer"
    _fields(provenance, provenance_fields, "provenance fields")
    if schema == SCHEMA_VERSION:
        _require(provenance["circuit_serializer"] == CIRCUIT_SERIALIZER, "circuit serializer")
    revision, dirty = provenance["git_revision"], provenance["git_dirty"]
    _require((revision is None and dirty is None) or (_digest(revision, 40) and type(dirty) is bool), "Git provenance")
    _fields(provenance["versions"], "numpy qiskit scipy" + (" qiskit-aer qiskit-ibm-runtime" if has_fake else ""),
            "package names")
    _require(all(isinstance(value, str) and value.strip()
                 for value in (provenance["python"], provenance["platform"], *provenance["versions"].values())),
             "version and platform values")
    reference = record["reference"]
    _fields(reference, "analytic_bell_amplitudes exact_bell_amplitudes exact_probabilities", "reference fields")
    analytic = reference["analytic_bell_amplitudes"]
    _require(isinstance(analytic, list) and len(analytic) == 4
             and all(_close(value, expected) for value, expected in zip(analytic, ANALYTIC_AMPLITUDES)),
             "analytic amplitudes")
    amplitudes = reference["exact_bell_amplitudes"]
    _require(isinstance(amplitudes, list) and len(amplitudes) == 4, "exact amplitudes shape")
    for amplitude, expected in zip(amplitudes, ANALYTIC_AMPLITUDES, strict=True):
        _require(isinstance(amplitude, list) and len(amplitude) == 2
                 and _close(amplitude[0], expected) and _close(amplitude[1], 0), "exact complex amplitudes")
    probabilities = reference["exact_probabilities"]
    _fields(probabilities, " ".join(EXPECTED), "exact cases")
    for name, expected in EXPECTED.items():
        _fields(probabilities[name], " ".join(OUTCOMES), f"{name} probabilities")
        _require(all(_close(probabilities[name][bit], value) for bit, value in expected.items()),
                 f"{name} analytic agreement")
    _fields(record["ideal"], "source measurements summary", "ideal run fields")
    _require(record["ideal"]["source"] == "ideal_simulation", "ideal source")
    _validate_measurements(record["ideal"], fake=False)
    if has_fake:
        _validate_fake(record["fake"], schema)
