# Bell and GHZ review checkpoint

The archive manifest identifies the exact source revision and payload checksums. The archive contains the offline research source, tests, environment pins and reproducibility instructions. Both the ideal and calibration-snapshot runs use local computation. The fake target and its calibration timestamp describe a bundled simulation input.

## Suggested verification sequence

1. Install the classroom requirements in a clean Python 3.12 environment. Run the Bell and GHZ tests and reproduce their ideal JSON records.
2. In a separate Python 3.12 environment, install the optional Runtime requirements, run pip check and execute the research Runtime smoke tests. Reproduce the fake Bell and GHZ records and the GHZ plot using the commands in the [research README](README.md).
3. Inspect the [Bell reconciliation](BELL_RECONCILIATION.md) and [GHZ evidence](GHZ_RESULTS.md). Exercise an altered Bell circuit fingerprint against a retained manifest, a malformed JSON input, and the GHZ readout and observable-order controls.
4. Replay compilation of all nine measurement circuits at each combination of width, level and seed. The expected sweep has 324 circuits. Compare the actual classical-order statevector probabilities to the analytic distributions and compare the reconstructed fingerprints, layouts and resources to the saved record. In the predeclared primary comparison, compare raw counts and derived limits to the documented values. The limits are per state and depend on the stated measurement assumptions.
5. Record exact commands, Python and package versions, and observed outcomes. Identify mathematical checks, source inspection, and actual Qiskit execution separately.

## Independent review of the frozen Bell and GHZ candidate

The supplied review inspected `hardware-benchmarking-review-56ba24db433c.zip` from `56ba24db433c92f34652ec6270db9c9c792d142d`, SHA-256 `55e407b4a651938dfbc3174ddc9b03edfb0323fa348019f0fff3b89cc5ccdccf`. It verified all 28 payload entries, extraction integrity and Python syntax. The archive was accessible and complete. The review proposed corrections without changing files.

The reviewer executed ten authentication mock tests, seven malformed-JSON checks, synthetic manifest checks and 300 independent numerical projector and fidelity checks. Its Python 3.13.5 execution environment lacked the pinned Qiskit stack. The SDK imports were blocked by those missing dependencies. The earlier successful notebook suite and 324-circuit SDK sweep are local execution evidence. The legacy notebook safeguards remain outside the independent archive review.

- **P2-01 implemented.** Bell manifest version 2 compares the deterministic Sampler resources as well as input metadata. Changes to depth, two-qubit count or duration now fail the version 2 comparison. Legacy version 1 manifests retain their original scope. Bell result schema stays at version 2.
- **P2-02 implemented.** The optional GHZ compilation replay reconstructs all circuits in the pinned environment. It compares the target, settings, fingerprints, layouts, depth, gate counts and estimated durations. Sampling stays outside the replay.
- **P2-03 implemented.** Generation and replay evaluate the full premeasurement statevector for every compiled circuit. Actual terminal measurement operations identify the classical-to-physical mapping. Every full classical probability vector must match the corresponding analytic distribution within absolute tolerance `1e-12`. Every non-directive instruction must be supported on its compiled target operands.
- **P2-04 implemented.** The separate [Research Runtime workflow](../../.github/workflows/research-runtime.yml) installs the pinned optional environment, runs its tests, validates the demo, replays the compiler sweep and checks the plot. Use its successful GitHub Actions run at the exact candidate head before proposing publication.
- **P3-01 addressed by an execution receipt.** An extracted run records its archive SHA-256, source commit, manifest SHA-256, environment, commands and emitted artifact hashes in a separate receipt. The extracted JSON retains the absence of Git metadata.
- **P3-02 scoped to future physical evidence.** The majority and sign checks serve the pinned offline regression. Future physical data must retain unfavorable observations, with distinct statuses for malformed data, failed controls and inconclusive inference.

## Physical execution remains a separate milestone

The research package defaults to credential-free execution. Use the [manual authentication procedure](AUTHENTICATION.md) from an owner-controlled terminal with explicit, privately entered credentials only when checking authenticated reachability. Authentication and dashboard capacity have different acceptance criteria. The owner checks current Open Plan quota in the dashboard immediately before any later, separately authorized execution. Discover backend availability at the time of that check. Account and workload identifiers belong in private operator records.

The proposed physical pilot remains Sampler-only with 768 executions. The campaign allocation is 360 seconds, with a 240-second reserve conditional on a full 600-second standard allocation at execution time. The [usage model](EXPERIMENT_PROTOCOL.md#future-hardware-stages) documents target-specific repricing and the remaining authorization, transport, deduplication and usage-reconciliation gates.
