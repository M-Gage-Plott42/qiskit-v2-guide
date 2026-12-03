"""Bounded offline GHZ characterization with ideal and optional fake-target arms."""

from datetime import UTC, datetime
from importlib.metadata import version
from itertools import product
from math import isclose
import platform

import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit
from qiskit.exceptions import QiskitError
from qiskit.primitives import StatevectorEstimator, StatevectorSampler
from qiskit.quantum_info import DensityMatrix, Statevector
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from .measurements import binomial_lower_limit, circuit_fingerprint, mapped_observable_pub


WIDTHS = (2, 3, 5)
LAYOUT = (4, 3, 2, 1, 0)
SEEDS = (2026, 2027, 2028)
PRIMARY = (1, 2026)
SHOTS = 1024
SIMULATOR_SEED = 2026
MIXTURE_SEED = 4026
STATES = ("plus", "minus", "mixture")
BASES = ("z", "x")
PREPARATIONS = ("plus", "minus", "zero", "one")
SETTINGS = tuple(f"{state}_{basis}" for state in PREPARATIONS for basis in BASES) + ("control_z",)
TARGET = "fake_manila"
ARMS = {"ideal": "ideal_simulation", "snapshot": "calibration_snapshot_simulation"}
PROBABILITY_ATOL = 1e-12


def _preparations(width: int) -> dict[str, QuantumCircuit]:
    plus = QuantumCircuit(width, name="plus")
    plus.h(0)
    for qubit in range(width - 1):
        plus.cx(qubit, qubit + 1)
    minus = plus.copy(name="minus")
    minus.z(0)
    zero, one = (QuantumCircuit(width, name=name) for name in ("zero", "one"))
    one.x(range(width))
    control = QuantumCircuit(width, name="control")
    control.x(0)
    return {"plus": plus, "minus": minus, "zero": zero, "one": one, "control": control}


def _measured(preparations: dict[str, QuantumCircuit]) -> dict[str, QuantumCircuit]:
    circuits = {}
    for setting in SETTINGS:
        name, basis = setting.split("_")
        circuit = preparations[name].copy(name=setting)
        if basis == "x":
            circuit.h(range(circuit.num_qubits))
        circuit.add_register(ClassicalRegister(circuit.num_qubits, "c"))
        circuit.measure(range(circuit.num_qubits), range(circuit.num_qubits))
        circuits[setting] = circuit
    return circuits


def _reference(preparations: dict[str, QuantumCircuit], width: int) -> dict:
    density = {name: DensityMatrix.from_instruction(circuit) for name, circuit in preparations.items()}
    density["mixture"] = DensityMatrix((density["zero"].data + density["one"].data) / 2)
    hadamards = QuantumCircuit(width)
    hadamards.h(range(width))
    return {
        state: {
            "z": density[state].probabilities().tolist(),
            "x": density[state].evolve(hadamards).probabilities().tolist(),
        }
        for state in STATES
    }


def _shot_plan(width: int) -> dict[str, int]:
    shots = dict.fromkeys(SETTINGS, SHOTS)
    generator = np.random.default_rng(MIXTURE_SEED + width)
    # Independently draw the number of zero preparations in each basis.
    for basis in BASES:
        zero_shots = int(generator.binomial(SHOTS, 0.5))
        shots[f"zero_{basis}"] = zero_shots
        shots[f"one_{basis}"] = SHOTS - zero_shots
    return shots


def _summary(width: int, z_counts: dict, x_counts: dict) -> dict:
    endpoints = z_counts.get("0" * width, 0) + z_counts.get("1" * width, 0)
    even = sum(n for bits, n in x_counts.items() if bits.count("1") % 2 == 0)
    p_z, p_x = endpoints / SHOTS, even / SHOTS
    neighbors = [
        sum(n for bits, n in z_counts.items() if bits[width - 1 - q] == bits[width - 2 - q])
        for q in range(width - 1)
    ]
    return {
        "p_z": p_z, "p_x": p_x,
        "global_x": 2 * p_x - 1,
        "adjacent_zz_q0_first": [2 * agreeing / SHOTS - 1 for agreeing in neighbors],
        "fidelity_lower_bound_estimate": max(0.0, p_z + p_x - 1),
        "fidelity_lower_confidence_bound_95": max(
            0.0, binomial_lower_limit(endpoints, SHOTS) + binomial_lower_limit(even, SHOTS) - 1,
        ),
    }


