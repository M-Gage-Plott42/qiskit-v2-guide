"""Owner-operated launch and recovery for the priced Open Plan Bell pilot."""

import argparse
from contextlib import closing
from datetime import UTC, datetime
from getpass import GetPassWarning, getpass
import http.client
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlencode
import warnings

from scripts.check_ibm_authentication import RUNTIME_VERSION, ReadinessError, read_open_instance
from src.hardware_benchmarking.physical_bell import recover_bell, scoped_runtime_client, verified_binding
from src.hardware_benchmarking.physical_campaign import (
    AcknowledgementUnknown,
    CampaignError,
    CampaignLedger,
    DISPATCH_PHASES,
    ID_PATTERN,
    MICRO_RU,
    approval_proposal,
    dispatch_approved_bell,
    load_manifest,
    read_attempt_status,
    ru_units,
    save_manifest,
    timestamp,
)
from src.hardware_benchmarking.physical_incident import collect_incident, collect_sdk_incident
from src.hardware_benchmarking.physical_listing import collect_listing
from src.hardware_benchmarking.physical_keyring import enroll_credentials, saved_credentials, validate_credentials


STATE_DIRECTORY = Path.home() / ".local/state/qiskit-hardware-research"


def _credentials(plan: dict, *, use_keyring: bool = False) -> tuple[str, str]:
    if use_keyring:
        return saved_credentials(plan)
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        key = getpass("IBM Quantum API key (hidden): ")
        crn = getpass("Exact Open instance CRN (hidden): ")
    return validate_credentials(plan, key, crn)


def _iam_token(key: str) -> str:
    """Get an ephemeral IAM credential without logging the request or response."""
    body = urlencode({"grant_type": "urn:ibm:params:oauth:grant-type:apikey", "apikey": key})
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    try:
        with closing(http.client.HTTPSConnection("iam.cloud.ibm.com", timeout=30)) as client:
            client.request("POST", "/identity/token", body=body, headers=headers)
            response = client.getresponse()
            if response.status == 200:
                raw = response.read(65_537)
                if len(raw) <= 65_536:
                    data = json.loads(raw)
                    token = data.get("access_token") if isinstance(data, dict) else None
                    if isinstance(token, str) and token and not any(char.isspace() for char in token):
                        return token
    except (OSError, ValueError, http.client.HTTPException):
        pass
    raise CampaignError("IBM IAM token exchange failed before workload dispatch.")


def _read_open(key, crn, reader, *, discover_backends=True):
    from qiskit_ibm_runtime import QiskitRuntimeService

    def with_safe_errors(service, backends):
        try:
            return reader(service, backends)
        except CampaignError as error:
            raise ReadinessError(str(error)) from None

    return read_open_instance(key, crn, QiskitRuntimeService, with_safe_errors, discover_backends=discover_backends)


def _load_plan(digest: str) -> dict:
    plan = load_manifest(STATE_DIRECTORY, digest)
    if (plan.get("scope") != "open_plan_candidate" or plan.get("stage") != "bell"
            or plan.get("expanded_executions") != 768 or plan.get("runtime_version") != RUNTIME_VERSION):
        raise CampaignError("Use a priced 768-execution Bell proposal for an explicit Open instance.")
    return plan


def _describe(plan, digest, proposal_hash=None) -> None:
    price = plan["pricing"]
    print(f"Bell Z, Bell X and X-on-q0 control on {plan['target']['backend']} · 256 shots each")
    print(f"Manifest {digest}")
    if proposal_hash is not None:
        print(f"Bell-only proposal {proposal_hash}")
    print(f"Model {price['nominal_seconds']:.4f} s nominal / {price['sensitivity_seconds']:.4f} s sensitivity")
    print("The Bell reservation is 0.25 RU and the temporary reserve is 0.50 RU.")


