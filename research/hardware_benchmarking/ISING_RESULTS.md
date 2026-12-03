# Four-site transverse-field Ising benchmark

## Run and validate

From the repository root, use the pinned CPython 3.12 classroom environment for the exact and ideal run. The separate pinned Runtime environment adds the offline FakeManilaV2 snapshot.

```bash
python -m scripts.run_ising_experiment
python -m scripts.run_ising_experiment --validate artifacts/hardware-benchmarking/ising4-ideal-v1.json
python -m scripts.run_ising_experiment --fake-backend
python -m scripts.run_ising_experiment --validate artifacts/hardware-benchmarking/ising4-fake-v1.json
```

The snapshot command requires `requirements-runtime.txt`. Both saved records can be validated in the classroom environment without sampling. The tests are `tests.test_ising_experiment` and the optional `tests.research_ising_smoke`.

## Model and ideal ansatz

The four-site chain has open boundaries and J = h = 1 in the chosen energy units.

`H = −(Z₀Z₁ + Z₁Z₂ + Z₂Z₃) − (X₀ + X₁ + X₂ + X₃)`

Logical q0 is the least significant qubit. The Pauli implementation uses explicit Qiskit site indices. The independently assembled dense 16×16 Hamiltonian uses tensor factors ordered q3 to q0. The full matrices agree within absolute tolerance `1e-12`. The tests also build an independent matrix by flipping computational-basis bits, check Hermiticity and the limiting ground energies −3 at h = 0 and −4 at J = 0, and test an asymmetric q0 flip.

NumPy diagonalization gives **E₀ = −4.758770483143634**. The ansatz prepares `|++++⟩` and applies two layers. Each layer uses `RZZ(2γ)` on all three bonds followed by `RX(2β)` on all four sites. The angle order is γ₀, β₀, γ₁, β₁. A nontrivial point matches the independent dense block exponentials and preserves global X parity. [Hamiltonian-inspired variational circuits](https://arxiv.org/abs/1507.08969)

Bounded Powell uses four angles in [−π, π], one zero start and two starts from seed 2026. Each start can use up to 250 objective evaluations, with tolerances `xtol=1e-6` and `ftol=1e-9`. The zero start reported convergence after 73 evaluations at energy −4. The other two reached the cap at −4.6716673 and −4.6803919. The best feasible point is selected for comparison. The record preserves each convergence flag, evaluation count and optimizer message.

## Frozen-point evaluations

The zero vector, best optimizer point, and its fixed +0.1-radian γ₀ perturbation are selected using ideal calculations before sampling. The snapshot uses one compiled parameterized template at optimization level 1 with seed 2026 and layout `[4, 3, 2, 1]`. The mapped ZZ and X energy groups agree separately with the dense statevector reference. A deliberately unmapped operator fails that check before sampling.

The template has depth 28 and 12 CX gates. Its target estimates 4.359 μs of **state-preparation circuit duration** for each bound point. Zero-angle evaluation uses the same compiled template as the other points. Readout rotations, calibration, and job overhead fall outside that duration.

Snapshot means and SEMs use four separately seeded simulation blocks. Each block sums the returned ZZ and X estimates before computing the across-block SEM. This retains effects shared by the two settings, including any shared calibration. The JSON also preserves returned group-level uncertainty fields. The block SEM estimates sampling variation in this simulation and gives no measurement of calibration drift.

- **Zero angles.** Ideal −4.000000 with an ideal gap of 0.758770. Raw snapshot −3.474609 ± 0.043109, shift +0.525391 from ideal. TREX snapshot −3.643089 ± 0.034380, shift +0.356911.
- **Optimized angles.** Ideal −4.680392 with an ideal gap of 0.078379. Raw snapshot −3.897949 ± 0.015531, shift +0.782443. TREX snapshot −4.272215 ± 0.006050, shift +0.408177.
- **Perturbed angles.** Ideal −4.515252 with an ideal gap of 0.243519. Raw snapshot −3.721191 ± 0.033034, shift +0.794060. TREX snapshot −4.058357 ± 0.013059, shift +0.456894.

The fixed-point calculation separates the ansatz and optimizer shortfall from the later simulation shift. The optimizer evaluates ideal states only, so this is a local variational preparation and fixed-point evaluation. At the optimized point the snapshot shift is larger than the ideal gap. TREX moved all three snapshot means toward their ideal values under the bundled model and used additional calibration executions. Physical performance remains untested.

The actual local Executor input contains **6,144 raw executions** per block for three points and two bases at 1,024 shots per group. TREX uses **7,168** at the same signal budget, including 1,024 calibration executions. Total across four blocks and the two arms is **53,248 local simulated executions**. This count represents expanded sampling work. The record retains local wall time and the returned metadata for each job.

## Validation

- **Passed** the all-profile classroom validator with 268 tests and 13 fresh-kernel notebooks, 85 executed cells and 32 PNGs. Bash smoke, Ruff, pre-commit and pip check passed.
- **Passed** the Research Runtime workflow commands locally with 55 tests and all 324 GHZ compilation replays. Both Ising JSON records validated in the classroom environment. The optional Ising tests block Runtime service construction and socket connections.
- **Passed** a separate snapshot process with a different Python hash seed. The optimizer record, frozen points, circuit fingerprints, energies and expanded executions matched. Local timing fields vary between runs.
- Validation used the existing pinned Ubuntu x86-64 environments with CPython 3.12.15, NumPy 2.5.4, SciPy 1.18.1, Qiskit 2.6.1 and Aer 0.18.2. The optional environment used Runtime 0.51.0. GitHub's most recent verified checkpoint is `10e740d`. Remote CI for this working-tree revision remains untested.
