# Staged physical research campaign

## Current Bell incident status

The pilot attempted from `5552069` reached the dispatch boundary without a usable acknowledgement. That version retained the private reservation and tag. The original HTTP outcome is unavailable. The **0.25 RU reservation remains open in the local ledger**. Job admission, execution, and billed usage are unconfirmed. Preserve the original private files and do not resubmit.

The operator's SDK recovery lookup and exact-tag dashboard search found no visible match. A subsequent time-window diagnostic verified the Open instance through the SDK and then attempted five direct REST reads. The instance, jobs, workloads, tags, and instance usage endpoints all returned HTTP 403. The retained receipts had no recognized IBM error code or correlation header under the capture rules used at the time. Both listings were incomplete, so the reported zero candidate count reflects the denied reads. The component that returned the 403s and the original submission outcome remain unknown.

The December 9 SDK-native diagnostic used the original manifest, enrolled credential and original two-hour search window. Its exact-instance jobs listing completed with zero jobs or candidates. The SDK also returned aggregate instance usage. A separate direct REST comparison in the same window returned HTTP 403 on each of the five reads. Use the SDK receipts for job visibility and aggregate usage. Admission and job-specific billing for the original request remain unknown.

If audit events were already routed at the time, inspect the existing IBM Cloud Logs destination for `quantum-computing.job.create` in the saved window. If that evidence is unavailable or inconclusive, ask IBM to trace the original request privately. Confirm the account subtype before using IBM Cloud Support Center under Quantum Compute. IBM lists Open Plan support for non-Trial accounts. Keep the reservation open pending verified job evidence or separately approved authoritative evidence of nonadmission. [IBM audit events](https://eu-de.quantum.cloud.ibm.com/docs/en/guides/observability-runtime-rest) · [IBM Quantum support](https://quantum.cloud.ibm.com/docs/en/guides/support)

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

### Optional GNOME Keyring

Use a private GNOME desktop terminal with a password-protected, unlocked default keyring. In the pinned research environment, install the optional Secret Service support once. Set `manifest` to the full digest from a previously priced Open-instance Bell JSON filename. Its calibration may be expired because enrollment only uses its instance binding.

```bash
python -m pip install -r requirements-keyring.txt
python -m scripts.run_physical_bell enroll-keyring --manifest "$manifest"
python -m scripts.plan_physical_campaign --discover --keyring-manifest "$manifest"
```

Enrollment takes the key and CRN at hidden prompts and stores both in one Secret Service item. It performs no IBM calls. Discovery refreshes the target and writes a fresh manifest and proposal. Update both digest variables from that output. Add `--keyring` to `submit`, `recover`, or `diagnose` to use the stored pair. Retrieval checks the CRN against the selected manifest. Missing, ambiguous or locked entries stop the command. The exact `SUBMIT` confirmation and all submission gates still apply. [Secret Service specification](https://specifications.freedesktop.org/secret-service/latest/)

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

The IBM dashboard shows available quota and workload status. The repository's owner-operated terminal command submits the Bell job. Its dispatch and recovery paths have local wire and mock validation. A recovered physical pilot is needed to verify IBM admission, results, and billed usage.

### 1. Inspect the priced Bell workload

From the repository root, use the same private directory created by the planner. Set the two variables to the **full** SHA-256 values from the manifest and proposal filenames, omitting `.json`.

```bash
source artifacts/venv-research-runtime/bin/activate
unset QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE
manifest='PASTE_THE_FULL_BELL_MANIFEST_DIGEST'
proposal='PASTE_THE_FULL_BELL_PROPOSAL_DIGEST'
python -m scripts.run_physical_bell inspect --manifest "$manifest" --proposal "$proposal"
```

Inspection checks the private files and prints the bound target, allocation and timing estimates without authenticating. Confirm the displayed quote covers Bell Z, Bell X and X-on-q0, with 256 shots each.

### 2. Approve and submit one pilot

Refresh **Instances** and read the remaining regular RUs for the same Open instance. In **Workloads** (the **View all** link beside recent workloads), check for queued or running work on that instance. The code also checks pending workloads through the bound instance. At least 0.75 regular RU must remain.

```bash
python -m scripts.run_physical_bell submit --manifest "$manifest" --proposal "$proposal"
```

Enter the fresh RU reading, then type the exact `SUBMIT <full proposal digest>` shown by the command to approve one job. Enter the API key and CRN only when the terminal hides input. The command revalidates the Open instance, target, circuit payload and pending status before attempting one POST. If fresh validation detects a changed target, return to read-only discovery for a new quote. Record the returned job ID privately.

The quota observation and binding must be within five minutes of dispatch. Recompilation compares the prepared circuit identities, settings and timing to the priced manifest. The scoped SDK client must return an empty pending-workload page with count and offset both zero. An incomplete response or a changed client or instance blocks dispatch.

The SQLite ledger uses an immediate transaction and a unique manifest key to write a reservation, UTC time and correlation tag before the single job POST. The transport uses direct TLS, an explicit temporary bearer token, the exact instance CRN and API version 2026-04-15. The connection and send timeout is 30 seconds. The response timeout is 900 seconds, aligned with pinned Runtime 0.51.0. There is one POST with no retry or redirect. A returned ID is recorded as a candidate. An optional SDK calibration ID is carried when it is part of the priced target and approved payload. The tag correlates the attempt with a later lookup. [Job REST contract](https://quantum.cloud.ibm.com/docs/en/api/qiskit-runtime-rest/tags/jobs)

### 3. Recover, then reconcile the billed charge

After an unresolved acknowledgement or interruption, keep the same manifest. Check the local reservation, then look up the attempt through the authorized Open instance. With GNOME Keyring enrolled, use the following commands.

```bash
python -m scripts.run_physical_bell status --manifest "$manifest"
python -m scripts.run_physical_bell recover --keyring --manifest "$manifest"
```

Omit `--keyring` to enter the credential pair at hidden prompts. `status` uses only the local ledger. It can report a saved HTTP status and the phase that failed. Records from earlier versions may lack that evidence. Add `--show-private-tag` to `status` in a private terminal if you need the correlation tag for a workload lookup.

`recover` reads known job IDs directly on the exact Open instance and searches that instance by tag. The tag listing checks page counts, offsets, distinct IDs and forward progress. IDs discovered in the listing also require exact-instance direct verification. When the listing contradicts a direct 404, recovery records the contradiction and requires a fresh successful direct read. Direct recovery can verify a known ID even when the tag listing fails. Add `--support-candidate` to enter one ID supplied by IBM support at a hidden prompt. The ledger retains it as an observation and applies the same instance, job ID, tag, target, Executor program and payload checks before binding it. The scoped SDK session preserves the original wire JSON for comparison before the SDK's automatic Executor payload conversion. If QPY bytes differ, recovery requires identical wire settings outside the circuit encoding and compares the decoded circuit fingerprints and layouts.

Recovery rechecks every recorded candidate ID, including IDs from earlier tag listings. A later omission or direct 404 leaves that candidate unresolved. Settlement requires a complete listing and direct evidence for each candidate. The ledger retains conflicting candidates and sanitized listing failures. Incomplete coverage can coexist with a verified job and a saved terminal result, and it keeps billing reconciliation blocked. This includes a tag listing that omits the verified job. Recovery checks the active client and exact job binding around each result and metrics read before writing the corresponding data to the ledger. An ambiguous match keeps the reservation open. Do not repeat `submit` or replace the manifest. If the workload is running, run `recover` after it reaches a terminal state. Keep the tag and job IDs private.

After recovering the terminal result and locating its final dashboard charge, run:

```bash
python -m scripts.run_physical_bell recover --manifest "$manifest" --reconcile
```

Enter the full private job ID and the billed RU value exactly as shown. The ledger records the final API charge, checking agreement at the dashboard's displayed precision. A pending zero retains the reservation. Terminal failures and malformed or unavailable results can be billed separately and remain failed scientific prerequisites. An overrun or failed control stops progression. Keep the ledger outside the checkout. [IBM Workloads and monitoring](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/monitor-job) · [IBM usage migration](https://quantum.cloud.ibm.com/docs/en/guides/migrate-to-resource-units)

### 4. Collect read-only evidence for an unresolved attempt

```bash
python -m scripts.run_physical_bell diagnose --keyring --manifest "$manifest"
```

Run this on the operator's original private state with the pinned Runtime environment. For an older reservation without a timestamp, enter the approximate **original** attempt time with its time-zone offset. The default uses the verified SDK transport and reads up to 20 pages of 50 jobs within one hour on either side. It lists by time without a tag filter, compares the tag and saved IDs locally, and reports the listing coverage separately from any candidate count. It verifies the active Open instance around each page and `service.usage()` call. The usage report preserves the returned accounting period and separate seconds and RU fields.

Add `--direct-rest` for a separate comparative report. That path uses an IAM token exchange and GET requests to the direct REST endpoints, including workload pages and selected candidate details. Both modes validate listing counts, instance fields, and timestamps within the requested window. The workload listing also checks cursor progress. SDK reads reject replacement of the verified client. Both transports can capture bounded trace and edge IDs and classify the content type. The direct REST path can extract allowlisted numeric error codes. Historical dispatch metadata is filtered when exported, and backend or program text is summarized by matching criteria. Both modes write owner-only reports and leave the campaign ledger intact. The reports omit credentials, raw parameters and freeform response bodies. The same-window SDK and direct REST observations above establish a transport difference for the tested reads. Its cause remains unverified. [Pinned Runtime service](https://github.com/Qiskit/qiskit-ibm-runtime/blob/0.51.0/qiskit_ibm_runtime/qiskit_runtime_service.py#L1206-L1336) · [Job endpoints](https://quantum.cloud.ibm.com/docs/en/api/qiskit-runtime-rest/tags/jobs) · [Instance usage](https://quantum.cloud.ibm.com/docs/en/api/qiskit-runtime-rest/tags/instances)

Empty listings and aggregate instance usage do not establish nonadmission. If the account already routed audit events before the attempt, look for `quantum-computing.job.create` around the original time in IBM Cloud Logs. If that evidence is unavailable or inconclusive, ask IBM support to trace the private tag and confirm whether a job was created or RUs were consumed. [IBM audit events](https://eu-de.quantum.cloud.ibm.com/docs/en/guides/observability-runtime-rest) · [IBM support](https://quantum.cloud.ibm.com/docs/en/guides/support)

The separate `close-not-admitted` command requires an owner-reviewed, content-addressed private record of authoritative IBM confirmation and explicit approval of its digest. The owner must authenticate and interpret the IBM support response or audit event. The command checks the record's digest, original manifest, instance fingerprint, tag, evidence source, and explicit no-workload and no-usage disposition. Conflicting saved candidates must be resolved with evidence before closure. The command retains the original attempt and records `not_admitted` without creating a job, result or charge. This disposition never satisfies a Bell prerequisite and never reopens the same manifest for dispatch.

## Local checkpoint evidence

The existing pinned Runtime environment passed dependency verification. The focused authentication, planner, transport and ledger suite passed 23 tests. A socket-pair test observed one client POST for each of a redirect, server error and lost acknowledgement. Recovery, unique durable reservations, stale bindings, payload mutation and pending usage were exercised with mocks. These checks establish client behavior. IBM job admission and recovery from an actual acknowledged request still need evidence.

The bundled FakeManilaV2 preview contained 768 executions and priced at 2.1963 seconds nominal and 6.3883 seconds in the sensitivity scenario. Those are fake-target estimates, with no current physical target or quota claim. The Research Runtime workflow commands passed 70 tests locally, including all 324 GHZ compiler replays. The classroom validator passed 278 tests and 13 fresh-kernel notebooks. Bash smoke, Ruff and the configured hooks passed. The owner-operated read-only authentication described in the acceptance record is a separate observation.

The operator CLI follow-up passed 23 focused tests, including exact confirmation, a noninteractive refusal, pending-workload refusal, duplicate prevention, and read-only recovery. The local Research Runtime workflow commands passed 80 tests and all 324 GHZ compiler replays. The classroom validator passed 288 tests and 13 fresh-kernel notebooks. The owner’s saved manifest and proposal passed offline inspection. Live submission and billed usage remain untested by these checks.

The keyring follow-up passed mocked enrollment, retrieval, lock and identity checks. The local Research Runtime workflow commands passed 93 tests, including 324 GHZ compiler replays. The classroom validator passed 300 tests and 13 fresh-kernel notebooks. Bash smoke and lint passed. The stale Bell quote was rejected before reservation. That preflight rejection preceded the unresolved dispatch described above.

The incident reconciliation independently reproduced two failure paths offline. The original `5552069` transport produced the same acknowledgement error for an HTTP rejection and an unexpected success. At `84cdd98`, a tagged candidate with an incorrect target or payload could prevent binding a later valid candidate. The follow-up tests verify candidate separation, instance-scoped recovery, GET-only diagnostics, and evidence-gated closure. A captured pinned SDK request verifies the job route, headers, settings, and decoded circuits, including the optional calibration ID and default log level. Local Research Runtime validation passed 107 tests and 324 GHZ circuit replays. Classroom validation passed 311 tests and 13 fresh-kernel notebooks. Ruff, Bash smoke and pre-commit passed. Live admission, scientific results, and final billed usage remain unverified.

The SDK diagnostic and recovery follow-up passed 71 focused tests and all 118 tests in the Research Runtime test inventory, including the 324-circuit replay test. The environment was x86-64 Ubuntu 24.04.4 on WSL2 with CPython 3.12.3, Qiskit 2.6.1, Aer 0.18.2, and Runtime 0.51.0. Dependency verification and Ruff on the changed Python files passed. Diagnostic requests were mocked, including the wire test through the pinned SDK. The offline artifact rebuild and native Windows execution were skipped for this follow-up. The original campaign state and live IBM behavior were outside this validation.

### Independent review reconciliation

The independent reviewer verified the sealed review packet for `236d78e`, passed 34 tests available in its environment, and reproduced the reported defects with synthetic fixtures. Its environment lacked Python 3.12 and Qiskit, so it exercised the extracted recovery functions with synthetic vendor types. The reviewer separately reported 118 tests, 324 circuit replays and seven offline artifact validations from the successful exact-head GitHub job. That job applies to the reviewed candidate. [Exact-head Research Runtime CI](https://github.com/M-Gage-Plott42/qiskit-v2-guide/actions/runs/47722551692/job/146313322649)

The follow-up reproduced all seven findings on `236d78e` with synthetic responses and temporary ledgers. It applied shared pagination checks to recovery and to both diagnostic transports, retained contradictory job observations, guarded result and charge persistence with exact client and job checks, and filtered receipt and historical metadata. The SDK wire fixture also verified scoped recovery of a real encoded test payload. Runtime 0.51's automatic decoding rewrites those parameters, so payload comparison uses JSON from the verified SDK session before conversion.

The focused `python -m unittest` run covered `tests.test_check_ibm_authentication`, `tests.test_physical_campaign`, `tests.test_run_physical_bell`, `tests.research_physical_smoke`, and `tests.test_physical_keyring`. All 78 tests passed. The full Research Runtime unittest inventory passed 125 tests, including the 324-circuit replay test. The reused environment was x86-64 Ubuntu 24.04.4 on WSL2 with CPython 3.12.3, Qiskit 2.6.1, Aer 0.18.2 and Runtime 0.51.0. `python -m pip check`, Ruff on the research source and changed tests, and `git diff --check` passed. The offline artifact rebuild, native Windows execution and live IBM operations were outside this validation. [Research Runtime test inventory](../../.github/workflows/research-runtime.yml)