def _status(args) -> None:
    attempt = read_attempt_status(STATE_DIRECTORY, args.manifest)
    if attempt is None:
        print("No dispatch attempt is recorded for this manifest.")
        return
    if attempt["disposition"] == "not_admitted":
        print("Reservation closed with separately approved IBM evidence of nonadmission.")
    elif attempt["usage"] is None:
        print(f"Open Bell reservation: {attempt['reserved'] / MICRO_RU:.2f} RU.")
    else:
        print(f"Final reconciled usage: {attempt['usage'] / MICRO_RU:.6f} RU.")
    if attempt["job_verified"]:
        print("A verified private job ID is saved.")
    elif attempt["job_id"] or attempt["candidates"]:
        print("Private candidate job IDs are saved. Recovery must verify the workload before binding.")
    else:
        print("No IBM job ID was saved.")
    if attempt["outcome"] is not None:
        print(f"Saved outcome: {attempt['outcome']}.")
    diagnostic = attempt["diagnostic"]
    if diagnostic and diagnostic.get("attempted_at"):
        print(f"Local reservation time: {diagnostic['attempted_at']}.")
    if diagnostic and diagnostic["phase"] in DISPATCH_PHASES:
        detail = DISPATCH_PHASES[diagnostic["phase"]]
        if diagnostic["http_status"] is not None:
            detail += f" (HTTP {diagnostic['http_status']})"
        print(f"Dispatch diagnostic: {detail}.")
    elif not attempt["job_id"]:
        print("The original HTTP outcome was not recorded.")
    if args.show_private_tag:
        print(f"Private recovery tag: {attempt['tag']}")
    if attempt["usage"] is None and attempt["disposition"] is None:
        print("Use recover with this manifest. Do not repeat submit.")


def _diagnose(args, plan) -> None:
    attempt = read_attempt_status(STATE_DIRECTORY, args.manifest)
    if attempt is None or attempt["disposition"] is not None:
        raise CampaignError("Use the original manifest for an existing open attempt.")
    saved_time = (attempt["diagnostic"] or {}).get("attempted_at")
    attempt_time = args.attempt_at or saved_time
    if not attempt_time:
        attempt_time = input("Approximate original attempt time (ISO 8601 with offset, e.g. 2026-01-15T19:30:00-05:00): ")
    center = timestamp(attempt_time.strip())
    key, crn = _credentials(plan, use_keyring=args.keyring)
    time_source = "local_reservation" if attempt_time == saved_time else "operator_estimate"

    def reader(service, _backends):
        if args.direct_rest:
            return collect_incident(plan, attempt, crn, _iam_token(key), center, time_source=time_source)
        return collect_sdk_incident(plan, attempt, crn, service, center, time_source=time_source)

    report = _read_open(
        key, crn, reader, discover_backends=False,
    )
    report_path = save_manifest(STATE_DIRECTORY / "incidents", report)
    print(f"Private incident report saved to {report_path}.")
    print(f"Candidates: {report['candidate_count']}. Correlating IDs in report: {len(report['matching_job_ids'])}.")
    if (not report["jobs_listing_complete"] or not report.get("workloads_listing_complete", True)
            or report.get("jobs_without_comparable_tags") or report.get("detail_limit_reached")
            or any("failure" in receipt for receipt in report["responses"])):
        print("Some evidence is incomplete. See the coverage and operation receipts in the private report.")
    print("This diagnostic cannot establish rejection or close the reservation. Keep the report private.")


def _close_not_admitted(args, ledger) -> None:
    evidence = load_manifest(STATE_DIRECTORY / "incidents", args.evidence)
    phrase = f"CLOSE NOT_ADMITTED {args.evidence}"
    print("Proceed only with a reviewed IBM response or audit event confirming this attempt created no job and used no RUs.")
    if input(f"Type {phrase} to authorize: ").strip() != phrase:
        raise CampaignError("The exact nonadmission closure approval was not entered.")
    ledger.close_not_admitted(args.manifest, evidence, args.evidence, datetime.now(UTC))
    print("Recorded not_admitted. The original attempt and evidence were retained.")


