"""Exercise the actual operator CLI with synthetic private state and cloud boundaries."""

from copy import deepcopy
from io import StringIO
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from scripts import run_physical_bell as cli
from src.hardware_benchmarking import physical_campaign as campaign
from tests.test_physical_campaign import CRN, fixture


class OperatorTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.plan, self.binding, self.quota = fixture()
        self.plan.update(runtime_version="0.51.0", pricing={"nominal_seconds": 2.1, "sensitivity_seconds": 7.5})
        self.manifest = campaign.save_manifest(self.directory, self.plan).stem
        self.binding["manifest_sha256"] = self.manifest
        self.proposal = campaign.save_manifest(self.directory, campaign.approval_proposal([self.plan])).stem
        self.sdk_jobs = Mock(return_value=[])

    def run_cli(self, operation, *flags, inputs=(), tty=True):
        args = ["run_physical_bell", operation, "--manifest", self.manifest]
        if operation in ("inspect", "submit"):
            args.extend(["--proposal", self.proposal])
        args.extend(flags)
        backend = Mock()
        backend.name = "test-device"
        service = Mock()
        service.jobs = self.sdk_jobs
        out, errors = StringIO(), StringIO()
        with (
            patch.object(cli, "STATE_DIRECTORY", self.directory),
            patch.object(cli.sys, "argv", args),
            patch.object(cli.sys.stdin, "isatty", return_value=tty),
            patch.object(cli.sys, "stdout", out),
            patch.object(cli.sys, "stderr", errors),
            patch.object(out, "isatty", return_value=tty),
            patch.object(cli, "version", return_value="0.51.0"),
            patch("builtins.input", side_effect=inputs),
            patch.object(cli, "_credentials", return_value=("synthetic-key", CRN)) as credentials,
            patch.object(cli, "_iam_token", return_value="synthetic-bearer") as iam,
            patch.object(cli, "_read_open", side_effect=lambda _key, _crn, read, **_kwargs: read(service, [backend])) as reader,
            patch.object(cli, "verified_binding", return_value=self.binding) as verify,
            patch.object(cli, "dispatch_approved_bell", return_value={"job_id": "private-id"}) as dispatch,
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            try:
                code = cli.main()
            except SystemExit as error:
                code = error.code
        return code, out.getvalue() + errors.getvalue(), credentials, iam, reader, verify, dispatch

    def test_inspect_validates_digests_without_cloud_or_ledger(self):
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("inspect", tty=False)
        self.assertEqual(code, 0)
        self.assertIn(self.proposal, output)
        self.assertIn("256 shots each", output)
        self.assertFalse((self.directory / "campaign.sqlite3").exists())
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

    def test_tampered_private_manifest_fails_before_credentials(self):
        (self.directory / (self.manifest + ".json")).write_text("{}")
        code, output, credentials, _iam, reader, _verify, dispatch = self.run_cli("submit")
        self.assertEqual(code, 1)
        self.assertIn("expected digest", output)
        for action in (credentials, reader, dispatch):
            action.assert_not_called()

    def test_status_reports_open_reservation_without_credentials_or_private_identifiers(self):
        ledger = campaign.CampaignLedger(self.directory)
        row = ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal,
                             self.binding, self.quota, campaign.timestamp(self.binding["checked_at"]))
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("status", tty=False)
        self.assertEqual(code, 0)
        self.assertIn("Open Bell reservation: 0.25 RU", output)
        self.assertIn("original HTTP outcome was not recorded", output)
        self.assertNotIn(row["tag"], output)
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()
        ledger.record_dispatch_issue(self.manifest, campaign.AcknowledgementUnknown("raw failure", "http_status", 503))
        code, output, *_ = self.run_cli("status", "--show-private-tag", tty=False)
        self.assertEqual(code, 1)
        self.assertNotIn(row["tag"], output)
        code, output, *_ = self.run_cli("status", "--show-private-tag")
        self.assertEqual(code, 0)
        self.assertIn(row["tag"], output)
        self.assertIn("HTTP 503", output)
        self.assertNotIn("raw failure", output)

    def test_status_for_unused_manifest_does_not_create_a_ledger(self):
        code, output, *_ = self.run_cli("status", tty=False)
        self.assertEqual(code, 0)
        self.assertIn("No dispatch attempt", output)
        self.assertFalse((self.directory / "campaign.sqlite3").exists())

    def test_enrollment_requests_hidden_credentials_without_cloud_or_ledger(self):
        with patch.object(cli, "enroll_credentials") as enroll:
            code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("enroll-keyring")
        self.assertEqual(code, 0)
        credentials.assert_called_once_with(self.plan)
        enroll.assert_called_once_with(self.plan, "synthetic-key", CRN)
        self.assertIn("Saved the credential pair", output)
        self.assertNotIn("synthetic-key", output)
        self.assertFalse((self.directory / "campaign.sqlite3").exists())
        for action in (iam, reader, dispatch):
            action.assert_not_called()

    def test_keyring_mode_uses_the_saved_pair_without_hidden_prompts(self):
        with (
            patch.object(cli, "getpass", side_effect=AssertionError("unexpected prompt")),
            patch.object(cli, "saved_credentials", return_value=("synthetic-key", CRN)) as saved,
        ):
            self.assertEqual(cli._credentials(self.plan, use_keyring=True), ("synthetic-key", CRN))
        saved.assert_called_once_with(self.plan)

    def test_keyring_submission_still_needs_the_exact_confirmation(self):
        code, _output, credentials, iam, reader, _verify, dispatch = self.run_cli(
            "submit", "--keyring", inputs=("10.00", "SUBMIT wrong-proposal"),
        )
        self.assertEqual(code, 1)
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

    def test_exact_confirmation_allows_keyring_retrieval(self):
        code, _output, credentials, _iam, _reader, _verify, dispatch = self.run_cli(
            "submit", "--keyring", inputs=("10.00", f"SUBMIT {self.proposal}"),
        )
        self.assertEqual(code, 0)
        credentials.assert_called_once_with(self.plan, use_keyring=True)
        dispatch.assert_called_once()

    def test_noninteractive_submit_refuses_and_does_not_load_credentials(self):
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("submit", tty=False)
        self.assertEqual(code, 1)
        self.assertIn("private interactive terminal", output)
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

    def test_below_quota_or_wrong_confirmation_never_opens_cloud(self):
        for inputs in (("0.74",), ("10.00", "SUBMIT a-different-proposal")):
            with self.subTest(inputs=inputs):
                code, _output, credentials, iam, reader, _verify, dispatch = self.run_cli("submit", inputs=inputs)
                self.assertEqual(code, 1)
                for action in (credentials, iam, reader, dispatch):
                    action.assert_not_called()

    def test_pending_or_unavailable_pending_information_blocks_dispatch(self):
        for pending in ([object()], None):
            with self.subTest(pending=pending):
                self.sdk_jobs.return_value = pending
                code, output, *_other, dispatch = self.run_cli("submit", inputs=("10.00", f"SUBMIT {self.proposal}"))
                self.assertEqual(code, 1)
                self.assertIn("Zero pending workloads", output)
                dispatch.assert_not_called()
        self.sdk_jobs.assert_called_with(limit=1, instance=CRN, pending=True, include_mocks=False)

    def test_exact_confirmation_and_fresh_target_reach_one_guarded_dispatch(self):
        code, output, credentials, iam, reader, verify, dispatch = self.run_cli(
            "submit", inputs=("10.00", f"SUBMIT {self.proposal}"),
        )
        self.assertEqual(code, 0)
        for action in (credentials, iam, reader, verify, dispatch):
            action.assert_called_once()
        _ledger, plan, proposal, approval, binding, quota, crn, _bearer, _now = dispatch.call_args.args
        self.assertEqual(plan, self.plan)
        self.assertEqual(proposal, campaign.approval_proposal([self.plan]))
        self.assertEqual(approval, self.proposal)
        self.assertEqual(binding, self.binding)
        self.assertEqual(quota["pending_workloads"], 0)
        self.assertEqual(quota["remaining_regular_micro_ru"], 10_000_000)
        self.assertEqual(crn, CRN)
        self.assertIn("saved before polling", output)
        self.assertNotIn("synthetic-key", output)

    def test_already_attempted_manifest_routes_to_recovery_before_credentials(self):
        ledger = campaign.CampaignLedger(self.directory)
        ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal,
                       self.binding, self.quota, campaign.timestamp(self.binding["checked_at"]))
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("submit")
        self.assertEqual(code, 1)
        self.assertIn("Run recover", output)
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

    def test_dashboard_reconcile_requires_the_private_ledger_job_id_and_is_read_only(self):
        plan = deepcopy(self.plan)
        ledger = campaign.CampaignLedger(self.directory)
        ledger.reserve(plan, campaign.approval_proposal([plan]), self.proposal,
                       self.binding, self.quota, campaign.timestamp(self.binding["checked_at"]))
        ledger.record_acknowledgement(self.manifest, "private-id")
        ledger.save_result(self.manifest, "private-id", {
            "source": "physical_qpu", "manifest_sha256": self.manifest, "outcome": "control_failed", "measurements": {},
        })
        with patch.object(cli, "recover_bell", return_value="result_saved_usage_pending") as recover:
            code, output, _credentials, iam, reader, _verify, dispatch = self.run_cli(
                "recover", "--reconcile", inputs=("different-id",),
            )
            self.assertEqual(code, 1)
            self.assertIn("differs from the ledger", output)
            recover.assert_not_called()
            reader.assert_not_called()
            dispatch.assert_not_called()
            iam.assert_not_called()
            code, output, _credentials, iam, reader, _verify, dispatch = self.run_cli(
                "recover", "--reconcile", inputs=("private-id", "0.03"),
            )
            self.assertEqual(code, 0)
            recover.assert_called_once()
            self.assertEqual(recover.call_args.args[-1], "0.03")
            self.assertEqual(recover.call_args.kwargs, {"as_displayed": True})
            self.assertIn("control_failed", output)
            reader.assert_called_once()
            self.assertEqual(reader.call_args.kwargs, {"discover_backends": False})
            dispatch.assert_not_called()
            iam.assert_not_called()


