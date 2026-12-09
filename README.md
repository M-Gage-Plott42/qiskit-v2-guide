# qiskit-v2-guide

[![License](https://img.shields.io/github/license/M-Gage-Plott42/qiskit-v2-guide?label=License)](LICENSE)
[![local-smoke](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/local-smoke.yml/badge.svg?branch=main)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/local-smoke.yml)
[![ruff](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-python.yml/badge.svg?branch=main)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-python.yml)
[![markdownlint](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-markdown.yml/badge.svg?branch=main)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-markdown.yml)
[![yamllint](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-yaml.yml/badge.svg?branch=main)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/lint-yaml.yml)
[![dependency-review](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/dependency-review.yml/badge.svg)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/workflows/dependency-review.yml)
[![Release](https://img.shields.io/github/v/release/M-Gage-Plott42/qiskit-v2-guide?label=Release)](https://github.com/M-Gage-Plott42/qiskit-v2-guide/releases)

Minimal Qiskit 2.x smoke-test repo for reproducible workflow checks: local exact simulation (reference primitives), local Aer simulation (Aer primitives), and optional IBM Runtime hardware execution in job mode.

**UTC PHYS 3810 (Fall 2026):** material development by **Gage Plott**.
Start with the [single-class quickstart](teaching/phys3810-fa2026/intro/START_HERE.md):
one prerecorded class with Ubuntu/Linux laptop follow-along, no assumed Python
experience, 15–20 minutes of setup video, then quantum random bits, Bell-state
preparation, and QFT, QPE, and HHL demonstrations using the full reference
notebooks. Grover and compiled N=15 Shor remain optional. Use the same
**Python (PHYS 3810 Intro)** environment throughout. Nothing is assigned,
graded, evaluated, or submitted. The video and matching kit will be shared
through Canvas.

The classroom environment uses CPython 3.12, Qiskit 2.6.1, and Aer 0.18.2.
The current all-profile inventory includes thirteen notebooks: two intro lessons,
three earlier guided lessons, and eight reference/validation notebooks.
For maintainer checks, run `python scripts/validate_classroom.py --profile all`
from the repository root, or the extracted kit's `runtime` folder. Default
validator membership remains the original eight notebooks. See
[current evidence](teaching/phys3810-fa2026/STATUS.md) for measured revision totals.

The complete library still covers bounded [Grover](teaching/phys3810-fa2026/notebooks/01_grover.ipynb),
[QFT](teaching/phys3810-fa2026/notebooks/02_qft.ipynb),
[QPE](teaching/phys3810-fa2026/notebooks/03_qpe.ipynb),
[HHL](teaching/phys3810-fa2026/notebooks/04_hhl.ipynb), and
[compiled N=15 Shor](teaching/phys3810-fa2026/notebooks/05_shor.ipynb).
QFT, QPE, and HHL follow RNG/Bell in the current video; Grover and Shor are
optional references. All five retain their bounded teaching scopes.

The [published full-course preview](https://github.com/M-Gage-Plott42/qiskit-v2-guide/releases/tag/phys3810-fa2026-v0.2.0-rc1)
remains an unchanged, separately identified archive with 160 tests/eight notebooks.
Its ZIP/checksum, earlier guided kits, and Grover assets are preserved; none
contains the new RNG/Bell lessons. The local single-class candidate is not a
published student release. Use [published-preview setup](teaching/phys3810-fa2026/SETUP.md)
only for that frozen ZIP. Existing [PDF editions](teaching/phys3810-fa2026/handouts/README.md)
and the [earlier guided entrance](teaching/phys3810-fa2026/guided/START_HERE.md)
remain historical references.

## Repository maintainer quickstart

Students following the video use the [single-class quickstart](teaching/phys3810-fa2026/intro/START_HERE.md).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip==26.2.2
python -m pip install -r requirements.txt
python scripts/validate_classroom.py --profile all
```

Run notebooks:

```bash
python -m jupyterlab
```

If Cursor/VS Code shows unresolved imports, select the project interpreter:

- Linux/macOS/WSL: `.venv/bin/python`
- Windows: `.venv\\Scripts\\python.exe`

Then open:

- `notebooks/00_local_statevector_smoke.ipynb`
- `notebooks/01_local_aer_smoke.ipynb`
- `notebooks/03_runtime_local_testing_mode.ipynb` (optional Runtime package)
- `notebooks/02_ibm_runtime_smoke.ipynb` (optional cloud path)
- `notebooks/04_aer_gpu_smoke.ipynb` (optional GPU path)

See `docs/Qiskit_v2_Environment_and_Runtime_Guide.md` for the full setup flow.

## No QPU required (run this first)

These notebooks run fully local with no IBM credentials:

- `notebooks/00_local_statevector_smoke.ipynb` for Qiskit SDK reference primitives (`StatevectorSampler`).
- `notebooks/01_local_aer_smoke.ipynb` for Aer primitives (`SamplerV2`/`EstimatorV2`) plus transpilation to an `AerSimulator` target.

`notebooks/03_runtime_local_testing_mode.ipynb` additionally offers Runtime local
testing with a fake backend (`SamplerV2(mode=fake_backend)`) after the optional
install: `python -m pip install -r requirements-runtime.txt`.

This is the default smoke path for reproducibility and debugging.

## IBM Runtime (optional cloud smoke test)

1. Install the optional package: `python -m pip install -r requirements-runtime.txt`.
2. Copy `.env.example` to `.env` in the repository root.
3. Fill placeholders only in `.env`:
   - `QISKIT_IBM_TOKEN=...`
   - `QISKIT_IBM_INSTANCE=...`
   - `QISKIT_IBM_CHANNEL=ibm_quantum_platform`
4. Legacy aliases (`API_KEY`, `INSTANCE`, `CHANNEL`) are also accepted for compatibility.
5. Never commit `.env` or real credentials.
6. Keep the process flag `QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE` unset for offline work and read-only account verification. A separately authorized legacy cloud smoke run requires the exact process value `1`. Both cloud notebooks check the flag before account access and submission. A value in `.env` has no effect on this flag.
7. Use current IBM Quantum Platform and docs at <https://quantum.cloud.ibm.com/docs/>.

The helper reads the repository-root `.env` regardless of the notebook working
directory. Nonempty process variables take priority over file values, including
legacy aliases. Parsing leaves the process environment unchanged and treats
`${...}` literally. Local classroom validation never initializes the IBM service.

The runtime notebook:

- initializes `QiskitRuntimeService` with an explicit token and instance from the process environment or repository-root `.env`,
- discovers candidates with `service.backends(simulator=False, operational=True, min_num_qubits=5)`,
- selects a target with `service.least_busy(...)`,
- submits a minimal `SamplerV2` job in job mode,
- prints backend name, job ID, status, and a bitstring preview.

Backend inventories and names change over time; this repo intentionally avoids hardcoded backend names and uses `least_busy()` for robustness.

## Automation

- Classroom validation: `python scripts/validate_classroom.py` retains the original
  eight notebooks; `--profile all` also includes three guided and two intro lessons.
- Original local smoke test: `bash scripts/smoke_local.sh`.
- CI retains the local smoke path (`00` and `01`) and runs offline unit tests,
  classroom preflight, Grover, QFT, QPE, HHL, Shor, three guided lessons, and two intro lessons
  under the all profile on main pushes and pull requests.
- Required workflows now use workflow-level concurrency and `merge_group`
  triggers so checks stay reusable with merge queues.
- Dependency review runs by default on public repos; private copies can enable
  the same workflow after GitHub Code Security or GHAS is available by setting
  `ENABLE_DEPENDENCY_REVIEW=true`.
- Reproducible CI-style dependency install: `python -m pip install -r requirements-ci.txt`
- Optional local hooks:

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```

See `CHANGELOG.md` for release history, `SECURITY.md` for vulnerability reporting,
`CONTRIBUTING.md` for contribution workflow, and `CODE_OF_CONDUCT.md` for community standards.

## Optional GPU smoke

`notebooks/04_aer_gpu_smoke.ipynb` checks for Aer GPU support and runs a small GPU simulation if available. The GPU leg skips when Aer reports only other devices. Device discovery and advertised GPU execution errors fail the smoke test.

See the [environment decision](teaching/phys3810-fa2026/ENVIRONMENT.md) and
[validation report](teaching/phys3810-fa2026/VALIDATION.md) for exact tested
versions and platform limits, and the [Grover validation](teaching/phys3810-fa2026/GROVER_VALIDATION.md)
for the first algorithm milestone. Releases records previously published versions.
