"""Prepare the bounded Bell workload and recover an existing job by its private binding."""

import base64
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from math import isfinite
import zlib

import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit
from qiskit.exceptions import QiskitError
from qiskit.quantum_info import Statevector
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from .bell import BIT_ORDER, EXPECTED, OPTIMIZATION_LEVEL, OUTCOMES, SHOTS, TRANSPILER_SEED, _circuits, _summarize_counts
from .measurements import circuit_fingerprint
from .physical_campaign import (
    CampaignError, ID_PATTERN, STAGE_LIMITS, canonical_json, instance_fingerprint, manifest_digest, ru_units,
)
from .physical_listing import collect_listing


CALIBRATION_MAX_AGE = timedelta(hours=48)
NATIVE_ENTANGLERS = ("cx", "cz", "ecr")
_RECOVERY_PAGE_LIMIT = 20


def _number(value, low, high=float("inf")) -> bool:
    return type(value) in (int, float) and isfinite(value) and low <= value <= high


def _edges(target) -> list[tuple[float, tuple[int, int]]]:
    # Rank edges using one entangling operation and both readouts. This is a
    # selection proxy for the fixed Bell workload, not a fidelity prediction.
    measures = target["measure"] if "measure" in target.operation_names else {}
    scores = {}
    for name in NATIVE_ENTANGLERS:
        if name not in target.operation_names:
            continue
        for qargs, gate in target[name].items():
            if qargs is None or len(qargs) != 2:
                continue
            props = (gate, *(measures.get((q,)) for q in qargs))
            if all(p is not None and _number(p.error, 0, 1) and _number(p.duration, 0) for p in props):
                score = sum(p.error for p in props)
                scores[qargs] = min(score, scores.get(qargs, score))
    return sorted((score, pair) for pair, score in scores.items())


def _backend_snapshot(backend, now: datetime, preview: bool) -> dict:
    status = backend.status()
    if not preview and (status.operational is not True or status.status_msg != "active"):
        raise CampaignError("The physical backend is not currently active.")
    cfg = backend.configuration()
    if cfg.simulator or type(status.pending_jobs) is not int or status.pending_jobs < 0:
        raise CampaignError("The physical backend or its queue status is unavailable.")
    stamp = getattr(backend.properties(), "last_update_date", None)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise CampaignError("The calibration timestamp is unavailable.")
    stamp = stamp.astimezone(UTC)
    if not preview and not timedelta(0) <= now - stamp <= CALIBRATION_MAX_AGE:
        raise CampaignError("The backend calibration is stale or unverifiable.")
    rep_delay = getattr(cfg, "default_rep_delay", None)
    delay_range = getattr(cfg, "rep_delay_range", None)
    if (not isinstance(delay_range, (list, tuple)) or len(delay_range) != 2
            or not all(_number(delay, 0) for delay in delay_range)
            or not _number(rep_delay, *delay_range)):
        raise CampaignError("The repetition delay is unavailable or outside its supported range.")
    return {
        "backend": backend.name, "calibration_utc": stamp.isoformat(),
        "calibration_id": getattr(backend, "calibration_id", None),
        "rep_delay_s": rep_delay, "rep_delay_range_s": list(delay_range), "pending_jobs": status.pending_jobs,
    }


def _target_metadata(backend, pair: tuple, snapshot: dict) -> dict:
    timing = {}
    candidates = ((pair[0],), (pair[1],), pair, pair[::-1])
    for name in sorted(backend.target.operation_names):
        properties = backend.target[name]
        timing[name] = [
            {"qargs": list(qargs), "duration": props.duration, "error": props.error}
            for qargs in candidates if (props := properties.get(qargs)) is not None
        ]
    identity = {
        **{key: value for key, value in snapshot.items() if key != "pending_jobs"},
        "pair": list(pair), "timings_and_errors": timing,
    }
    return {**identity, "pending_jobs": snapshot["pending_jobs"], "sha256": manifest_digest(identity)}


