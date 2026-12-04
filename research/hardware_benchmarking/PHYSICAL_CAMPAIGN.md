# Staged physical research campaign

## Read-only planning

The owner previously verified read-only access to the explicit Open instance. The latest observed authentication confirmed backend visibility. It did not refresh billing quota. Use the pinned Runtime 0.51.0 environment and the same hidden-prompt authentication procedure for current planning.

```bash
source artifacts/venv-research-runtime/bin/activate
unset QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE
python -m scripts.plan_physical_campaign --discover
```

The planner queries the exact Open instance, refreshes visible physical targets, and ranks usable native pairs by the sum of entangling-gate and readout errors, with queue depth as a tie-breaker. This score ranks candidates for the Bell workload. It does not predict a fidelity. The planner requires active status, usable timing and a timezone-aware calibration no more than 48 hours old. It verifies the logical distribution against the compiled measurement wires on the chosen pair, using a two-wire statevector slice so a wide physical backend remains tractable.

The private directory defaults to `~/.local/state/qiskit-hardware-research` and must have mode 0700. The planner writes owner-only, content-addressed files for the Bell manifest and its approval proposal. It prints their digest filenames and pricing but leaves both files private. The manifest includes the calibration and timing identity, layout, circuit SHA-256 values, observable roles, pinned compiler settings, requested and finalized options, shots and exact encoded Executor payload. Running `--preview` instead uses a bundled fake target and emits a manifest that the approval code rejects.

The current pilot is three settings in one job. Bell Z, Bell X and the X-on-q0 control each use 256 shots, for 768 expanded executions. Price the actual compiled measurement durations and default repetition delay. The nominal illustration assumes one sub-job, and the sensitivity illustration uses three sub-jobs and the top of the supported delay range. Both use approximately two seconds of overhead per sub-job. The private budget holds the full 15-second stage allocation for the pilot. The estimates are planning evidence. IBM determines service partitioning and actual billed usage. [Workload estimation](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/estimate-job-run-time)

## Proposed campaign and approval scope

Plan against at most 10 regular RUs, subject to a fresh owner-observed quota check. For standard QPU work the time illustrations use one RU per minute. The ledger reserves and reconciles billed RUs in integer millionths. [Open Plan details](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-platform/plans-overview) · [IBM RU fields](https://quantum.cloud.ibm.com/docs/en/guides/migrate-to-resource-units)

- **Bell pilot** holds 0.25 RU (15 seconds). Price and approve this exact three-setting manifest first. Recover it, validate the readout control and reconcile final usage before further work.
- **GHZ characterization** may use 1.25 RUs (75 seconds). Use widths 2, 3 and 5 at 1,024 shots per basis, or 6,144 base executions. Price asymmetry, phase and mixture controls separately. Use one target and retain the per-state interval interpretation. The 324-circuit sweep remains an offline compiler comparison.
- **GHZ3 mitigation** may use 3.00 RUs (180 seconds). Price a complete seven-arm block, including matched raw controls. Expand to the four-block design of 98,304 offline executions only after the physical inputs and usage are reconciled. Preserve per-factor ZNE diagnostics and separate execution matching from duration matching.
- **Four-site Ising** may use 2.50 RUs (150 seconds). Price raw and TREX evaluation of the accepted zero, optimized and perturbed parameter points. The corresponding four-block offline workload totals 53,248 executions. Report ideal variational gap separately from physical estimation shift.
- **Predeclared replication** may use 2.50 RUs (150 seconds). Prioritize independent mitigation blocks and Ising precision. Price any calibration-window or second-target comparison before adding it to approval.
- **Temporary reserve** holds 0.50 RU (30 seconds). Keep it until prior billed usage and reservations are reconciled. Any release of reserve needs a revised explicit authorization and fresh quota.

The base designs total 158,464 executions. The earlier 38-job illustrations give 131.4624 seconds nominal and 247.0784 seconds under the sensitivity assumptions. Those estimates motivate timing checks. They give no allowance to dispatch the unpriced stages. The current private proposal contains the Bell manifest only. Later approvals may bind multiple exact workload digests and stage dependencies once each target-specific workload is defined.

## Execution boundary and recovery

The CLI supports planning only. The dispatch and recovery functions have local wire and mock validation. The live IBM POST, returned payload format, and billed-usage reconciliation remain untested. Wire those functions into an operator execution command only after focused review of the priced pilot and explicit approval of its manifest and proposal digests.

Before dispatch, repeat the explicit Open binding check and require a fresh target and quota observation for that instance within five minutes. Recompile on the refreshed calibration, compare prepared circuit identities, settings and timing to the priced manifest, and require sufficient confirmed regular quota with zero outstanding external workloads. If the device or compiled workload differs, price a replacement and obtain fresh approval.

The SQLite ledger uses an exclusive transaction and a unique manifest key to write a reservation and correlation tag before the single job POST. The transport uses a direct TLS connection to the versioned IBM endpoint with an explicit temporary bearer token and instance CRN. It follows neither retries nor redirects. The returned ID is persisted before any status or result reads. A tag supports lookup and is not a server-side idempotency key. [Job REST contract](https://quantum.cloud.ibm.com/docs/en/api/qiskit-runtime-rest/tags/jobs)

After a dropped acknowledgement or process interruption, use exactly one matching existing job by tag, explicit instance and target. Match the approved parameters before decoding. If there is zero or more than one match, keep the reservation and stop until the workload is unambiguously reconciled. Polling is read-only. Bell postprocessing records malformed output and failed controls separately and preserves valid counts even when the asymmetry test fails. Public scientific summaries omit the private job ID.

Release the reservation only after the job is terminal, its outcome is persisted, billing status is complete in RUs, and the matched dashboard charge confirms it. A pending zero retains the reservation. An overrun or failed critical control stops further execution. Record the actual billed amount even if it exceeds the planning ceiling. Keep the ledger outside the checkout. [IBM usage migration](https://quantum.cloud.ibm.com/docs/en/guides/migrate-to-resource-units)

## Local checkpoint evidence

The existing pinned Runtime environment passed dependency verification. The focused authentication, planner, transport and ledger suite passed 23 tests. A socket-pair test observed one client POST for each of a redirect, server error and lost acknowledgement. Recovery, unique durable reservations, stale bindings, payload mutation and pending usage were exercised with mocks. These checks establish client behavior. IBM job admission and recovery from an actual acknowledged request still need evidence.

The bundled FakeManilaV2 preview contained 768 executions and priced at 2.1963 seconds nominal and 6.3883 seconds in the sensitivity scenario. Those are fake-target estimates, with no current physical target or quota claim. The Research Runtime workflow commands passed 70 tests locally, including all 324 GHZ compiler replays. The classroom validator passed 278 tests and 13 fresh-kernel notebooks. Bash smoke, Ruff and the configured hooks passed. The owner-operated read-only authentication described in the acceptance record is a separate observation.
