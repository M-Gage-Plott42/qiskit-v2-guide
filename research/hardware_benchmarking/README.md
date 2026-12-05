# Hardware-aware quantum experiments

December 2, 2026 · Local project plan based on `a765adb`

**Research question.** On one specified target and layout, how do compilation and noise management change the error and cost of estimating a known quantum observable? Start with states whose answers can be derived on paper. Then apply the same measurement pipeline to an energy whose reference can be computed independently. The primary outputs are error with uncertainty, circuit resources, and executions required. A physically measured result is a later, optional extension.

Start with the [baseline and Runtime audit](AUDIT.md). The [experiment protocol](EXPERIMENT_PROTOCOL.md) fixes the observables, controls, statistical tests, and provisional QPU budget. See the [primary references](REFERENCES.md) and [reconciled checkpoint](BELL_RECONCILIATION.md) for the scientific and implementation evidence. The [independent review guide](REVIEW_CHECKPOINT.md) identifies the packaged tests and the remaining physical-execution gates.

## Run the Bell experiment

From the repository root, use a CPython 3.12 environment with the pinned classroom requirements. The default command writes the analytic reference, Qiskit statevector verification, and ideal shots to `artifacts/hardware-benchmarking/bell-ideal-v2.json`.

```bash
python -m pip install -r requirements-ci.txt
python -m scripts.run_bell_experiment
python -m scripts.run_bell_experiment --validate artifacts/hardware-benchmarking/bell-ideal-v2.json
```

For the calibration-snapshot simulation, create a separate CPython 3.12 environment and run the following. The snapshot is bundled with Runtime. Both Executor-backed primitives use a local fake target.

```bash
python -m pip install -r requirements-runtime.txt
python -m pip check
python -m unittest -v tests.research_runtime_smoke
python -m scripts.run_bell_experiment --fake-backend
python -m scripts.run_bell_experiment --validate artifacts/hardware-benchmarking/bell-fake-v2.json
```

Both commands measure the Bell state in Z and X, and measure an X-on-q0 control in Z, with 256 shots per setting and sampling seed 2026. Outcomes are displayed as `c1c0`. The control must predominantly report `01`. The fake run compiles at optimization level 1 with seed 2026 and maps logical q0 to physical 1 and logical q1 to physical 0. The Estimator independently evaluates `ZZ` and `XX` on the Bell circuit and logical `IZ` on the flipped control. The JSON records those expectation values in that order, along with the client's reported standard deviations.

The sampler summary derives the two correlators and Bell fidelity bound from the counts. The 95% lower confidence bound uses one-sided Clopper–Pearson endpoints with a 0.025 error allocation per basis. It assumes independent repetitions within each setting and trusted measurements. The noisy-snapshot calculation summarizes the simulated circuit-plus-readout outcomes. Readout bias can change this statistic independently of the prepared state's fidelity. See the [measurement derivation](EXPERIMENT_PROTOCOL.md#bell-and-ghz-measurements).

The version 2 record adds explicit Estimator observable order, Estimator circuit fingerprints and serializer metadata. The validation-only command still accepts version 1 records. It checks both schema and numerical consistency, including analytic agreement, shot totals, asymmetric controls, labels and count-derived quantities.

For a strict comparison against a trusted run, retain a manifest separately and verify a subsequent record against it. Bell result schema v2 is independent of the manifest version. New manifests use version 2 and cover the checkout observation, package versions, options, layouts, circuit fingerprints, and Sampler depth, two-qubit count, and estimated duration. Retained version 1 manifests still verify against their original input fields. Their comparison has no circuit-resource coverage. Counts and estimates can vary between runs that share either manifest.

```bash
python -m scripts.run_bell_experiment --fake-backend --write-manifest artifacts/hardware-benchmarking/bell-manifest.json
python -m scripts.run_bell_experiment --validate artifacts/hardware-benchmarking/bell-fake-v2.json \
  --expected-manifest artifacts/hardware-benchmarking/bell-manifest.json
```

Use an independently retained manifest for comparison. A manifest created alongside a record documents the run inputs. Git revision and dirty flag describe the checkout at command start. The circuit SHA-256 covers the OpenQASM 3 representation emitted by the recorded SDK and serializer. Layout is stored explicitly, and equivalent unitaries or SDK versions can yield different digests.