def _state_counts(counts: dict[str, dict], state: str, basis: str) -> dict:
    if state != "mixture":
        return counts[f"{state}_{basis}"]
    zero, one = (counts[f"{component}_{basis}"] for component in ("zero", "one"))
    return {bits: zero.get(bits, 0) + one.get(bits, 0) for bits in sorted(zero.keys() | one.keys())}


def _sample(sampler, circuits: dict[str, QuantumCircuit], shots: dict, width: int, source: str) -> dict:
    seeds = {}
    if source == ARMS["snapshot"]:
        # Aer batches by shot count and reuses the supplied seed for every batch.
        # Give each batch a separate seed so mixture components don't reuse a stream.
        counts = {}
        seeds = _snapshot_seeds(width, shots)
        for shot_count, seed in seeds.items():
            sampler.options.run_options["seed_simulator"] = seed
            batch = {setting: count for setting, count in shots.items() if count == int(shot_count)}
            counts.update(_draw_counts(sampler, circuits, batch))
    else:
        counts = _draw_counts(sampler, circuits, shots)
    sample = {
        "source": source,
        "counts": counts,
        "summary": {
            state: _summary(width, _state_counts(counts, state, "z"), _state_counts(counts, state, "x"))
            for state in STATES
        },
    }
    if seeds:
        sample["seeds_by_shot_count"] = seeds
    return sample


def _snapshot_seeds(width: int, shots: dict) -> dict:
    return {str(count): SIMULATOR_SEED + 10_000 * width + count for count in sorted(set(shots.values()))}


def _draw_counts(sampler, circuits: dict[str, QuantumCircuit], shots: dict) -> dict:
    pubs = [(circuits[setting], None, count) for setting, count in shots.items()]
    return {
        setting: dict(sorted(pub.data.c.get_counts().items()))
        for setting, pub in zip(shots, sampler.run(pubs).result(), strict=True)
    }


def _verify_compiled_distribution(circuit: QuantumCircuit, width: int, setting: str) -> None:
    """Check the full noiseless distribution in the actual classical-bit order."""
    measurements = [
        (circuit.find_bit(instruction.clbits[0]).index, circuit.find_bit(instruction.qubits[0]).index)
        for instruction in circuit.data if instruction.operation.name == "measure"
    ]
    classical, physical = zip(*sorted(measurements)) if measurements else ((), ())
    if classical != tuple(range(width)) or circuit.num_clbits != width or len(set(physical)) != width:
        raise ValueError(f"Compiled {width}-qubit {setting} has an invalid classical measurement mapping")

    # Statevector marginalizes unused physical qubits and orders the remaining
    # bit positions as c[0], c[1], ... using the compiled measurement wires.
    preparation_circuit = circuit.remove_final_measurements(inplace=False)
    if any(instruction.operation.name == "measure" for instruction in preparation_circuit.data):
        raise ValueError(f"Compiled {width}-qubit {setting} has nonterminal measurement")
    state = Statevector.from_instruction(preparation_circuit)
    observed = state.probabilities(qargs=list(physical))
    preparation, basis = setting.split("_")
    expected = _analytic(width, preparation, basis)
    if not np.allclose(observed, expected, atol=PROBABILITY_ATOL, rtol=0):
        difference = np.max(np.abs(observed - expected))
        raise ValueError(
            f"Compiled {width}-qubit {setting} distribution differs from analytic probabilities by {difference:.3g}"
        )
    if physical != tuple(circuit.layout.final_index_layout()):
        raise ValueError(f"Compiled {width}-qubit {setting} measurement mapping disagrees with its final layout")