def _submit(args, plan, proposal, ledger) -> None:
    if ledger.find_attempt(args.manifest) is not None:
        raise CampaignError("This Bell manifest already has a ledger attempt. Run recover.")
    _describe(plan, args.manifest, args.proposal)
    remaining = ru_units(input("Fresh remaining regular Open RUs from the Instances dashboard: ").strip(), reserve=False)
    if remaining < plan["reserve_micro_ru"] + proposal["temporary_reserve_micro_ru"]:
        raise CampaignError("The Bell allocation plus the reserve requires at least 0.75 regular RU.")
    observed_at = datetime.now(UTC).isoformat()
    phrase = f"SUBMIT {args.proposal}"
    print("This approves one physical Bell job after the fresh Open, target and pending-workload checks.")
    if input(f"Type {phrase} to authorize: ").strip() != phrase:
        raise CampaignError("The exact Bell authorization was not entered.")
    key, crn = _credentials(plan, use_keyring=args.keyring)

    def recheck(service, backends):
        matches = [backend for backend in backends if backend.name == plan["target"]["backend"]]
        if len(matches) != 1:
            raise CampaignError("The priced backend is not uniquely available. Prepare a new proposal.")
        client = scoped_runtime_client(service, crn)
        binding = verified_binding(matches[0], crn, plan, datetime.now(UTC))

        def read_pending(paging):
            scoped_runtime_client(service, crn, expected=client)
            try:
                return client.jobs_get(limit=1, skip=paging["offset"], pending=True, include_mocks=False), {}
            except Exception:
                return None, {}
            finally:
                scoped_runtime_client(service, crn, expected=client)

        pending, coverage = collect_listing(read_pending, crn, page_size=1, page_limit=1)
        if coverage != "complete" or pending:
            raise CampaignError("Zero pending workloads could not be verified on the Open instance.")
        return binding

    bearer = _iam_token(key)
    binding = _read_open(key, crn, recheck)
    quota = {
        "instance_fingerprint": plan["instance_fingerprint"],
        "remaining_regular_micro_ru": remaining,
        "pending_workloads": 0,
        "checked_at": observed_at,
    }
    attempt = dispatch_approved_bell(
        ledger, plan, proposal, args.proposal, binding, quota, crn, bearer, datetime.now(UTC),
    )
    print(f"IBM acknowledged the Bell request. Private candidate job ID {attempt['id']} was saved before polling.")
    print("Use recover with the same manifest to check it. Keep the job ID private.")


