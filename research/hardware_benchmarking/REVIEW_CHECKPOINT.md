# Offline research review checkpoint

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

The proposed physical pilot remains Sampler-only with 768 executions. The active [physical campaign plan](PHYSICAL_CAMPAIGN.md) records the provisional 10-RU allocation and separates pricing from permission to execute. The earlier 360-second proposal remains historical evidence in the sealed candidate.

## Independent review of the full offline candidate

The reviewer examined `hardware-benchmarking-review-c9aba37ee172.zip` from `c9aba37ee1729eaf112270e849ed1fdd74ae5219`. The local CRC, inventory, 37 payload hashes, manifest SHA-256 and receipt SHA-256 matched the sealed delivery. All nine retained execution artifacts matched the receipt locally. Those output files were outside the reviewer's attached payload.

The review independently passed archive and syntax checks, ten mocked authentication tests, and its mathematical and synthetic-record checks. The reviewer confirmed the actual exact-head GitHub Actions run with 55 tests and 324 GHZ compiler replays. Its own CPython 3.13.5 environment lacked Python 3.12 and the pinned Qiskit stack. The fresh 35-test classroom and 55-test Runtime extraction runs remain local evidence for the sealed candidate. [Exact-head CI](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/runs/47220228391)

The report named a ZNE patch with SHA-256 `aad272c4662c0fe2209779a9ba3206064f35ae0935971c84b8ca0fb34c449a00` and a companion hash file. Only the report text was available locally. The two affected source files matched the sealed archive and exact Git blobs before editing. Each finding was reproduced against that source and corrected independently. Byte-level validation of the proposed patch and its after-file hashes remains unavailable.

- **P2-01 resolved locally.** A sealed finite ZNE record with a synthetic missing detailed uncertainty and matching marker originally passed with a finite diagnostic. The corrected status requires per-factor, ensemble and extrapolation uncertainty for that observable. Marked missing values remain representable as incomplete diagnostics.
- **P2-02 resolved locally.** A 0.01 discrepancy between the reported estimate and its zero-noise fit originally passed. The corrected validator requires the two finite fields to agree within absolute tolerance `1e-12`. The new checks preserve the case where one or both fields are unavailable and explicitly marked.
- **Bell, GHZ, Ising and resource accounting accepted.** Bell manifest compatibility, the GHZ replay, the per-state confidence bound, the mitigation counts and the Ising reference agree across the reviewed evidence. The Ising optimizer comparison used a different dense objective implementation and SciPy version, with numerical agreement and different zero-start evaluation counts.
- **Physical execution remains gated.** Independent authentication evidence consists of mock tests. A future physical pilot needs verified account access, fresh quota and target information, a priced manifest, explicit authorization, submission transport and deduplication tests, recovery, and usage reconciliation.

The original finite-valued simulation record remains compatible. A new publication proposal needs exact-head CI on the corrected revision. The sealed archives and original validation receipts retain their original identities.

### Local verification of the corrections

In the reused CPython 3.12.15 review environments with Qiskit 2.6.1, Aer 0.18.2 and optional Runtime 0.51.0, the two new regression methods produced four expected failing assertions against the original code. The patched working tree passed all seven tests in `python -m unittest -v tests.research_mitigation_smoke` and validated the unmodified sealed mitigation record. All 28 freshly simulated arm results matched the sealed estimates, diagnostics, summaries and execution accounting.

The local Research Runtime workflow commands passed 57 tests, including Bell and Ising validation and all 324 GHZ compiler replays. The classroom all-profile validator passed 268 tests and 13 fresh-kernel notebooks. Bash smoke, Ruff, pre-commit and dependency checks passed. These are local results for the corrections. GitHub's passing CI run remains associated with `c9aba37`.

## Final independent acceptance of the corrected candidate

The reviewer inspected `hardware-benchmarking-review-94d7fb7da300.zip` for `94d7fb7da30011be8bc360123cc6f035864c12f6`. The ZIP SHA-256 is `e1e10f8751e88ad58a7bed79b8412858b30023e4d205b2c2db0c3fa506017f7f` and the manifest SHA-256 is `3f86beee7c918a742ab697ee320a993df729d38926bdd9bba82b5366262dc912`. The report confirms the 38 unique ZIP entries, 37 payload hashes, 32 matching Git blobs, syntax and extraction checks. Its synthetic controls closed both ZNE findings. The locally implemented correction is the accepted one.

The reviewer subsequently obtained the exact-head Research Runtime step logs for job `144717689790`. It observed 57 passing tests, including both new ZNE regressions, 324 GHZ compilation replays and all seven result JSON validations. This is independently inspected GitHub execution evidence. The reviewer separately ran mock authentication and mathematical and validator fixtures. Its environment lacked the pinned SDK, so it did not independently rerun the extracted Qiskit experiments. The sealed receipt retains the CI-log availability observed when it was made. [Exact-head Research Runtime CI](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/runs/47236727264)

The two local receipts share seven of nine output hashes. A field-by-field comparison of the other two retained files, mitigation and fake-target Ising, found changes only in elapsed execution, simulator execution time and parameter-binding time. Their scientific fields agree. The owner reported a successful read-only check of the explicit Open instance and separately ran ten authentication mocks in the persistent environment. The live result establishes reachability. Current quota and target availability must be refreshed for submission.

The evidence supports a Linux x86-64 CPython 3.12 **offline research prerelease** tied to the sealed `94d7fb7` ZIP. Include the checksum, manifest and execution receipt plus the Bell, GHZ, mitigation and four-site Ising methods and limitations. Release notes should distinguish analytic, ideal and calibration-snapshot simulation and describe the owner-operated read-only check without private inventory. Use a distinct research prerelease tag with owner authorization. A future integration into protected main can proceed through a scoped PR at its own tested head. Physical tools and results belong to a later checkpoint.

The open repository alerts checked during the assessment refer to Tornado through 6.6.0 and Soup Sieve before 4.0.0. The candidate resolves both outside the reported vulnerable ranges at Tornado 6.6.1 and Soup Sieve 4.0. The release scope remains the verified pinned Linux environment.
