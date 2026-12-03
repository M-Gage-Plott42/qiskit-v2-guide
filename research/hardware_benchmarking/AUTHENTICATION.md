# Read-only IBM Quantum access check

The account owner reports dashboard-level Open Plan readiness. The local demo and its tests use simulators. The optional manual check verifies read-only SDK access to one explicit instance. Its network path remains untested with live credentials.

## Recovery and private entry

1. Open the IBM Quantum dashboard directly in a trusted browser. Select the `us-east` Open instance and copy its full Cloud Resource Name (CRN) from **Instances**. Recover the existing API key from your private store. If the key is unavailable, follow IBM's key-management instructions. Use the exact CRN so access does not depend on an instance display name or saved account. [Initialize the IBM Quantum account](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/initialize-account) · [Create and manage instances](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-platform/instances)
2. In a private terminal, activate the optional research environment from the [demo setup](README.md). Leave the legacy hardware opt-in unset. Run the following command manually. Enter the key and CRN at the two hidden prompts. Keep both values out of shell arguments, notebook cells, saved outputs, chat, and the checkout. If hidden entry is unavailable, use a private terminal with working input control.

   ```bash
   unset QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE
   python -m scripts.check_ibm_authentication --authenticate
   ```

3. A successful report gives only an Open-instance confirmation and the number of operational physical backends returned for it. Any failure is reported without a credential-bearing SDK message. If it fails, return to the dashboard and verify that the key and exact CRN were copied from the same account and that IBM lists the instance as Open. Running the command without `--authenticate` is an offline check that reads no credentials.

The check uses the repository's pinned Runtime 0.51.0 and explicitly scopes discovery to the supplied CRN. It confirms the active instance before and after discovery and rejects missing, duplicate or non-Open instance metadata. Its network calls may retrieve account and backend metadata. It creates no saved account or workload. [Pinned Runtime implementation](https://github.com/Qiskit/qiskit-ibm-runtime/blob/0.51.0/qiskit_ibm_runtime/qiskit_runtime_service.py)

## Quota and later pilot approval

Immediately before a separately authorized launch, re-open **Instances** and **Workloads** for the verified Open instance. Recheck the regular rolling allocation, usage, remaining quota and pending workloads. Record the timestamp and units privately. For standard QPU compute, 1 RU equals 60 QPU seconds. If 10.00 regular RUs remain, the plan retains a 360-second campaign ceiling and a 240-second reserve. If less remains, use the prospective protocol's more conservative allowance and stop if a fresh reading or pending reservation is unresolved. Confirm target availability and recalibrate the workload cost from current target timing. [IBM Open Plan and resource units](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-platform/plans-overview) · [Pilot quotas and submission gates](EXPERIMENT_PROTOCOL.md#future-hardware-stages)

Read-only success verifies current SDK access and candidate backend visibility. A physical pilot still requires explicit owner approval linked to the verified instance, selected backend, manifest digest and estimated ceiling, plus the submission, deduplication, transport and accounting controls in the protocol. Store any future private ledger outside the checkout and restrict its permissions to the account owner.

## Offline regression

Run `python -m unittest -v tests.test_check_ibm_authentication` from the repository root. Its synthetic values and mocked service exercise the opt-in, hidden input, explicit instance binding, fail-closed paths and output redaction. The test can run in the classroom environment.