def _recover(args, plan, ledger) -> None:
    attempt = ledger.attempt(args.manifest)
    support_candidate_id = None
    if args.support_candidate:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            support_candidate_id = getpass("One job ID identified by IBM support (hidden): ")
        if not ID_PATTERN.fullmatch(support_candidate_id):
            raise CampaignError("Supply one valid private job ID identified by IBM support.")
    key, crn = _credentials(plan, use_keyring=args.keyring)
    charge = None
    if args.reconcile:
        job_id = attempt["job_id"]
        if not attempt["job_verified"] or not job_id or attempt["result"] is None:
            raise CampaignError("Recover the terminal result before reconciling the dashboard charge.")
        print(f"Match private job ID {job_id} in the Workloads dashboard before confirming usage.")
        if input("Full job ID from the matched dashboard row (private): ").strip() != job_id:
            raise CampaignError("The dashboard job ID differs from the ledger.")
        charge = input("Final billed RU shown for that job, with its displayed decimals: ").strip()

    status = _read_open(
        key, crn,
        lambda service, _backends: recover_bell(
            ledger, plan, service, crn, charge, as_displayed=args.reconcile,
            support_candidate_id=support_candidate_id,
        ),
        discover_backends=False,
    )
    attempt = ledger.attempt(args.manifest)
    print(f"Private job ID {attempt['job_id']}")
    if status in ("waiting_for_terminal_result_incomplete", "result_saved_listing_incomplete"):
        print("Recovery coverage is incomplete. The reservation must stay open pending further evidence.")
    if status in ("waiting_for_terminal_result", "waiting_for_terminal_result_incomplete"):
        print("Workload has not reached a terminal state. Return to recover after the dashboard shows completion.")
        return

    result = json.loads(attempt["result"])
    print(f"Saved outcome {result['outcome']}")
    for name, details in result["measurements"].items():
        print(f"{name} ({details['shots']} shots) {details['counts']}")
    if "summary" in result:
        summary = result["summary"]
        print(f"ZZ {summary['zz']:.6f} · XX {summary['xx']:.6f} · control 01 {summary['control_01_fraction']:.6f}")
        print(f"Fidelity lower-bound estimate {summary['fidelity_lower_bound_estimate']:.6f} · "
              f"per-state 95% lower limit {summary['fidelity_lower_confidence_bound_95']:.6f}")
    if attempt["usage"] is None:
        print("Reservation remains open. Run recover --reconcile once the matched dashboard charge is final.")
    else:
        print(f"Final reconciled usage {attempt['usage'] / MICRO_RU:.6f} RU.")
        if attempt["usage"] > attempt["reserved"] or result["outcome"] != "control_passed":
            print("Further execution is blocked pending review of the preserved outcome or overrun.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("inspect", "status", "enroll-keyring", "submit", "recover", "diagnose", "close-not-admitted"):
        sub = commands.add_parser(command)
        sub.add_argument("--manifest", required=True, help="full SHA-256 from the private manifest filename")
        if command in ("inspect", "submit"):
            sub.add_argument("--proposal", required=True, help="full SHA-256 from the private Bell-only proposal")
        if command == "status":
            sub.add_argument("--show-private-tag", action="store_true", help="show the private recovery tag locally")
        if command == "recover":
            sub.add_argument("--reconcile", action="store_true", help="confirm the dashboard charge for the recovered job")
            sub.add_argument("--support-candidate", action="store_true", help="prompt privately for one IBM support job ID")
        if command == "diagnose":
            sub.add_argument("--attempt-at", help="override the incident window center with an ISO 8601 time and offset")
            sub.add_argument("--direct-rest", action="store_true", help="use the comparative GET-only REST diagnostic")
        if command == "close-not-admitted":
            sub.add_argument("--evidence", required=True, help="digest of the privately reviewed IBM evidence record")
        if command in ("submit", "recover", "diagnose"):
            sub.add_argument("--keyring", action="store_true", help="read the exact Open instance from GNOME Keyring")
    args = parser.parse_args()
    if args.command not in ("inspect", "status") and (not sys.stdin.isatty() or not sys.stdout.isatty()):
        parser.exit(1, "Use a private interactive terminal for authenticated commands.\n")
    if args.command == "status" and args.show_private_tag and not sys.stdout.isatty():
        parser.exit(1, "Use a private interactive terminal to display the recovery tag.\n")
    try:
        plan = _load_plan(args.manifest)
        if args.command in ("inspect", "submit"):
            proposal = load_manifest(STATE_DIRECTORY, args.proposal)
            if proposal != approval_proposal([plan]):
                raise CampaignError("The proposal does not bind exactly this Bell manifest and reservation.")
        if args.command == "inspect":
            _describe(plan, args.manifest, args.proposal)
            return 0
        if args.command == "status":
            _status(args)
            return 0
        if args.command == "enroll-keyring":
            enroll_credentials(plan, *_credentials(plan))
            print("Saved the credential pair for this Open instance in GNOME Keyring.")
            return 0
        if args.command == "close-not-admitted":
            _close_not_admitted(args, CampaignLedger(STATE_DIRECTORY))
            return 0
        if version("qiskit-ibm-runtime") != RUNTIME_VERSION:
            raise CampaignError("Use the pinned research Runtime environment.")
        if args.command == "diagnose":
            _diagnose(args, plan)
            return 0
        if args.command == "submit":
            _submit(args, plan, proposal, CampaignLedger(STATE_DIRECTORY))
        else:
            if read_attempt_status(STATE_DIRECTORY, args.manifest) is None:
                raise CampaignError("Recovery requires the original private ledger and a reserved attempt.")
            _recover(args, plan, CampaignLedger(STATE_DIRECTORY, create=False))
    except PackageNotFoundError:
        parser.exit(1, "Use the pinned research Runtime environment.\n")
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        parser.exit(1, "Interrupted. Use recover if you already confirmed a submission.\n")
    except AcknowledgementUnknown as error:
        parser.exit(1, f"{error} Use recover with the same manifest.\n")
    except (CampaignError, ReadinessError) as error:
        parser.exit(1, f"{error}\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Private state access failed. Use recover if dispatch might have started.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