def _compile(circuits: dict[str, QuantumCircuit], width: int, target) -> tuple[list[dict], dict]:
    sweep = []
    primary = {}
    layout = list(LAYOUT[:width])
    logical_hashes = {name: circuit_fingerprint(circuit) for name, circuit in circuits.items()}
    for level, seed in product(range(4), SEEDS):
        manager = generate_preset_pass_manager(
            optimization_level=level, target=target, initial_layout=layout, seed_transpiler=seed,
        )
        compiled = {name: manager.run(circuit) for name, circuit in circuits.items()}
        rows = {}
        for name, circuit in compiled.items():
            two_qubit = {}
            for instruction in circuit.data:
                gate = instruction.operation.name
                if gate == "barrier":  # Compiler directive and not a target operation.
                    continue
                physical = tuple(circuit.find_bit(qubit).index for qubit in instruction.qubits)
                if not target.instruction_supported(operation_name=gate, qargs=physical):
                    title = _setting_title(width, name, level, seed)
                    raise ValueError(f"Compiled {title}: {gate} unsupported on {physical}")
                if len(physical) == 2:
                    two_qubit[gate] = two_qubit.get(gate, 0) + 1
            _verify_compiled_distribution(circuit, width, name)
            try:
                duration = float(circuit.estimate_duration(target, unit="s"))
            except QiskitError:
                duration = None
            rows[name] = {
                "initial_layout": circuit.layout.initial_index_layout(filter_ancillas=True),
                "final_layout": circuit.layout.final_index_layout(),
                "logical_sha256": logical_hashes[name],
                "isa_sha256": circuit_fingerprint(circuit),
                "depth": circuit.depth(),
                "native_two_qubit_gates": two_qubit,
                "duration_s": duration,
                "duration_unavailable_reason": None if duration is not None else "Target instruction duration unavailable",
            }
        sweep.append({"optimization_level": level, "seed": seed, "circuits": rows})
        if (level, seed) == PRIMARY:
            primary = compiled
    return sweep, primary


def _setting_title(width: int, setting: str, level: int, seed: int) -> str:
    return f"width {width}, {setting}, optimization {level}, seed {seed}"


def _mapped_exact(primary: dict[str, QuantumCircuit], width: int) -> dict:
    # The X-on-q0 control makes the first and last logical Z roles distinguishable.
    labels = {
        "plus": ("X" * width,),
        "minus": ("X" * width,),
        "control": ("X" * width, "I" * (width - 1) + "Z", "Z" + "I" * (width - 1)),
    }
    pubs = [
        mapped_observable_pub(primary[f"{state}_z"].remove_final_measurements(inplace=False), roles)
        for state, roles in labels.items()
    ]
    results = StatevectorEstimator().run(pubs).result()
    return {
        state: {"observables": list(roles), "evs": pub.data.evs.tolist()}
        for (state, roles), pub in zip(labels.items(), results, strict=True)
    }


def _snapshot_backend():
    from qiskit_ibm_runtime.fake_provider import FakeManilaV2

    backend = FakeManilaV2()
    if any(edge not in backend.coupling_map.get_edges() for edge in zip(LAYOUT, LAYOUT[1:])):
        raise ValueError("The fixed path is unavailable on the fake target")
    return backend, {
        "name": backend.name,
        "calibration_utc": backend.properties().last_update_date.astimezone(UTC).isoformat(),
        "path": list(LAYOUT),
        "primitive": "qiskit_aer.primitives.SamplerV2",
    }


