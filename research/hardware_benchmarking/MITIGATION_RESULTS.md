# Offline GHZ3 mitigation comparison

## Run and validate

Activate the Python 3.12 environment with the pinned optional Runtime requirements. Run from the repository root.

```bash
python -m pip install -r requirements-runtime.txt
python -m pip check
python -m unittest -v tests.research_mitigation_smoke
python -m scripts.run_mitigation_experiment
python -m scripts.run_mitigation_experiment --validate artifacts/hardware-benchmarking/ghz3-mitigation-v1.json
```

The command runs the client-side Estimator against the bundled FakeManilaV2 calibration snapshot. Tests block IBM service construction and socket connections. Validation checks record structure, finalized options, expanded work, nonfinite markers and recomputed summaries. The generated record has timestamps and simulator timing metadata that can vary with the machine.

## Frozen comparison

The input is the GHZ+ preparation with H on q0 and CX along q0 → q1 → q2, compiled once at level 1 with seed 2026. The initial and final physical layout is `[4, 3, 2]`. Logical observables `XXX` and `IZZ` map to `XXXII` and `ZZIII` in that order. Both analytic expectations are 1, and the ISA statevector check agreed at absolute tolerance `1e-12`. The record includes OpenQASM 3 circuit fingerprints and the snapshot timestamp.

Four blocks alternate forward and reverse arm order. The simulator seed is 2026 + 100 × block index + arm index in the documented code order. Each primary arm requests 1,024 shots per observable setting. Both twirling controls use eight randomizations of 128 shots each, with TREX adding eight readout-learning randomizations. The two raw cost controls match TREX or ZNE by expanded execution count. Cost matching covers the number of shot executions. Folded circuits and readout-learning circuits can have different durations. Dynamical decoupling and PEC are disabled throughout.

The execution count comes from the actual local job input as shots per binding times the expanded bindings across all Executor items. Each run keeps requested options, finalized options, returned primitive and PUB metadata, per-item execution counts and elapsed local wall time. The nominal seconds field applies the existing one-sub-job scenario model in the [usage protocol](EXPERIMENT_PROTOCOL.md#future-hardware-stages).

## Observed results

Values are the mean estimate across four simulated blocks, followed by the SEM across those blocks. The ideal expectation for each entry is 1. The explicit SEM is descriptive and uses four simulator replicates.

- **Raw, 2,048 executions per block.** XXX 0.7153 ± 0.0194, IZZ 0.9360 ± 0.0068.
- **Measurement twirling, 2,048.** XXX 0.7280 ± 0.0131, IZZ 0.9336 ± 0.0021.
- **TREX, 3,072.** XXX 0.9686 ± 0.0076, IZZ 0.9966 ± 0.0058. The readout-learning item accounts for 1,024 executions.
- **Gate twirling, 2,048.** XXX 0.7383 ± 0.0162, IZZ 0.9287 ± 0.0062.
- **ZNE, 6,144.** XXX 0.7247 ± 0.0123, IZZ 0.9330 ± 0.0028.
- **Raw at TREX's execution count, 3,072.** XXX 0.7282 ± 0.0088, IZZ 0.9284 ± 0.0040.
- **Raw at ZNE's execution count, 6,144.** XXX 0.7308 ± 0.0066, IZZ 0.9258 ± 0.0021.

The complete simulation used **98,304 expanded executions** across 28 local jobs. TREX reduced mean absolute error on both observables compared with measurement twirling alone and cost-matched raw. The mean within-block absolute-error changes against cost-matched raw were −0.2404 for XXX and −0.0617 for IZZ, with SEM 0.0159 and 0.0059. These calculations retain out-of-range mitigated estimates. The local Estimator result returns uncertainty summaries and calibration metadata fields. It does not expose each learned attenuation coefficient. Error differences between separate arms cannot determine those coefficients.

ZNE was mixed at the same execution count. Its mean absolute error was 0.0061 higher for XXX and 0.0072 lower for IZZ, with SEM 0.0174 and 0.0032. The two twirling-only arms had small, mixed changes relative to raw. These observations apply to one frozen simulator snapshot, with no observation of calibration drift.

## ZNE diagnostics

The three-folding factors are 1, 3 and 5, with 2, 6 and 10 CX operations in the respective Executor templates. The Estimator uses a linear fit. The record preserves per-factor estimates, both SDK uncertainty fields per factor, and the fitted values and uncertainties at 0, 1, 3 and 5. It includes a two-lowest-factor intercept and the maximum residual of the three-factor fit. A nonfinite SDK value is written as JSON null with its field, index and original nonfinite value. A missing estimate, fit value, or uncertainty sets an incomplete diagnostic for that observable. When both zero-noise estimates are finite, validation checks that the reported estimate and the fitted value agree within absolute tolerance `1e-12`.

In the first block the per-factor XXX estimates were 0.6777, 0.6406 and 0.6016. Its fitted zero-noise estimate was 0.6971, with a two-lowest-factor intercept of 0.6963. For IZZ the raw points were 0.9336, 0.9277 and 0.9199, and the fitted intercept was 0.9373. All observed fit uncertainty fields were finite. The SDK's per-factor ensemble fields describe its shot-noise estimate. The extrapolation uncertainty fields depend on the fitted model. The pinned simulator reuses its Aer seed across Executor items within a job. Treat the four-block variation as the empirical spread for comparing arms, and avoid independent-factor inference from the fit metadata. [Pinned local Executor source](https://github.com/Qiskit/qiskit-ibm-runtime/blob/0.51.0/qiskit_ibm_runtime/fake_provider/executor/run_quantum_program.py) · [Zero-noise extrapolation](https://arxiv.org/abs/1612.02058)

## Validation

- **Passed** in a fresh optional CPython 3.12.15 environment on Ubuntu x86-64 with Qiskit 2.6.1, Aer 0.18.2 and Runtime 0.51.0. `pip check` passed. The offline Research Runtime workflow steps passed locally, including 46 focused tests, Bell JSON and manifest checks, all 324 GHZ compilation replays, PNG decoding, and the new mitigation CLI. Five of the 46 tests exercise the mitigation comparison.
- **Passed** a separate mitigation process with a different Python hash seed. Circuit fingerprints, requested and finalized options, expanded execution counts, estimates, diagnostics and summaries matched. Local timing fields and simulator performance metadata can vary between executions.
- **Passed** the all-profile classroom validation in the reused pinned classroom environment with 263 tests and 13 fresh-kernel notebooks. Bash smoke, Ruff and pre-commit passed.
- The GitHub Research Runtime check at the existing remote commit `27834fe` passed. The added workflow step has local execution evidence. Remote execution for the working-tree changes and physical QPU behavior remain untested.