def _check_measurement(circuit: QuantumCircuit, pair: tuple[int, int], name: str, target) -> None:
    """Verify actual native operands and measurement order on a two-wire slice."""
    reduced = QuantumCircuit(2, global_phase=circuit.global_phase)
    wire_lookup = {physical: logical for logical, physical in enumerate(pair)}
    measurements = []
    if circuit.num_clbits != 2 or [register.name for register in circuit.cregs] != ["c"]:
        raise CampaignError("The Bell circuit must have exactly the c0/c1 readout register.")
    for item in circuit.data:
        gate = item.operation.name
        if gate == "barrier":
            continue
        physical = tuple(circuit.find_bit(qubit).index for qubit in item.qubits)
        if any(index not in wire_lookup for index in physical) or not target.instruction_supported(
            operation_name=gate, qargs=physical,
        ):
            raise CampaignError("The Bell preparation uses unexpected physical operands or instructions.")
        logical = [wire_lookup[index] for index in physical]
        if gate == "measure":
            measurements.append((circuit.find_bit(item.clbits[0]).index, logical[0]))
        else:
            if item.clbits or any(q in logical for _, q in measurements):
                raise CampaignError("A nonterminal or classical-controlled Bell operation was found.")
            reduced.append(item.operation, logical)
    if sorted(measurements) != [(0, 0), (1, 1)]:
        raise CampaignError("The Bell classical-bit mapping differs from the approved layout.")
    expected = [EXPECTED[name][bits] for bits in OUTCOMES]
    if not np.allclose(Statevector.from_instruction(reduced).probabilities(), expected, atol=1e-12, rtol=0):
        raise CampaignError("The compiled Bell distribution differs from its analytic reference.")


def _prepare(backend, pair: tuple[int, int], target: dict) -> dict:
    from qiskit_ibm_runtime.executor_sampler import Sampler
    from qiskit_ibm_runtime.executor_sampler.prepare import prepare
    from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

    requested = {
        "default_shots": SHOTS, "execution": {"rep_delay": target["rep_delay_s"]},
        "dynamical_decoupling": {"enable": False},
        "twirling": {"enable_gates": False, "enable_measure": False},
    }
    sampler = Sampler(mode=backend, options=requested)
    manager = generate_preset_pass_manager(
        optimization_level=OPTIMIZATION_LEVEL, target=backend.target, initial_layout=list(pair),
        seed_transpiler=TRANSPILER_SEED,
    )
    pub_manifest, circuits = {}, []
    for name, logical in _circuits().items():
        logical.add_register(ClassicalRegister(2, "c"))
        logical.measure([0, 1], [0, 1])
        isa = manager.run(logical)
        if isa.layout.initial_index_layout(filter_ancillas=True) != list(pair) or isa.layout.final_index_layout() != list(pair):
            raise CampaignError("The compiler did not preserve the selected Bell layout.")
        _check_measurement(isa, pair, name, backend.target)
        circuits.append(isa)
        pub_manifest[name] = {
            "logical_sha256": circuit_fingerprint(logical), "isa_sha256": circuit_fingerprint(isa),
            "initial_layout": list(pair), "final_layout": list(pair), "shots": SHOTS, "bit_order": BIT_ORDER,
        }
    program, options = prepare(circuits, sampler.options, SHOTS, add_tags=False, backend=backend)
    # Match the pinned Sampler -> Executor encoding without calling either run() method.
    program._semantic_role = "sampler_v2"
    if program.shots != SHOTS or len(program.items) != 3 or any(item.size() != 1 for item in program.items):
        raise CampaignError("The prepared Bell program is not three 256-shot configurations.")
    for (name, pub), item in zip(pub_manifest.items(), program.items, strict=True):
        _check_measurement(item.circuit, pair, name, backend.target)
        duration = float(item.circuit.estimate_duration(backend.target, unit="s"))
        if not _number(duration, 0) or duration == 0:
            raise CampaignError("A compiled measurement duration is unavailable.")
        pub["prepared_sha256"] = circuit_fingerprint(item.circuit)
        pub["duration_s"] = duration
    params = QUANTUM_PROGRAM_PARAMS_CONVERTERS["v2.0"].encoder(program, options).model_dump(mode="json")
    nominal = 2 + SHOTS * sum(pub["duration_s"] + target["rep_delay_s"] for pub in pub_manifest.values())
    sensitivity = 6 + SHOTS * sum(pub["duration_s"] + target["rep_delay_range_s"][1] for pub in pub_manifest.values())
    if ru_units(str(sensitivity / 60)) > STAGE_LIMITS["bell"]:
        raise CampaignError("The Bell pilot exceeds its modeled stage reservation.")
    payload = {"program_id": "executor", "backend": backend.name, "params": params,
               "log_level": options.environment.log_level}
    if (calibration := target["calibration_id"]) is not None:
        if not isinstance(calibration, str) or not ID_PATTERN.fullmatch(calibration):
            raise CampaignError("The target returned an unsupported calibration ID.")
        payload["calibration_id"] = calibration
    return {
        "compiler": {"level": OPTIMIZATION_LEVEL, "seed": TRANSPILER_SEED, "fingerprint_format": "OpenQASM 3"},
        "runtime_version": "0.51.0", "mode": "job", "observable_roles": {"bell_z": "ZZ", "bell_x": "XX", "x_q0_z": "control"},
        "pubs": pub_manifest, "pub_order": list(pub_manifest), "expanded_executions": 768,
        "requested_options": requested, "finalized_options": sampler.finalize_options().model_dump(mode="json"),
        "pricing": {"nominal_seconds": nominal, "sensitivity_seconds": sensitivity,
                    "nominal_subjobs": 1, "sensitivity_subjobs": 3, "overhead_per_subjob_s": 2,
                    "note": "Planning scenarios use target durations and repetition delays. Actual billed RUs may differ."},
        "payload": payload,
    }


