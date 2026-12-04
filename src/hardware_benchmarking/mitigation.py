"""Offline comparison of five Runtime Estimator interventions on one GHZ3 circuit."""

from dataclasses import asdict, is_dataclass
from importlib.metadata import version
from math import sqrt
import platform
from statistics import mean, stdev
from time import perf_counter

import numpy as np
from qiskit.primitives import StatevectorEstimator
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from .ghz import LAYOUT, PRIMARY, _preparations, _snapshot_backend
from .measurements import circuit_fingerprint, mapped_observable_pub


OBSERVABLES = ("XXX", "IZZ")
IDEAL = (1.0, 1.0)
FACTORS = (1, 3, 5)
EVALUATION_POINTS = (0, *FACTORS)
BLOCKS = 4
BASE_SEED = 2026
SHOTS = 1024
RANDOMIZATIONS = 8
ARMS = (
    "raw", "measurement_twirling", "trex", "gate_twirling", "zne", "raw_at_trex_cost", "raw_at_zne_cost",
)
SHOTS_PER_SETTING = {"raw_at_trex_cost": 1536, "raw_at_zne_cost": 3072}
EXECUTIONS = dict(zip(ARMS, (2048, 2048, 3072, 2048, 6144, 3072, 6144), strict=True))
COMPARISONS = (
    ("measurement_twirling", "raw"), ("trex", "raw"), ("trex", "measurement_twirling"),
    ("gate_twirling", "raw"), ("zne", "raw"), ("trex", "raw_at_trex_cost"), ("zne", "raw_at_zne_cost"),
)


