# Offline GHZ characterization

December 2, 2026 · Local working tree based on `ccbe3cd06712b6cb6116cf401b8ee7d5ba151ffd`

## Controls and primary comparison

The experiment uses widths 2, 3 and 5. For each width, the Z population gives the same exact endpoint probability of 1 for GHZ+, GHZ− and the incoherent mixture. Exact X even-parity probabilities are 1, 0 and 0.5, respectively. The corresponding exact lower bounds on GHZ+ fidelity are 1, 0 and 0.5. The reference uses a density matrix for the mixture. For sampled results each basis independently draws the count of zero-component preparations from Binomial(1024, 0.5), then combines measured endpoint-circuit counts. The ideal and snapshot arms use the same component allocation.

The primary fake-target comparison uses optimization level 1 and seed 2026. The physical path is `[4, 3, 2, 1, 0]` on FakeManilaV2, with prefixes for widths 2 and 3. Its calibration snapshot is dated 2024-05-27 18:27:23 UTC. The snapshot arm uses Aer with its local noise model. Both arms use 1,024 shots per basis and control. The ideal arm seeds its generator with 2026. Aer runs each equal-shot batch with seed 2026 + 10,000 × width + batch shot count. This avoids restarting unrelated mixture batches on the same pseudorandom stream. The record retains the Aer seeds, mixture seed base and per-component shot counts.

The noiseless mapped tests recover global X of +1 and −1 for the two GHZ phases. For the X-on-q0 control, the ordered estimates of global X, logical Z on q0, and logical Z on the last qubit are `[0, -1, 1]` at every width. Applying the X to q0 and displaying `c[n−1]…c[0]` gives the asymmetric strings `01`, `001` and `00001`.

## Seeded observations

The GHZ+ ideal bound estimate is 1.0000 with a one-sided 95% lower confidence limit of 0.9928 at each width. Snapshot-simulated GHZ+ results follow.

- **2 qubits.** Z endpoint fraction 0.9570 and X even fraction 0.9678. Bound estimate 0.9248, lower confidence limit 0.8978. Asymmetric control 994/1,024 correct.
- **3 qubits.** Z endpoint fraction 0.8545 and X even fraction 0.8604. Bound estimate 0.7148, lower confidence limit 0.6690. Asymmetric control 895/1,024 correct.
- **5 qubits.** Z endpoint fraction 0.8242 and X even fraction 0.8086. Bound estimate 0.6328, lower confidence limit 0.5826. Asymmetric control 831/1,024 correct.

All snapshot GHZ− lower confidence limits were zero. The snapshot mixture bound estimates were 0.4873, 0.3711 and 0.3379 at widths 2, 3 and 5. The ideal sampled mixture estimates were 0.5146, 0.5039 and 0.4971, consistent with parity fluctuations around one half. The plot shows only the GHZ+ comparison. The JSON retains all counts, component allocations, adjacent ZZ correlations and inferred limits.

The one-sided Clopper–Pearson endpoints allocate 0.025 error probability per basis. The union bound gives at least 95% coverage for the derived lower limit for each state under the within-setting independent-shot assumptions. Coverage is per state. The noisy outcomes include readout effects, and a true pre-readout state-fidelity claim needs trusted measurements. These outcomes describe a calibration-derived simulation and contain zero device measurements.

## Compilation sweep

The sweep covers optimization levels 0–3 and transpiler seeds 2026, 2027 and 2028 for nine executable preparations per width. That yields 36 width/level/seed combinations and **324 ISA circuits**, including separate circuits for the mixture's two components and the asymmetry control. The primary arm was selected by the protocol before sampling. Each row records logical and ISA OpenQASM 3 fingerprints, initial and final layouts, depth, native two-qubit counts, and target-based duration or an explicit unavailable reason.

For GHZ+ measured in X at seed 2026, all four levels had the same reported resources on the connected path.

- Width 2 had depth 8, one CX, and estimated duration 5.721 μs.
- Width 3 had depth 9, two CX gates, and estimated duration 6.112 μs.
- Width 5 had depth 11, four CX gates, and estimated duration 6.930 μs.

These are circuit durations derived from target instruction timings. Future job usage must separately account for shot expansion, repetition delay and sub-job overhead. [Usage protocol](EXPERIMENT_PROTOCOL.md#future-hardware-stages)

## Demonstration walkthrough

Show the regenerated GHZ+ plot and the three observed rows above. Explain that GHZ+, GHZ−, and the incoherent mixture share the endpoint Z histogram. Even parity in the all-X measurement separates the plus phase (1), minus phase (0) and mixture (0.5). The intersection of the commuting Z-endpoint and even-X projectors is the GHZ+ projector, so their separate probabilities yield a lower bound on its expectation.

The X-on-q0 control fixes the sign and bit order when symmetric GHZ measurements could hide a qubit swap. The compiler sweep checks resources and full ideal output distributions across 324 local circuit configurations. The snapshot results depend on the bundled noise and readout model. The proposed next experiment compares the raw GHZ3 baseline with readout and gate interventions at a fixed layout, reporting cost and accuracy separately. Physical results require a separately authorized pilot. [Noise-management protocol](EXPERIMENT_PROTOCOL.md#noise-management)

## Reproducibility and validation

On Ubuntu 26.04.1 LTS x86-64 with CPython 3.12.15 and pip 26.2.2, fresh classroom and optional environments installed from the existing pins and passed pip check. Tested versions include Qiskit 2.6.1, Aer 0.18.2, Runtime 0.51.0, NumPy 2.5.4 and SciPy 1.18.1.

- **Passed** `python scripts/validate_classroom.py --profile all` in a disposable checkout containing the working-tree implementation. The suite passed 244 tests, including 12 Bell and five GHZ tests, and 13 fresh-kernel notebooks. The executed copies contained 85 nonempty code cells and 32 PNGs.
- **Passed** `python -m unittest -v tests.research_runtime_smoke` with nine tests, including the full snapshot sweep, observable-role controls and malformed output rejection. The optional tests block IBM service construction and socket connections.
- **Passed** the [documented CLI checks](README.md#run-the-ghz-experiment), including saved Bell v1 compatibility, Bell v2 manifest comparison, both GHZ record validations and plot generation. The complete snapshot GHZ JSON replayed byte for byte under a different Python hash seed in this pinned environment.
- **Passed** Bash smoke for the two original notebooks, Ruff 0.15.22 and the configured pre-commit hooks.
- **Skipped** live hardware and GPU execution. Native Windows/macOS, live timing and the cloud credential and recovery gates remain untested. GitHub Actions for this local revision are untested.

Generated files are under the ignored `artifacts/hardware-benchmarking/` directory. The source commands reproduce the records and PNG directly. The [reconciliation](BELL_RECONCILIATION.md) records the independent review of the earlier Bell commit. This checkpoint's execution evidence is local.