def plan_bell(backends, crn: str | None = None, *, now: datetime | None = None) -> dict:
    """Select a calibrated pair and prepare the Bell job locally. No job is submitted."""
    if version("qiskit-ibm-runtime") != "0.51.0":
        raise CampaignError("Use the pinned Runtime 0.51.0 environment.")
    preview = crn is None
    binding = None if preview else instance_fingerprint(crn)
    now = now or datetime.now(UTC)
    ranked = []
    for backend in backends:
        if not preview:
            if getattr(backend, "is_mock", None) is not False or getattr(backend, "_instance", None) != crn:
                continue
            backend.refresh()   # Authenticated, read-only target refresh.
        try:
            snapshot = _backend_snapshot(backend, now, preview)
        except CampaignError:
            continue
        for score, pair in _edges(backend.target):
            ranked.append((score, snapshot["pending_jobs"], backend.name, pair, backend, snapshot))
    for score, _queue, _name, pair, backend, snapshot in sorted(ranked, key=lambda x: x[:4]):
        try:
            target = _target_metadata(backend, pair, snapshot)
            compiled = _prepare(backend, pair, target)
        except (CampaignError, QiskitError):
            continue
        return {
            "manifest_version": 1, "scope": "snapshot_preview" if preview else "open_plan_candidate",
            "stage": "bell", "experiment": "bell_phi_plus", "instance_fingerprint": binding,
            "prepared_at": now.isoformat(), "target": target, "selection_score": score,
            "reserve_micro_ru": STAGE_LIMITS["bell"], **compiled,
        }
    raise CampaignError("No calibrated Bell pair yielded a supported, priceable circuit.")


def verified_binding(backend, crn: str, plan: dict, now: datetime) -> dict:
    """Build a fresh binding after the read-only Open instance check."""
    from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

    if (getattr(backend, "is_mock", None) is not False or getattr(backend, "_instance", None) != crn
            or backend.name != plan["target"]["backend"]):
        raise CampaignError("The current backend is not bound to the approved Open instance.")
    backend.refresh()
    pair = tuple(plan["target"]["pair"])
    metadata = _target_metadata(backend, pair, _backend_snapshot(backend, now, False))
    if metadata["sha256"] != plan["target"]["sha256"]:
        raise CampaignError("The target calibration or timing changed. Prepare a new manifest.")
    compiled = _prepare(backend, pair, metadata)
    for field in ("pubs", "compiler", "pricing", "requested_options", "finalized_options", "expanded_executions"):
        if compiled[field] != plan[field]:
            raise CampaignError("The fresh compilation differs from the priced workload.")
    # QPY layout serialization can vary across equivalent compilations. Compare
    # decoded circuit identities and every other wire input instead of QPY bytes.
    stored = plan["payload"]
    fresh = compiled["payload"]
    stored_params = stored["params"]
    fresh_params = fresh["params"]
    stored_program = stored_params["quantum_program"]
    fresh_program = fresh_params["quantum_program"]
    if ({k: v for k, v in stored.items() if k != "params"} != {k: v for k, v in fresh.items() if k != "params"}
            or stored_params["options"] != fresh_params["options"]
            or {k: v for k, v in stored_program.items() if k != "circuits"}
            != {k: v for k, v in fresh_program.items() if k != "circuits"}):
        raise CampaignError("The stored Executor settings differ from the fresh compilation.")
    codec = QUANTUM_PROGRAM_PARAMS_CONVERTERS["v2.0"]
    program, _ = codec.decoder(codec.model.model_validate(stored_params))
    actual = [circuit_fingerprint(item.circuit) for item in program.items]
    if actual != [plan["pubs"][name]["prepared_sha256"] for name in plan["pub_order"]]:
        raise CampaignError("The stored Executor circuits differ from the priced workload.")
    return {
        "plan": "open", "operational": True, "instance_fingerprint": instance_fingerprint(crn),
        "backend": backend.name, "target_sha256": metadata["sha256"], "checked_at": now.isoformat(),
        "manifest_sha256": manifest_digest(plan),
    }