See the [milestone validation](AUDIT.md#bell-milestone-validation) for executed tests and open items.

## Run the GHZ experiment

The classroom environment produces exact and finite-shot ideal results. The optional environment adds the FakeManilaV2 target, compilation sweep and local Aer snapshot sampling.

```bash
python -m scripts.run_ghz_experiment
python -m scripts.run_ghz_experiment --fake-backend
python -m scripts.run_ghz_experiment --validate artifacts/hardware-benchmarking/ghz-fake-v1.json --replay-compilation
python -m scripts.plot_ghz_results artifacts/hardware-benchmarking/ghz-fake-v1.json
```

Use the optional Runtime environment for the fake-backend run and compilation replay. The replay reconstructs the 324 circuits and compares their target, fingerprints, layouts, and resources without resampling. Record validation without `--replay-compilation` and plotting can read the saved snapshot in the classroom environment. See the [GHZ checkpoint](GHZ_RESULTS.md) for the controls, observed estimates and compiler resource comparison.

## Implementation order and acceptance

1. **Make the optional environment installable.** The first milestone repairs the optional-only Pydantic pair in the shared constraints, retaining CPython 3.12, Qiskit 2.6.1, Aer 0.18.2 and Runtime 0.51.0. The Ubuntu checks cover a universal resolution, fresh classroom and Runtime installs, a package inventory comparison and execution of both client primitives. The commands above provide the separate optional-install smoke test.
2. **Separate the research entry points.** Put reusable circuits, reference math, compilation and experiment manifests in `src/hardware_benchmarking/`. Keep protocols, bounded examples, and any later notebook in `research/hardware_benchmarking/`. Use a small `scripts/` entry point for local experiments, with optional imports inside Runtime-specific paths. Put core, credential-free regressions under `tests/`. Run a separate mandatory test command in the research environment for the optional adapter. A successful base install cannot establish adapter coverage. Do not add research notebooks to the thirteen-notebook classroom inventory or its exporter. Accept when a clean base install can import and execute the exact reference and a fresh research install can reproduce the fake-backend smoke example.
3. **Build the offline evidence path first.** Produce a versioned manifest, result writer and validator before plotting. Separate experiment identity from execution attempt. Label analytic, exact statevector, finite-shot ideal, calibration-snapshot simulation and physical records explicitly. Require package versions, platform, source revision and dirty status, seeds, circuit fingerprint, logical-to-physical maps, target identity/snapshot time, options, observations, interval method, shots and usage units. Distinguish requested, finalized, returned and unavailable fields. Keep raw outputs and private job records in ignored artifacts. Reject a simulated record labeled physical, missing required provenance, nonfinite estimates and stale cached results. A nonfinite uncertainty yields an explicit unusable interval and reason.
4. **Implement Bell and GHZ characterization.** Start with two qubits, then three and five. Check exact amplitudes, both measurement bases and asymmetric bit order before adding noise. Compile against one snapshot at all four optimization levels. Report depth, native two-qubit count, duration and routing. Pick the primary layout and compiler setting before looking at sampled performance. Accept when the mixed-state and sign-flipped controls give the predicted distinct outcomes, observable mapping survives a deliberate permutation, and rerunning from the manifest reproduces the deterministic results.
5. **Compare suppression and mitigation.** Implement raw, measurement-twirled control, TREX, gate-twirled and gated ZNE arms, one intervention at a time. DD is a separate optional comparison if scheduled idle time exists. Use explicit client-side Estimator options and record the expanded program for each arm. Compare paired errors, intervals, shots, wall time and estimated QPU seconds. Accept when raw synthetic fixtures recover known means, variance calculations survive correlated/grouped measurements, and a harmful, ineffective or statistically unresolved intervention is reported faithfully.
6. **Add the four-site transverse-field Ising model.** Verify the Pauli operator against an independently constructed dense matrix and analytic limits. Fit a bounded Hamiltonian-inspired ansatz with a deterministic local optimizer. Freeze the selected parameters before any noisy comparison. Evaluate exact, ideal ansatz, noisy raw and mitigated energies on matched inputs. Accept when the exact energy, variational bound and layout permutation tests pass and the report decomposes the energy error. Six sites are an extension after four-site acceptance.
7. **Finish the optional hardware adapter and usage ledger.** Begin with mocks. Separate offline planning, authenticated read-only verification, explicit submission and recovery by ID. Fail closed on unavailable plan, quota, backend or transport evidence. Test crashes before and after submission, ambiguous responses, concurrent invocations, paid or mismatched instances, a pending zero usage and confidential exception text. Accept when even valid dummy credentials trigger zero service constructions during offline runs, and replay/recovery makes zero new submissions. Apply the [usage gates](EXPERIMENT_PROTOCOL.md#future-hardware-stages) before any later physical pilot.
8. **Validate and package a local candidate.** Run the documented all-profile validator once per required classroom baseline, Ruff, Bash smoke, and pre-commit. Run research-only tests in the pinned research install, including the mock transport, bootstrap/interval tests and complete simulated run. Execute any new notebook from a fresh selected kernel, require all nonempty cells and inspect the executed copy under ignored artifacts. Keep source notebooks output-free. Retain separate passed, failed, skipped and untested totals, including platform and precise versions. A candidate is ready when a clean extraction reproduces the references, manifest and report with no account. The report should show one representative compilation, one GHZ witness with uncertainty, one mitigation comparison at stated cost, and one Ising energy decomposition.
9. **Request independent review before publication.** Prepare one sanitized runnable ZIP from the identified candidate with a manifest of exact file hashes, source, tests, requirements, license, quickstart and concise evidence. Verify the exact extraction, then provide it and an external review prompt separately. Request reproduction of the environment install, witness, physical layout, mitigation accounting, variational reference, budget calculation and no-submit controls. Reconcile the actual returned findings. Physical execution is a separate decision after local acceptance and owner confirmation of plan, quota and a concrete workload. Local candidate validation is the implementation stopping point.

## Working convention

Use the `research/hardware-benchmarking` branch. The [offline GHZ3 mitigation comparison](MITIGATION_RESULTS.md) implements the noise-management design in the [protocol](EXPERIMENT_PROTOCOL.md#noise-management). The [four-site Ising benchmark](ISING_RESULTS.md) compares the exact ground energy, a locally optimized ansatz, and snapshot evaluations at fixed parameters. The [review checkpoint](REVIEW_CHECKPOINT.md) captures the Bell/GHZ audit disposition and the separate research CI gate.

The [physical campaign plan](PHYSICAL_CAMPAIGN.md) describes the separate read-only planner and the guarded owner-operated Bell launch and recovery commands. The [current Bell incident status](PHYSICAL_CAMPAIGN.md#current-bell-incident-status) records the unresolved local reservation and the denied diagnostic reads. The accepted standalone offline package remains tied to `94d7fb7`.