def run_ghz(*, fake_backend: bool = False, revision: str | None = None, dirty: bool | None = None) -> dict:
    """Run widths 2, 3 and 5 using pinned local simulators."""
    packages = {package: version(package) for package in ("numpy", "qiskit", "scipy")}
    snapshot = None
    if fake_backend:
        from qiskit_aer.primitives import SamplerV2 as AerSampler

        backend, snapshot = _snapshot_backend()
        packages.update({package: version(package) for package in ("qiskit-aer", "qiskit-ibm-runtime")})

    widths = {}
    for width in WIDTHS:
        preparations = _preparations(width)
        circuits = _measured(preparations)
        shot_plan = _shot_plan(width)
        ideal_sampler = StatevectorSampler(seed=np.random.default_rng(SIMULATOR_SEED))
        row = {
            "reference": _reference(preparations, width),
            "shots": shot_plan,
            "ideal": _sample(ideal_sampler, circuits, shot_plan, width, ARMS["ideal"]),
        }
        if fake_backend:
            row["compilation"], primary = _compile(circuits, width, backend.target)
            row["mapped_exact"] = _mapped_exact(primary, width)
            sampler = AerSampler.from_backend(
                backend, options={"backend_options": {"max_parallel_threads": 1}},
            )
            row["snapshot"] = _sample(sampler, primary, shot_plan, width, ARMS["snapshot"])
        widths[str(width)] = row

    record = {
        "schema_version": 1,
        "experiment": "ghz_characterization",
        "provenance": {
            "git_revision": revision, "git_dirty_at_start": dirty,
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.machine()}",
            "packages": packages,
            "circuit_serializer": "qiskit.qasm3.dumps (OpenQASM 3)",
        },
        "configuration": {
            "bit_order": "c[n-1]...c[0]; logical q[i] -> c[i]",
            "simulator_seed": SIMULATOR_SEED, "mixture_seed_base": MIXTURE_SEED,
            "shots_per_setting": SHOTS, "primary_optimization_level": PRIMARY[0], "primary_seed": PRIMARY[1],
        },
        "target": snapshot,
        "widths": widths,
    }
    validate_ghz(record)
    return record


def replay_ghz_compilation(record: dict) -> int:
    """Rebuild stored compiler evidence locally and return the number of circuits checked."""
    validate_ghz(record)
    if record["target"] is None:
        raise ValueError("GHZ compilation replay requires a fake-backend record")
    backend, target = _snapshot_backend()
    if record["target"] != target:
        raise ValueError("GHZ compilation replay target metadata mismatch")
    for package, recorded in record["provenance"]["packages"].items():
        if version(package) != recorded:
            raise ValueError(f"GHZ compilation replay package version mismatch: {package}")
    count = 0
    for width in WIDTHS:
        actual, _ = _compile(_measured(_preparations(width)), width, backend.target)
        stored = record["widths"][str(width)]["compilation"]
        for current, previous in zip(actual, stored, strict=True):
            for name, data in current["circuits"].items():
                title = _setting_title(width, name, current["optimization_level"], current["seed"])
                for field, value in data.items():
                    if value != previous["circuits"][name][field]:
                        raise ValueError(f"GHZ compilation replay mismatch in {title}: {field}")
                count += 1
    return count


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise ValueError(f"Invalid GHZ result: {field}")


def _fields(value, names, field: str) -> None:
    _require(isinstance(value, dict) and value.keys() == set(names), field)


def _near(value, expected: float) -> bool:
    return type(value) in (int, float) and -1 <= value <= 1 and isclose(value, expected, abs_tol=1e-12, rel_tol=0)


def _is_digest(value, length: int = 64) -> bool:
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def _analytic(width: int, state: str, basis: str) -> list[float]:
    size = 1 << width
    deterministic_z = {"zero": 0, "one": size - 1, "control": 1}
    if state in deterministic_z:
        if basis == "x":
            return [1 / size] * size
        return [float(bit == deterministic_z[state]) for bit in range(size)]
    if basis == "z":
        return [0.5] + [0.0] * (size - 2) + [0.5]
    if state == "mixture":
        return [1 / size] * size
    parity = int(state == "minus")
    return [2 / size if bit.bit_count() % 2 == parity else 0.0 for bit in range(size)]


def _vector_matches(value, expected: list) -> bool:
    return isinstance(value, list) and len(value) == len(expected) and all(
        _near(a, b) for a, b in zip(value, expected)
    )