def _bell_result(plan: dict, job, read_job) -> dict | None:
    from qiskit_ibm_runtime.exceptions import IBMError, RuntimeJobFailureError

    state = read_job(job.status)
    if state not in ("DONE", "ERROR", "CANCELLED"):
        return None
    result = {
        "source": "physical_qpu", "manifest_sha256": manifest_digest(plan),
        "backend": plan["target"]["backend"], "calibration_utc": plan["target"]["calibration_utc"],
        "bit_order": BIT_ORDER, "measurements": {}, "terminal_state": state,
    }
    try:
        created = read_job(lambda: job.creation_date)
        if isinstance(created, datetime) and created.utcoffset() is not None:
            result["job_created_utc"] = created.astimezone(UTC).isoformat()
    except CampaignError:
        raise
    except (IBMError, OSError, ValueError):
        pass
    if state != "DONE":
        return {**result, "outcome": "job_failed"}
    try:
        returned = read_job(job.result)
    except CampaignError:
        raise
    except (IBMError, RuntimeJobFailureError, OSError):
        return {**result, "outcome": "unavailable"}
    except (TypeError, ValueError, KeyError):
        return {**result, "outcome": "malformed"}
    try:
        pubs = list(returned)
    except TypeError:
        return {**result, "outcome": "malformed"}
    if len(pubs) != len(plan["pub_order"]):
        return {**result, "outcome": "malformed"}
    measurements = result["measurements"]
    for name, pub in zip(plan["pub_order"], pubs, strict=True):
        bits = getattr(getattr(pub, "data", None), "c", None)
        if getattr(bits, "num_bits", None) != 2 or getattr(bits, "num_shots", None) != SHOTS:
            continue
        try:
            counts = bits.get_counts()
        except (AttributeError, TypeError, ValueError):
            continue
        if (not isinstance(counts, dict) or set(counts) - set(OUTCOMES)
                or any(type(count) is not int or count < 0 for count in counts.values())
                or sum(counts.values()) != SHOTS):
            continue
        measurements[name] = {"shots": SHOTS, "counts": {bits: counts.get(bits, 0) for bits in OUTCOMES}}
    if len(measurements) != len(plan["pub_order"]):
        return {**result, "outcome": "malformed"}
    summary = _summarize_counts(measurements)
    outcome = "control_passed" if summary["control_01_fraction"] > 0.5 else "control_failed"
    return {**result, "summary": summary, "outcome": outcome,
            "confidence_scope": "per_state_under_trusted_measurements_and_independent_shots"}


def scoped_runtime_client(service, crn: str, *, expected=None):
    """Return the pinned SDK client only while the service is bound to this instance."""
    client = service._active_api_client
    if client._instance != crn or service.active_instance() != crn or service._active_api_client is not client:
        raise CampaignError("The SDK read requires the bound Open instance.")
    if expected is not None and client is not expected:
        raise CampaignError("The bound SDK client changed during recovery or diagnosis.")
    return client


def _read_scoped_job(service, client, crn: str, job_id: str):
    from qiskit_ibm_runtime.api.exceptions import RequestsApiError

    # Runtime 0.51 service.job() falls back to other instances after a 404.
    if not isinstance(job_id, str) or not ID_PATTERN.fullmatch(job_id):
        raise CampaignError("A saved job ID has an invalid format. Keep the reservation open.")
    scoped_runtime_client(service, crn, expected=client)
    try:
        # Keep the scoped SDK transport, but compare the original wire JSON.
        # job_get() applies RuntimeDecoder, which rewrites Executor params.
        endpoint = client._api.program_job(job_id)
        raw = client._session.get(endpoint.get_url("self"), headers={"Accept": "application/json"}).json()
    except RequestsApiError as error:
        status = "not_found" if error.status_code == 404 else "request_failed"
        return status, None, None
    except Exception:
        return "request_failed", None, None
    finally:
        scoped_runtime_client(service, crn, expected=client)
    if not isinstance(raw, dict) or raw.get("id") != job_id or raw.get("instance", crn) != crn:
        return "identity_mismatch", None, None
    try:
        return "returned", service._decode_job(raw), raw.get("params")
    except Exception:
        return "request_failed", None, None
    finally:
        scoped_runtime_client(service, crn, expected=client)