class DashboardChargeTests(unittest.TestCase):
    def test_rounded_dashboard_display_keeps_precise_final_ru_and_rejects_pending(self):
        with TemporaryDirectory() as tmp:
            ledger = campaign.CampaignLedger(Path(tmp))
            plan, binding, quota = fixture()
            when = campaign.timestamp(binding["checked_at"])
            proposal = campaign.approval_proposal([plan])
            attempt = ledger.reserve(plan, proposal, campaign.manifest_digest(proposal), binding, quota, when)
            digest = attempt["manifest"]
            ledger.record_acknowledgement(digest, "private-id")
            ledger.save_result(digest, "private-id", {
                "source": "physical_qpu", "manifest_sha256": digest, "outcome": "control_passed",
            })
            for status, billed, shown in (("pending", 0, "0.00"), ("complete", 0.0333333, "0.02")):
                with self.subTest(status=status, shown=shown), self.assertRaises(campaign.CampaignError):
                    ledger.settle(digest, "private-id", {"usage": {
                        "status": status, "value": billed, "unit": "resource_units",
                    }}, shown, as_displayed=True)
                self.assertIsNone(ledger.attempt(digest)["usage"])
            ledger.settle(digest, "private-id", {"usage": {
                "status": "complete", "value": 0.0333333, "unit": "resource_units",
            }}, "0.03", as_displayed=True)
            self.assertEqual(ledger.attempt(digest)["usage"], 33_334)


class IAMTests(unittest.TestCase):
    def test_token_exchange_targets_only_iam_and_redacts_failed_responses(self):
        connection = Mock()
        response = connection.getresponse.return_value
        with patch.object(cli.http.client, "HTTPSConnection", return_value=connection) as factory:
            response.status = 200
            response.read.return_value = b'{"access_token":"ephemeral-mock-token"}'
            self.assertEqual(cli._iam_token("synthetic-key"), "ephemeral-mock-token")
            factory.assert_called_once_with("iam.cloud.ibm.com", timeout=30)
            args, kwargs = connection.request.call_args
            self.assertEqual(args, ("POST", "/identity/token"))
            self.assertEqual(parse_qs(kwargs["body"]), {
                "grant_type": ["urn:ibm:params:oauth:grant-type:apikey"], "apikey": ["synthetic-key"],
            })
            response.status = 403
            with self.assertRaisesRegex(campaign.CampaignError, "failed before workload dispatch") as error:
                cli._iam_token("synthetic-key")
            self.assertNotIn("synthetic-key", str(error.exception))
