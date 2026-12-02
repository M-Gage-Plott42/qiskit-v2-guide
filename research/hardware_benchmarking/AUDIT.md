# Baseline and Runtime audit

December 2, 2026 · Ubuntu 26.04.1 LTS x86-64 · CPython 3.12.15

## Repository baseline

The earlier inspection used `d669587`. The local and GitHub tips of main both resolved to `a765adbfa584f2f26651e5552f1918214e02725f`. Ten dependency PRs intervened. Their effective diff affects three GitHub Actions workflow files and seven pins in `constraints-ci.txt`. Qiskit 2.6.1, Aer 0.18.2 and optional Runtime 0.51.0 retain their previous versions. The student-support work is on its own branch at `05e2c8c`. Existing tags, recovery stash and historical worktree registrations were inventoried. Archive bytes were outside this audit. The owner reports the teaching project complete. [Baseline comparison](https://github.com/M-Gage-Plott42/qiskit-v2-guide/compare/d669587...a765adb)

The research branch starts at the same commit. Existing mathematical modules live under `src/phys3810/`. The package builder, strict notebook validator and required workflows already serve the classroom route. The Runtime helper and three example notebooks provide a useful point of comparison for the new path. [Repository README](../../README.md) · [Contribution policy](../../CONTRIBUTING.md) · [Security policy](../../SECURITY.md) · [Classroom CI](../../.github/workflows/local-smoke.yml)

### Executed baseline

A fresh classroom venv in a disposable checkout used `python -m pip install -r requirements-ci.txt` with pip 25.0.1. The repository-root venv had Aer 0.17.2 and lacked Runtime, so it was unsuitable as baseline evidence.

- **Passed** `python scripts/validate_classroom.py --profile all`, including pip check, 227 tests and 13 fresh-kernel notebooks. Executed copies contained 85 nonempty code cells and 32 PNG outputs.
- **Passed** `bash scripts/smoke_local.sh` for the two local smoke notebooks and the repository Ruff check at 0.15.22. All three configured pre-commit hooks passed with pre-commit 4.7.0 after the npm cache was directed to a writable temporary directory.
- **Passed, separate remote evidence** for all seven push workflows on this same main commit. The classroom CI installs the default requirements. [Classroom run](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/runs/46991204786)
- **Skipped** live IBM access and GPU execution, outside this offline audit. Native Windows/macOS, actual Open Plan entitlement, current calibration, physical mitigation efficacy, billing and QPU result recovery are **untested**.

### Optional installation failure

**Failed** a fresh `python -m pip install -r requirements-runtime.txt` at the committed pins. Pydantic 2.14.2 requires exactly pydantic-core 2.50.2. The constraints select 2.50.4. A second clean-resolution probe using pip 26.2.2 reproduced the conflict. Neither package is installed in the fresh classroom environment. This explains why a green classroom build and a broken optional install coexist. [Affected change](https://github.com/M-Gage-Plott42/qiskit-v2-guide/pull/128) · [Pydantic release](https://pypi.org/project/pydantic/2.14.2/)

**Passed** in an isolated CPython 3.12 environment using copies of `requirements.txt`, `requirements-runtime.txt`, and `constraints-ci.txt` in one temporary directory. Changing only the core pin to 2.50.2 in that copy allowed the Runtime install and `python -m pip check` to pass. This retained Qiskit 2.6.1, Aer 0.18.2, Runtime 0.51.0, samplomatic 0.21.0 and qiskit-mitigation 0.1.1. The first implementation milestone verifies the correction in the working tree below.

## What the installed client actually did

Runtime introduced Executor-backed client primitives in 0.50. In 0.51.0 the top-level V2 aliases still resolved to the server-side classes. IBM changed the top-level aliases in 0.52. Importing the same symbol from a newer example can therefore select a different implementation. The 0.51 imports used in the probe were:

```python
from qiskit_ibm_runtime.executor_sampler import Sampler
from qiskit_ibm_runtime.executor_estimator import Estimator
from qiskit_ibm_runtime.options_models import EstimatorOptions
```

Both constructors accepted an explicit `mode` and `options`. Sampler exposed `run(pubs, *, shots=None, dry_run=False)`. Estimator exposed `run(pubs, *, precision=None, dry_run=False)`. The probe passed a local `FakeManilaV2()` as mode. Run the installed client against a fake target for compatibility checks. Access to a real backend and a remote dry-run have different semantics. [Release notes](https://quantum.cloud.ibm.com/docs/en/api/qiskit-ibm-runtime/release-notes) · [Migration guide](https://quantum.cloud.ibm.com/docs/en/guides/migrate-to-client-side-primitives) · [Local testing](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/local-testing-mode)

**Executed locally in the corrected environment.** Service construction and socket connection were blocked during the probes. With a fixed layout `[0, 1]`, optimization level 1 and transpiler seed 2026, an asymmetric X-on-q0 circuit measured into c0/c1 gave modal string `01`. With simulator seed 2026, 123 of 128 shots gave that string. A Bell circuit with a layout-mapped ZZ observable returned raw expectation 0.859375. TREX, DD, gate twirling and gate-folding ZNE each produced a local result. DD and raw gave the same value in the seeded run. Returning a result checks the path; physical pulse realization and hardware effectiveness require different evidence. [IBM noise options](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/estimator-noise-management)

A two-factor linear ZNE probe returned a finite expectation and infinite reported standard deviation. A separate three-factor probe at 1, 3 and 5 returned a finite standard deviation. The second run also set a simulator seed. These observations motivate testing uncertainty, fit diagnostics and raw factor data rather than assigning the difference to a single cause. In the implementation, inspect `finalize_options().model_dump()`, the prepared program and returned metadata. Record unknown realized settings explicitly. Simulator sampling, transpiler randomness and mitigation randomizations need independent reproducibility checks.

### Reproduce the compatibility check

From the repository root on Ubuntu, these commands show how the original scratch diagnostic isolated the pin change. With the milestone fix present, use the shorter [fresh Runtime setup](README.md#run-the-bell-experiment).

```bash
scratch=$(mktemp -d)
python3.12 -m venv "$scratch/venv"
cp requirements.txt requirements-runtime.txt "$scratch/"
sed 's/^pydantic-core==2\.50\.4$/pydantic-core==2.50.2/' constraints-ci.txt > "$scratch/constraints-ci.txt"
"$scratch/venv/bin/python" -m pip install -r "$scratch/requirements-runtime.txt"
"$scratch/venv/bin/python" -m pip check
```

Run the following code with that interpreter. It fixes the backend to an in-package snapshot, blocks construction of the remote service, and checks the actual classical register and bit significance. The test accepts finite-shot variation.

```python
from unittest.mock import patch

from qiskit import QuantumCircuit
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
from qiskit_ibm_runtime import QiskitRuntimeService
from qiskit_ibm_runtime.executor_sampler import Sampler
from qiskit_ibm_runtime.fake_provider import FakeManilaV2

with patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError):
    backend = FakeManilaV2()
    pipeline = generate_preset_pass_manager(
        optimization_level=1, backend=backend, initial_layout=[0, 1], seed_transpiler=2026
    )
    circuit = QuantumCircuit(2, 2)
    circuit.x(0)
    circuit.measure([0, 1], [0, 1])
    sampler = Sampler(mode=backend, options={"simulator": {"seed_simulator": 2026}})
    counts = sampler.run([pipeline.run(circuit)], shots=128).result()[0].data.c.get_counts()
    assert sum(counts.values()) == 128 and counts.get("01", 0) > 64
```

## Authentication, submission and recovery findings

- `RuntimeConfig.from_env()` accepts several aliases and gives process values priority. `initialize_service()` falls back to the saved default account on missing, partial or placeholder input. A deliberate compatibility test covers that behavior. The generic hardware selector filters for availability and uses least-busy discovery. The research path needs an explicit instance and a connectivity/calibration criterion. [Backend helper](../../src/backend_select.py) · [Existing tests](../../tests/test_backend_select.py)
- Both `02_ibm_runtime_smoke.ipynb` and `Qiskitv2_QPU_Min_Example.ipynb` call `sampler.run(..., shots=256)` when their service and backend exist. Their exception paths print an exception representation. The `03` notebook exercises a fake backend using the legacy top-level import. Use purpose-built research entry points and keep cloud examples out of automated notebook inventories. [Hardware smoke](../../notebooks/02_ibm_runtime_smoke.ipynb) · [Minimal example](../../notebooks/Qiskitv2_QPU_Min_Example.ipynb) · [Fake backend example](../../notebooks/03_runtime_local_testing_mode.ipynb)
- A dummy-token probe reproduced two exposure paths. The default dataclass representation contains the token. The outer initialization error omits it, but formatting a traceback with a synthetic underlying SDK exception reproduced the marker via exception chaining. Test formatted tracebacks, repr, captured logging and serialized artifacts with sentinels. Keep secret fields out of representations and exports and surface bounded sanitized errors.
- In 0.51, `service.instances()` documents `crn`, `plan`, `name`; `active_instance()` returns the active CRN. Verify an exact match and the authoritative Open plan value. Bind discovery and backend lookup to the explicit CRN, confirm the binding again at submission, and reject mock, simulator and stale or ambiguous metadata. A preferred plan, region, CRN format or successful authentication alone cannot establish entitlement. [IBM account initialization](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/initialize-account)
- The pinned HTTP transport has selected retryable POST status codes. Define and test behavior at the submission transport boundary, including a lost acknowledgement. An application that calls `run()` once has only proved its own invocation count. Prove a supported single-submission policy or documented idempotency sufficient for the required guarantee before enabling the adapter. A strict requirement of one POST needs an observed one-POST transport test. [Pinned transport source](https://github.com/Qiskit/qiskit-ibm-runtime/blob/0.51.0/qiskit_ibm_runtime/api/session.py)
- `job.usage(partial=False)` in the pinned client can return zero while accounting is pending. Reconcile the usage-status field and dashboard before freeing a reservation. Recovery must exercise the Executor decoder with the saved job ID, semantic role and matching client version. Preserve a sanitized result locally once available. [Pinned job implementation](https://github.com/Qiskit/qiskit-ibm-runtime/blob/0.51.0/qiskit_ibm_runtime/runtime_job_v2.py) · [IBM usage guide](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/estimate-job-run-time)

The repository ignores `.env` and tracks a placeholder example. Before configuring an account, add an explicit exclusion for the editor in use (for example a root `.cursorignore` covering `.env` and local ledgers) and verify the actual indexing settings. Use owner-only permissions on secret files and private ledgers. Keep secrets, account/instance identifiers and hardware job IDs out of public manifests. Account readiness belongs in the private operator handoff.

## Bell milestone validation

The local working tree is based on `a765adb`. The constraint now selects pydantic-core 2.50.2. A CPython 3.12 universal resolution with uv 0.13.10 reproduced the full corrected constraints body, including platform markers.

- **Passed** fresh installs using CPython 3.12.15 and pip 26.2.2 on Ubuntu 26.04.1 LTS x86-64. Installed `requirements-ci.txt` and `requirements-runtime.txt` into separate clean virtual environments. The classroom application inventory matched all 114 versions from the pre-change audit, excluding pip. The optional environment installed 133 application packages, including Qiskit 2.6.1, Aer 0.18.2, SciPy 1.18.1, NumPy 2.5.4, Runtime 0.51.0, Pydantic 2.14.2 and pydantic-core 2.50.2. Both passed pip check.
- **Passed** `python scripts/validate_classroom.py --profile all` with 233 tests, including six new Bell tests, and 13 fresh-kernel notebooks with 85 executed nonempty code cells and 32 PNGs. The validator and `bash scripts/smoke_local.sh` ran in a disposable checkout containing the revised Python files and constraints. Bash smoke passed for both notebooks. Ruff 0.15.22 and the configured pre-commit hooks passed.
- **Passed** `python -m unittest -v tests.research_runtime_smoke` with four tests in the optional environment. The test process blocked IBM service construction and socket connections. The deliberately unmapped observable failed the asymmetric control as expected. The correctly mapped control returned a simulator estimate of −0.953125. The reversed-bit record, mismatched shot totals, missing provenance and invalid source or uncertainty records were rejected.
- **Passed** the [documented CLI](README.md#run-the-bell-experiment) in both environments. The 256-shot control gave `01` in 256 ideal shots and 244 fake-target shots. The two-setting 95% lower confidence bounds were 0.9714 and 0.8343 under the stated measurement assumptions. Both generated JSON files passed the validation-only command in the classroom environment. The classroom CLI reported the optional install command when asked to run the fake backend. Fake-backend records from separate processes with different Python hash seeds matched byte for byte after switching circuit fingerprints from QPY to OpenQASM 3.
- **Skipped** physical jobs, live account checks and GPU execution. Native Windows/macOS installation and real-device calibration, mitigation and timing remain **untested**. The optional smoke command runs separately from the required classroom CI job. GHZ and the subsequent research experiments are pending.