def compare_executor_params(expected, returned) -> str:
    """Allow equivalent QPY serialization while checking the complete wire settings."""
    try:
        if isinstance(returned, dict) and canonical_json(expected) == canonical_json(returned):
            return "exact"
        if not all(isinstance(p, dict) and isinstance(p.get("schema_version"), str) for p in (expected, returned)):
            return "unavailable"
        if expected["schema_version"] != returned["schema_version"]:
            return "different"
        if expected["schema_version"] != "v2.0":
            return "unavailable"
        records = []
        for params in (expected, returned):
            settings = dict(params)
            program = settings["quantum_program"] = dict(params["quantum_program"])
            circuits = program["circuits"] = dict(program["circuits"])
            encoded = circuits.pop("b64_data")
            if circuits.get("num_programs") != 3 or not isinstance(encoded, str) or len(encoded) > 524_288:
                return "unavailable"
            inflater = zlib.decompressobj()
            raw = inflater.decompress(base64.b64decode(encoded, validate=True), 2_097_153)
            if not inflater.eof or inflater.unused_data or len(raw) > 2_097_152:
                return "unavailable"
            records.append(canonical_json(settings))
        if records[0] != records[1]:
            return "different"

        from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

        codec = QUANTUM_PROGRAM_PARAMS_CONVERTERS["v2.0"]
        decoded = []
        for params in (expected, returned):
            program, _ = codec.decoder(codec.model.model_validate(params))
            circuits = []
            for item in program.items:
                circuit = item.circuit
                layout = circuit.layout
                permutation = None if layout is None else (
                    layout.initial_index_layout(), layout.final_index_layout(),
                )
                circuits.append((circuit_fingerprint(circuit), permutation))
            decoded.append(circuits)
        if decoded[0] == decoded[1] and len(decoded[0]) == 3:
            return "circuit_equivalent"
    except (ImportError, KeyError, TypeError, ValueError, RecursionError, QiskitError, OSError, zlib.error):
        return "unavailable"
    return "different"


def _listed_jobs(ledger, service, client, crn, digest, tag):
    from qiskit_ibm_runtime.api.exceptions import RequestsApiError

    code = None

    def read_page(paging):
        nonlocal code
        scoped_runtime_client(service, crn, expected=client)
        try:
            return client.jobs_get(limit=2, skip=paging["offset"], job_tags=[tag], include_mocks=False), {}
        except Exception as error:
            code = error.status_code if isinstance(error, RequestsApiError) else None
            return None, {}
        finally:
            scoped_runtime_client(service, crn, expected=client)

    rows, coverage = collect_listing(read_page, crn, page_size=2, page_limit=_RECOVERY_PAGE_LIMIT, stop_after=2)
    ids = {row["id"] for row in rows}
    for job_id in sorted(ids):
        ledger.observe_candidate(digest, job_id, "tag_listing")
    ledger.record_recovery_listing(digest, "failed" if coverage == "request_failed" else coverage, code)
    return ids, coverage


def _job_binding_matches(job, client, crn, job_id):
    return job.job_id() == job_id and job.instance == crn and job._api_client is client