def _validate_counts(arm: dict, name: str, width: int, shots: dict) -> None:
    fields = ("source", "counts", "summary")
    if name == "snapshot":
        fields += ("seeds_by_shot_count",)
    _fields(arm, fields, f"{name} arm")
    _require(arm["source"] == ARMS[name], f"{name} source")
    if name == "snapshot":
        expected_seeds = _snapshot_seeds(width, shots)
        seeds = arm["seeds_by_shot_count"]
        _fields(seeds, expected_seeds, "snapshot seed groups")
        _require(all(type(seeds[key]) is int and seeds[key] == seed for key, seed in expected_seeds.items()),
                 "snapshot seeds")
    counts = arm["counts"]
    _fields(counts, SETTINGS, "measurement settings")
    for setting, expected_shots in shots.items():
        data = counts[setting]
        _require(isinstance(data, dict) and all(
            isinstance(bits, str) and len(bits) == width and set(bits) <= {"0", "1"}
            and type(count) is int and 0 < count <= SHOTS for bits, count in data.items()
        ), f"{setting} outcomes")
        _require(sum(data.values()) == expected_shots, f"{setting} shot total")
        if name == "ideal":
            preparation, basis = setting.split("_")
            if preparation in ("plus", "minus"):
                probabilities = _analytic(width, preparation, basis)
                _require(all(probabilities[int(bits, 2)] > 0 for bits in data), f"{setting} ideal parity/support")
            elif basis == "z":
                expected = {"zero": "0" * width, "one": "1" * width, "control": "0" * (width - 1) + "1"}
                _require(data == {expected[preparation]: expected_shots}, f"{setting} ideal bit order")
    _require(counts["control_z"].get("0" * (width - 1) + "1", 0) > SHOTS // 2, "asymmetric readout control")
    _fields(arm["summary"], STATES, "summary cases")
    for state in STATES:
        expected = _summary(width, _state_counts(counts, state, "z"), _state_counts(counts, state, "x"))
        observed = arm["summary"][state]
        _fields(observed, expected, "summary fields")
        for field, value in expected.items():
            matches = _vector_matches(observed[field], value) if isinstance(value, list) else _near(observed[field], value)
            _require(matches, f"{state} {field} from counts")


def _validate_compilation(width: int, sweep, mapped) -> None:
    order = list(product(range(4), SEEDS))
    _require(isinstance(sweep, list) and len(sweep) == len(order), "compilation sweep size")
    logical_hashes = {}
    layout = list(LAYOUT[:width])
    for settings, (level, seed) in zip(sweep, order, strict=True):
        _fields(settings, ("optimization_level", "seed", "circuits"), "compiler fields")
        _require(type(settings["optimization_level"]) is int and settings["optimization_level"] == level
                 and type(settings["seed"]) is int and settings["seed"] == seed, "compiler level and seed")
        _fields(settings["circuits"], SETTINGS, "compiled circuits")
        for name, circuit in settings["circuits"].items():
            _fields(circuit, ("initial_layout", "final_layout", "logical_sha256", "isa_sha256", "depth",
                              "native_two_qubit_gates", "duration_s", "duration_unavailable_reason"), "resources")
            for key in ("initial_layout", "final_layout"):
                physical = circuit[key]
                _require(isinstance(physical, list) and len(physical) == width and all(
                    type(index) is int and index in LAYOUT for index in physical
                ) and len(set(physical)) == width, key)
            _require(circuit["initial_layout"] == layout, "fixed initial layout")
            logical = circuit["logical_sha256"]
            _require(_is_digest(logical) and logical_hashes.setdefault(name, logical) == logical
                     and _is_digest(circuit["isa_sha256"]), "circuit fingerprints")
            _require(type(circuit["depth"]) is int and circuit["depth"] >= 1, "depth")
            gates = circuit["native_two_qubit_gates"]
            _require(isinstance(gates, dict) and all(
                isinstance(gate, str) and gate and type(n) is int and n > 0 for gate, n in gates.items()
            ), "native two-qubit operations")
            duration, reason = circuit["duration_s"], circuit["duration_unavailable_reason"]
            _require((type(duration) is float and 0 < duration < float("inf") and reason is None)
                     or (duration is None and isinstance(reason, str) and reason.strip()), "target duration")
    _fields(mapped, ("plus", "minus", "control"), "mapped observable cases")
    for name, labels, values in (
        ("plus", ["X" * width], [1]),
        ("minus", ["X" * width], [-1]),
        ("control", ["X" * width, "I" * (width - 1) + "Z", "Z" + "I" * (width - 1)], [0, -1, 1]),
    ):
        _fields(mapped[name], ("observables", "evs"), "mapped observable fields")
        _require(mapped[name]["observables"] == labels and _vector_matches(mapped[name]["evs"], values),
                 f"{name} mapped observable values and order")


def validate_ghz(record) -> None:
    """Validate GHZ schema and consistency for each supported width."""
    _fields(record, ("schema_version", "experiment", "provenance", "configuration", "target", "widths"), "record fields")
    _require(type(record["schema_version"]) is int and record["schema_version"] == 1
             and record["experiment"] == "ghz_characterization", "schema and experiment")
    target = record["target"]
    config = record["configuration"]
    _fields(config, ("bit_order", "simulator_seed", "mixture_seed_base", "shots_per_setting",
                     "primary_optimization_level", "primary_seed"), "configuration fields")
    _require(config["bit_order"] == "c[n-1]...c[0]; logical q[i] -> c[i]" and all(
        type(config[name]) is int and config[name] == expected for name, expected in (
            ("simulator_seed", SIMULATOR_SEED), ("mixture_seed_base", MIXTURE_SEED), ("shots_per_setting", SHOTS),
            ("primary_optimization_level", PRIMARY[0]), ("primary_seed", PRIMARY[1]),
        )
    ), "measurement and compiler configuration")
    provenance = record["provenance"]
    _fields(provenance, ("git_revision", "git_dirty_at_start", "python", "platform", "packages", "circuit_serializer"),
            "provenance fields")
    revision, dirty = provenance["git_revision"], provenance["git_dirty_at_start"]
    _require((revision is None and dirty is None) or (_is_digest(revision, 40) and type(dirty) is bool),
             "Git provenance")
    _require(provenance["circuit_serializer"] == "qiskit.qasm3.dumps (OpenQASM 3)", "circuit serializer")
    names = ("numpy", "qiskit", "scipy") if target is None else ("numpy", "qiskit", "scipy", "qiskit-aer", "qiskit-ibm-runtime")
    _fields(provenance["packages"], names, "package names")
    _require(all(isinstance(value, str) and value.strip() for value in (
        provenance["python"], provenance["platform"], *provenance["packages"].values(),
    )), "version and platform values")
    if target is not None:
        _fields(target, ("name", "calibration_utc", "path", "primitive"), "fake target fields")
        _require(target["name"] == TARGET and target["primitive"] == "qiskit_aer.primitives.SamplerV2"
                 and isinstance(target["path"], list) and all(type(index) is int for index in target["path"])
                 and target["path"] == list(LAYOUT), "fake target and path")
        try:
            utc = datetime.fromisoformat(target["calibration_utc"]).utcoffset() == UTC.utcoffset(None)
        except (TypeError, ValueError):
            utc = False
        _require(utc, "target calibration timestamp")
    _fields(record["widths"], map(str, WIDTHS), "supported widths")
    for width in WIDTHS:
        row = record["widths"][str(width)]
        fields = ("reference", "shots", "ideal")
        if target is not None:
            fields += ("compilation", "mapped_exact", "snapshot")
        _fields(row, fields, "width record fields")
        _fields(row["reference"], STATES, "exact cases")
        for state, probabilities in row["reference"].items():
            _fields(probabilities, BASES, "exact bases")
            for basis, observed in probabilities.items():
                _require(_vector_matches(observed, _analytic(width, state, basis)),
                         f"{width}-qubit {state} {basis} analytic agreement")
        shot_plan = _shot_plan(width)
        _fields(row["shots"], SETTINGS, "shot plan settings")
        _require(all(type(row["shots"][case]) is int and row["shots"][case] == count
                     for case, count in shot_plan.items()), "shot plan")
        _validate_counts(row["ideal"], "ideal", width, shot_plan)
        if target is not None:
            _validate_compilation(width, row["compilation"], row["mapped_exact"])
            _validate_counts(row["snapshot"], "snapshot", width, shot_plan)