def _options(arm: str, seed: int) -> dict:
    measure_twirl = arm in ("measurement_twirling", "trex")
    gate_twirl = arm == "gate_twirling"
    twirling = {"enable_gates": gate_twirl, "enable_measure": measure_twirl}
    if gate_twirl or measure_twirl:
        twirling.update(num_randomizations=RANDOMIZATIONS, shots_per_randomization=SHOTS // RANDOMIZATIONS)
    resilience = {"measure_mitigation": arm == "trex", "zne_mitigation": arm == "zne", "pec_mitigation": False}
    if arm == "trex":
        resilience["measure_noise_learning"] = {"num_randomizations": RANDOMIZATIONS}
    if arm == "zne":
        resilience["zne"] = {
            "amplifier": "gate_folding",
            "noise_factors": list(FACTORS),
            "extrapolator": "linear",
            "extrapolated_noise_factors": list(EVALUATION_POINTS),
        }
    return {
        "default_shots": SHOTS_PER_SETTING.get(arm, SHOTS),
        "resilience_level": 0,
        "simulator": {"seed_simulator": seed},
        "dynamical_decoupling": {"enable": False},
        "twirling": twirling,
        "resilience": resilience,
    }


def _layout(backend):
    logical = _preparations(3)["plus"]
    level, seed = PRIMARY
    isa = generate_preset_pass_manager(
        optimization_level=level, target=backend.target, initial_layout=list(LAYOUT[:3]), seed_transpiler=seed,
    ).run(logical)
    pub = mapped_observable_pub(isa, OBSERVABLES)
    if isa.layout.final_index_layout() != list(LAYOUT[:3]) or isa.count_ops().get("cx") != 2:
        raise ValueError("GHZ3 compilation does not match the fixed layout and foldable CX count")
    exact = StatevectorEstimator().run([pub]).result()[0].data.evs
    if not np.allclose(exact, IDEAL, atol=1e-12, rtol=0):
        raise ValueError("Mapped GHZ3 observables failed the analytic control")
    return pub, {
        "logical_sha256": circuit_fingerprint(logical),
        "isa_sha256": circuit_fingerprint(isa),
        "initial_layout": isa.layout.initial_index_layout(filter_ancillas=True),
        "final_layout": isa.layout.final_index_layout(),
        "optimization_level": level,
        "transpiler_seed": seed,
        "logical_observables": list(OBSERVABLES),
        "isa_observables": [observable.paulis.to_labels()[0] for observable in pub[1]],
        "analytic_expectations": list(IDEAL),
        "statevector_expectations": exact.tolist(),
        "native_cx": 2,
    }


def _accounting(program, arm: str) -> dict:
    # Read the actual local job input after BQS grouping, twirling, learning and folding.
    roles = [f"noise_factor_{factor}" for factor in FACTORS] if arm == "zne" else ["signal"]
    if arm == "trex":
        roles.append("readout_learning")
    entries = [{
        "role": role,
        "bindings": int(item.size()),
        "executions": int(item.size() * program.shots),
        "template_cx": int(item.circuit.count_ops().get("cx", 0)),
    } for role, item in zip(roles, program.items, strict=True)]
    total = sum(row["executions"] for row in entries)
    if total != EXECUTIONS[arm] or (arm == "zne" and [row["template_cx"] for row in entries] != [2, 6, 10]):
        raise ValueError(f"Unexpected expanded program for {arm}")
    return {
        "shots_per_binding": int(program.shots),
        "items": entries,
        "expanded_executions": total,
        "nominal_qpu_seconds_model": 2 + total * 0.00035,
    }


def _array_data(data) -> tuple[dict, list]:
    series, missing = {}, []
    for field, array in data.items():
        values = np.asarray(array, dtype=float)
        safe = values.astype(object)
        for index in zip(*np.where(~np.isfinite(values))):
            missing.append({"field": field, "index": [int(i) for i in index], "value": str(values[index])})
            safe[index] = None
        series[field] = safe.tolist()
    return series, missing


def _zne_diagnostics(data: dict) -> list[dict]:
    diagnostics = []
    for index, observed in enumerate(data["evs_noise_factors"]):
        fitted = data["evs_extrapolated"][index][0]
        complete = None not in (
            data["evs"][index], data["stds"][index], *observed, *fitted,
            *data["stds_noise_factors"][index], *data["ensemble_stds_noise_factors"][index],
            *data["stds_extrapolated"][index][0],
        )
        diagnostics.append({
            "status": "finite_model_uncertainty" if complete else "incomplete_fit_or_uncertainty",
            "two_lowest_factor_intercept": 1.5 * observed[0] - 0.5 * observed[1]
            if observed[0] is not None and observed[1] is not None else None,
            "max_abs_fit_residual": max(abs(raw - fit) for raw, fit in zip(observed, fitted[1:], strict=True))
            if None not in (*observed, *fitted) else None,
        })
    return diagnostics


def _metadata_value(value):
    # Local Runtime returns an Executor metadata dataclass and a ZNE array of model names.
    if is_dataclass(value):
        return _metadata_value(asdict(value))
    if isinstance(value, (np.ndarray, np.generic)):
        return _metadata_value(value.tolist())
    if isinstance(value, dict):
        return {key: _metadata_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_metadata_value(item) for item in value]
    return value


def _run_arm(backend, pub, arm: str, seed: int) -> dict:
    from qiskit_ibm_runtime.executor_estimator import Estimator
    from qiskit_ibm_runtime.fake_provider.local_runtime_job import LocalRuntimeJob

    requested = _options(arm, seed)
    start = perf_counter()
    estimator = Estimator(mode=backend, options=requested)
    finalized = estimator.finalize_options().model_dump(mode="json")
    job = estimator.run([pub])
    if not isinstance(job, LocalRuntimeJob):  # Fixed fake-backend construction is the primary boundary.
        raise RuntimeError("Expected a local Runtime job")
    accounting = _accounting(job.inputs, arm)
    result = job.result()
    (pub_result,) = result
    data, nonfinite = _array_data(pub_result.data)
    run = {
        "requested_options": requested,
        "finalized_options": finalized,
        "metadata": _metadata_value(result.metadata),
        "pub_metadata": _metadata_value(pub_result.metadata),
        "accounting": accounting,
        "data": data,
        "nonfinite": nonfinite,
        "elapsed_seconds": perf_counter() - start,
    }
    if arm == "zne":
        run["zne_diagnostics"] = _zne_diagnostics(data)
    return run


def _stats(values) -> dict:
    finite = [value for value in values if value is not None]
    return {
        "finite_blocks": len(finite),
        "mean": mean(finite) if finite else None,
        "block_sem": stdev(finite) / sqrt(len(finite)) if len(finite) > 1 else None,
    }


def _summary(blocks: list) -> dict:
    differences = {}
    arms = {}
    for arm in ARMS:
        arms[arm] = {}
        for index, observable in enumerate(OBSERVABLES):
            samples = [block["runs"][arm]["data"]["evs"][index] for block in blocks]
            signed = [sample - IDEAL[index] for sample in samples if sample is not None]
            arms[arm][observable] = {
                "expectation": _stats(samples),
                "signed_error": mean(signed) if signed else None,
                "mean_absolute_error": mean(abs(value) for value in signed) if signed else None,
            }
    for arm, control in COMPARISONS:
        differences[f"{arm}_minus_{control}"] = {}
        for index, observable in enumerate(OBSERVABLES):
            pairs = [
                (block["runs"][arm]["data"]["evs"][index], block["runs"][control]["data"]["evs"][index])
                for block in blocks
            ]
            deltas = [
                abs(a - IDEAL[index]) - abs(b - IDEAL[index])
                for a, b in pairs if a is not None and b is not None
            ]
            differences[f"{arm}_minus_{control}"][observable] = _stats(deltas)
    return {"arms": arms, "absolute_error_differences_by_block": differences}


def run_mitigation(*, revision: str | None = None, dirty: bool | None = None) -> dict:
    """Execute four sequential blocks against a bundled IBM calibration snapshot."""
    if version("qiskit-ibm-runtime") != "0.51.0":
        raise ValueError("Install the pinned Runtime 0.51.0 environment")
    backend, target = _snapshot_backend()
    target["primitive"] = "qiskit_ibm_runtime.executor_estimator.Estimator"
    pub, circuit = _layout(backend)
    blocks = []
    for index in range(BLOCKS):
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        runs = {arm: _run_arm(backend, pub, arm, BASE_SEED + 100 * index + ARMS.index(arm)) for arm in order}
        blocks.append({"index": index, "order": list(order), "runs": runs})
    record = {
        "schema_version": 1,
        "source": "calibration_snapshot_simulation",
        "experiment": "ghz3_mitigation",
        "target": target,
        "circuit": circuit,
        "provenance": {
            "git_revision": revision, "git_dirty_at_start": dirty,
            "python": platform.python_version(), "platform": f"{platform.system()} {platform.machine()}",
            "packages": {name: version(name) for name in ("qiskit", "qiskit-aer", "qiskit-ibm-runtime", "numpy", "scipy")},
        },
        "blocks": blocks,
        "summary": _summary(blocks),
    }
    validate_mitigation(record)
    return record


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise ValueError(f"Invalid mitigation record: {field}")


def _finite(value) -> bool:
    return type(value) in (int, float) and -float("inf") < value < float("inf")


def _contains_options(actual, requested) -> bool:
    if isinstance(requested, dict):
        return isinstance(actual, dict) and all(
            key in actual and _contains_options(actual[key], option) for key, option in requested.items()
        )
    # SDK may normalize factor integers to floats. Boolean flags must be actual booleans.
    return actual is requested if type(requested) is bool else actual == requested


def _validate_data(run: dict, arm: str) -> None:
    data = run.get("data")
    shapes = {"evs": (2,), "stds": (2,)}
    if arm == "zne":
        for field in ("evs_noise_factors", "stds_noise_factors", "ensemble_stds_noise_factors"):
            shapes[field] = (2, len(FACTORS))
        for field in ("evs_extrapolated", "stds_extrapolated"):
            shapes[field] = (2, 1, len(EVALUATION_POINTS))
    else:
        shapes["ensemble_standard_error"] = (2,)
    _require(isinstance(data, dict) and data.keys() == shapes.keys(), f"{arm} data fields")
    missing = set()
    for field, shape in shapes.items():
        values = np.asarray(data[field], dtype=object)
        _require(values.shape == shape, f"{arm} {field} shape")
        for position, value in np.ndenumerate(values):
            if value is None:
                missing.add((field, position))
            else:
                _require(_finite(value) and (value >= 0 if "std" in field or "error" in field else True),
                         f"{arm} {field} value")
    markers = run.get("nonfinite")
    _require(isinstance(markers, list), f"{arm} nonfinite markers")
    for marker in markers:
        _require(isinstance(marker, dict) and isinstance(marker.get("field"), str)
                 and isinstance(marker.get("index"), list) and all(type(i) is int for i in marker["index"])
                 and marker.get("value") in ("inf", "-inf", "nan"), f"{arm} nonfinite marker")
        location = (marker["field"], tuple(marker["index"]))
        _require(location in missing, f"{arm} nonfinite marker location")
        missing.remove(location)
    _require(not missing, f"{arm} unreported nonfinite values")
    if arm == "zne":
        # With one extrapolator and the zero-noise point first, both SDK fields
        # describe the same estimate whenever the pair is available.
        for estimate, fitted in zip(data["evs"], data["evs_extrapolated"], strict=True):
            zero_noise = fitted[0][0]
            if estimate is not None and zero_noise is not None:
                _require(abs(estimate - zero_noise) <= 1e-12, "ZNE zero-noise expectation disagrees with fitted value")
        _require(run.get("zne_diagnostics") == _zne_diagnostics(data), "ZNE diagnostics")
    else:
        _require("zne_diagnostics" not in run, f"{arm} unexpected ZNE diagnostics")


def _validate_accounting(accounting, arm: str) -> None:
    _require(isinstance(accounting, dict), f"{arm} accounting")
    twirled = arm in ("trex", "measurement_twirling", "gate_twirling")
    per_binding = SHOTS // RANDOMIZATIONS if twirled else SHOTS_PER_SETTING.get(arm, SHOTS)
    if arm == "zne":
        expected = [(f"noise_factor_{factor}", 2, 2 * factor) for factor in FACTORS]
    else:
        expected = [("signal", 2 * RANDOMIZATIONS if twirled else 2, 2)]
        if arm == "trex":
            expected.append(("readout_learning", RANDOMIZATIONS, 0))
    rows = [{"role": role, "bindings": size, "executions": size * per_binding, "template_cx": cx}
            for role, size, cx in expected]
    _require(type(accounting.get("shots_per_binding")) is int and accounting["shots_per_binding"] == per_binding
             and accounting.get("items") == rows and accounting.get("expanded_executions") == EXECUTIONS[arm]
             and accounting.get("nominal_qpu_seconds_model") == 2 + EXECUTIONS[arm] * 0.00035, f"{arm} expanded cost")


def validate_mitigation(record) -> None:
    """Check local result structure, options, budgets and estimate-derived summaries."""
    _require(isinstance(record, dict) and type(record.get("schema_version")) is int
             and record["schema_version"] == 1 and record.get("experiment") == "ghz3_mitigation"
             and record.get("source") == "calibration_snapshot_simulation", "experiment and source")
    target, circuit, provenance, blocks = (record.get(field) for field in ("target", "circuit", "provenance", "blocks"))
    _require(isinstance(target, dict) and target.get("name") == "fake_manila"
             and target.get("path") == list(LAYOUT) and bool(target.get("calibration_utc"))
             and target.get("primitive") == "qiskit_ibm_runtime.executor_estimator.Estimator", "snapshot target")
    _require(isinstance(circuit, dict) and all(
        isinstance(circuit.get(key), str) and len(circuit[key]) == 64
        and all(char in "0123456789abcdef" for char in circuit[key]) for key in ("logical_sha256", "isa_sha256")
    ), "circuit fingerprints")
    _require(circuit.get("logical_observables") == list(OBSERVABLES)
             and circuit.get("isa_observables") == ["XXXII", "ZZIII"]
             and circuit.get("initial_layout") == circuit.get("final_layout") == list(LAYOUT[:3])
             and circuit.get("optimization_level") == PRIMARY[0] and circuit.get("transpiler_seed") == PRIMARY[1]
             and circuit.get("native_cx") == 2 and circuit.get("analytic_expectations") == list(IDEAL),
             "frozen layout and observables")
    exact = circuit.get("statevector_expectations")
    _require(isinstance(exact, list) and len(exact) == len(IDEAL)
             and all(_finite(x) and abs(x - y) <= 1e-12 for x, y in zip(exact, IDEAL)), "exact expectations")
    _require(isinstance(provenance, dict) and isinstance(provenance.get("packages"), dict)
             and all(isinstance(provenance["packages"].get(name), str) and provenance["packages"][name]
                     for name in ("qiskit", "qiskit-aer", "qiskit-ibm-runtime", "numpy", "scipy"))
             and provenance["packages"]["qiskit-ibm-runtime"] == "0.51.0", "environment")
    _require(isinstance(blocks, list) and len(blocks) == BLOCKS, "blocks")
    for index, block in enumerate(blocks):
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        _require(isinstance(block, dict) and type(block.get("index")) is int and block["index"] == index
                 and block.get("order") == list(order) and isinstance(block.get("runs"), dict)
                 and block["runs"].keys() == set(ARMS), f"block {index} plan")
        for arm, run in block["runs"].items():
            requested = _options(arm, BASE_SEED + 100 * index + ARMS.index(arm))
            _require(isinstance(run, dict) and run.get("requested_options") == requested
                     and _contains_options(run.get("finalized_options"), requested)
                     and _finite(run.get("elapsed_seconds")) and run["elapsed_seconds"] >= 0,
                     f"{arm} requested and finalized options")
            metadata = run.get("metadata")
            _require(isinstance(metadata, dict) and _contains_options(metadata.get("options"), requested)
                     and metadata.get("shots") == SHOTS_PER_SETTING.get(arm, SHOTS)
                     and isinstance(run.get("pub_metadata"), dict), f"{arm} returned metadata")
            _validate_data(run, arm)
            _validate_accounting(run.get("accounting"), arm)
    _require(record.get("summary") == _summary(blocks), "summaries from observed estimates")