def recover_bell(
    ledger, plan: dict, service, crn: str, dashboard_confirmed_ru=None, *,
    as_displayed=False, support_candidate_id=None,
) -> str:
    """Lookup an existing workload after a new verified-instance check. No submission path."""
    from qiskit_ibm_runtime import RuntimeJobV2

    digest = manifest_digest(plan)
    attempt = ledger.attempt(digest)
    if instance_fingerprint(crn) != attempt["instance"] or service.active_instance() != crn:
        raise CampaignError("Recovery requires the exact Open instance from the private ledger.")
    if attempt["disposition"] == "not_admitted":
        raise CampaignError("This attempt was closed with independently confirmed nonadmission evidence.")
    client = scoped_runtime_client(service, crn)
    direct_ids = {item["job_id"] for item in attempt["candidates"]}
    if attempt["job_id"]:
        direct_ids.add(attempt["job_id"])
    if support_candidate_id is not None:
        if not isinstance(support_candidate_id, str) or not ID_PATTERN.fullmatch(support_candidate_id):
            raise CampaignError("Supply one valid private job ID identified by IBM support.")
        ledger.observe_candidate(digest, support_candidate_id, "ibm_support")
        direct_ids.add(support_candidate_id)
    def read_candidate(job_id):
        status, job, params = _read_scoped_job(service, client, crn, job_id)
        if status != "returned":
            ledger.observe_candidate(digest, job_id, f"direct_{status}")
        return status, job, params

    direct = {job_id: read_candidate(job_id) for job_id in sorted(direct_ids)}
    listed_ids, listing = _listed_jobs(ledger, service, client, crn, digest, attempt["tag"])
    if listing == "limit_reached":
        raise CampaignError("Multiple jobs or the listing limit prevent unique recovery. Keep the reservation open.")
    for job_id in sorted(listed_ids):
        if job_id not in direct:
            direct[job_id] = read_candidate(job_id)
        elif direct[job_id][0] == "not_found":
            ledger.observe_candidate(digest, job_id, "direct_404_listing_conflict")
            direct[job_id] = read_candidate(job_id)
    jobs = {job_id: (job, params) for job_id, (status, job, params) in direct.items() if status == "returned"}
    coverage_complete = listing == "complete" and all(
        status == "returned" for status, _, _ in direct.values()
    )
    if not jobs:
        if not coverage_complete:
            raise CampaignError("IBM did not return a usable recovery listing or direct match. Keep the reservation open.")
        raise CampaignError("No matching job is visible on the bound instance. Keep the reservation open.")
    verified = {}
    for job_id, (job, params) in jobs.items():
        try:
            # RuntimeJobV2.backend() may poll or rediscover a missing backend.
            backend = job._backend if isinstance(job, RuntimeJobV2) else job.backend()
            if not _job_binding_matches(job, client, crn, job_id):
                conflict = "identity_or_instance_mismatch"
            elif (not isinstance(job.tags, list) or not isinstance(job.primitive_id, str)
                  or not isinstance(getattr(backend, "name", None), str)):
                conflict = "verification_unavailable"
            elif attempt["tag"] not in job.tags:
                conflict = "tag_mismatch"
            elif job.primitive_id != "executor" or backend.name != attempt["backend"]:
                conflict = "target_or_primitive"
            elif not isinstance(params, dict):
                conflict = "verification_unavailable"
            else:
                comparison = compare_executor_params(plan["payload"]["params"], params)
                if comparison in ("exact", "circuit_equivalent"):
                    verified[job_id] = job
                    continue
                conflict = "payload_mismatch" if comparison == "different" else "verification_unavailable"
        except Exception:
            conflict = "verification_unavailable"
        if conflict not in ("target_or_primitive", "payload_mismatch"):
            coverage_complete = False
        ledger.observe_candidate(digest, job_id, conflict)
    if len(verified) != 1:
        raise CampaignError("No unique workload passed the instance, tag, target, primitive and payload checks.")
    job_id, job = next(iter(verified.items()))
    if listing == "complete" and job_id not in listed_ids:
        # The tag listing omitted a verified job, so it cannot establish unique coverage.
        ledger.record_recovery_listing(digest, "candidate_not_listed")
        coverage_complete = False
    def verify_scope():
        scoped_runtime_client(service, crn, expected=client)
        if not _job_binding_matches(job, client, crn, job_id):
            raise CampaignError("The verified job binding changed during recovery.")

    def read_job(operation):
        verify_scope()
        try:
            return operation()
        finally:
            verify_scope()

    verify_scope()
    ledger.bind_verified_job(digest, job_id)
    if attempt["result"] is None:
        result = _bell_result(plan, job, read_job)
        if result is None:
            return "waiting_for_terminal_result" if coverage_complete else "waiting_for_terminal_result_incomplete"
        ledger.save_result(digest, job_id, result)
    if dashboard_confirmed_ru is None:
        return "result_saved_usage_pending" if coverage_complete else "result_saved_listing_incomplete"
    if not coverage_complete:
        raise CampaignError("Recovery coverage is incomplete. Keep the reservation open and defer billing reconciliation.")
    metrics = read_job(job.metrics)
    ledger.settle(digest, job_id, metrics, dashboard_confirmed_ru, as_displayed=as_displayed, reviewed_ids=direct.keys())
    return "reconciled"
