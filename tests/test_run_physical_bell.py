"""Exercise the actual operator CLI with synthetic private state and cloud boundaries."""

from copy import deepcopy
from datetime import timedelta
from io import StringIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from qiskit_ibm_runtime.api.exceptions import RequestsApiError

from scripts import run_physical_bell as cli
from src.hardware_benchmarking import physical_campaign as campaign
from src.hardware_benchmarking import physical_incident as incident
from tests.test_physical_campaign import CRN, NOW, fixture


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
        self.service = Mock()
        self.service.active_instance.return_value = CRN
        self.client = self.service._active_api_client
        self.client._instance = CRN
        self.client.jobs_get.return_value = {"count": 0, "offset": 0, "jobs": []}
        self.service.jobs.side_effect = AssertionError("high-level listing drops page metadata")

    def run_cli(self, operation, *flags, inputs=(), tty=True):
        args = ["run_physical_bell", operation, "--manifest", self.manifest]
        if operation in ("inspect", "submit"):
            args.extend(["--proposal", self.proposal])
        args.extend(flags)
        backend = Mock()
        backend.name = "test-device"
        service = self.service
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
            patch.object(cli, "dispatch_approved_bell", return_value={"id": "private-id"}) as dispatch,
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
        self.assertIn("Local reservation time", output)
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

    def test_recovery_without_original_ledger_refuses_before_credentials(self):
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("recover", "--support-candidate")
        self.assertEqual(code, 1)
        self.assertIn("original private ledger", output)
        self.assertFalse((self.directory / "campaign.sqlite3").exists())
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

    def test_diagnose_uses_keyring_and_saves_evidence_without_writing_the_ledger(self):
        ledger = campaign.CampaignLedger(self.directory)
        row = ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal,
                             self.binding, self.quota, NOW)
        before = ledger.path.read_bytes()
        report = {"candidate_count": 0, "matching_job_ids": [], "jobs_listing_complete": True,
                  "workloads_listing_complete": False, "responses": [], "detail_limit_reached": False}
        with patch.object(cli, "collect_incident", return_value=report) as collect:
            code, output, credentials, iam, reader, _verify, dispatch = self.run_cli(
                "diagnose", "--keyring", "--direct-rest",
            )
        self.assertEqual(code, 0)
        self.assertIn("Some evidence is incomplete", output)
        self.assertIn("cannot establish rejection", output)
        credentials.assert_called_once_with(self.plan, use_keyring=True)
        iam.assert_called_once_with("synthetic-key")
        reader.assert_called_once()
        self.assertEqual(reader.call_args.kwargs, {"discover_backends": False})
        collect.assert_called_once_with(self.plan, row, CRN, "synthetic-bearer", NOW, time_source="local_reservation")
        dispatch.assert_not_called()
        saved, = (self.directory / "incidents").glob("*.json")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(saved.read_bytes()), report)
        self.assertEqual(ledger.path.read_bytes(), before)

    def test_diagnose_defaults_to_sdk_without_custom_iam_or_ledger_writes(self):
        ledger = campaign.CampaignLedger(self.directory)
        ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal,
                       self.binding, self.quota, NOW)
        before = ledger.path.read_bytes()
        report = {"candidate_count": 0, "matching_job_ids": [], "jobs_listing_complete": True, "responses": []}
        with patch.object(cli, "collect_sdk_incident", return_value=report) as collect:
            code, output, credentials, iam, reader, _verify, dispatch = self.run_cli("diagnose", "--keyring")
        self.assertEqual(code, 0)
        self.assertIn("cannot establish rejection", output)
        args = collect.call_args.args
        self.assertEqual(args[:3], (self.plan, ledger.attempt(self.manifest), CRN))
        self.assertIs(args[3], self.service)
        self.assertEqual(args[4], NOW)
        credentials.assert_called_once_with(self.plan, use_keyring=True)
        reader.assert_called_once()
        iam.assert_not_called()
        dispatch.assert_not_called()
        self.assertEqual(ledger.path.read_bytes(), before)

    def test_recover_prompts_for_support_candidate_without_echoing_it(self):
        ledger = campaign.CampaignLedger(self.directory)
        ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal,
                       self.binding, self.quota, NOW)
        with (
            patch.object(cli, "getpass", return_value="support-fixture") as prompt,
            patch.object(cli, "recover_bell", return_value="waiting_for_terminal_result_incomplete") as recover,
        ):
            code, output, _credentials, iam, _reader, _verify, dispatch = self.run_cli(
                "recover", "--support-candidate", "--keyring",
            )
        self.assertEqual(code, 0)
        self.assertIn("coverage is incomplete", output)
        self.assertNotIn("support-fixture", output)
        prompt.assert_called_once()
        self.assertEqual(recover.call_args.kwargs["support_candidate_id"], "support-fixture")
        iam.assert_not_called()
        dispatch.assert_not_called()

    def test_nonadmission_cli_refuses_diagnostic_observations_even_with_confirmation(self):
        ledger = campaign.CampaignLedger(self.directory)
        ledger.reserve(self.plan, campaign.approval_proposal([self.plan]), self.proposal, self.binding, self.quota, NOW)
        evidence = campaign.save_manifest(self.directory / "incidents", {"disposition": "evidence_only"}).stem
        code, output, credentials, iam, reader, _verify, dispatch = self.run_cli(
            "close-not-admitted", "--evidence", evidence, inputs=(f"CLOSE NOT_ADMITTED {evidence}",),
        )
        self.assertEqual(code, 1)
        self.assertIn("separately approved IBM evidence", output)
        self.assertIsNone(ledger.attempt(self.manifest)["disposition"])
        for action in (credentials, iam, reader, dispatch):
            action.assert_not_called()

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
        empty = {"count": 0, "offset": 0, "jobs": []}
        for pages in (
            [None], [{"jobs": [], "offset": 0}], [{"count": 0, "jobs": []}],
            [{**empty, "count": 1}, empty], [{**empty, "offset": 41}],
            [{"count": 1, "offset": 0, "jobs": [{"id": "pending-fixture"}]}],
            [OSError("private upstream detail")],
        ):
            with self.subTest(pages=pages):
                self.client.jobs_get.reset_mock()
                self.client.jobs_get.side_effect = pages
                code, output, *_other, dispatch = self.run_cli("submit", inputs=("10.00", f"SUBMIT {self.proposal}"))
                self.assertEqual(code, 1)
                self.assertIn("Zero pending workloads", output)
                self.assertNotIn("private upstream detail", output)
                dispatch.assert_not_called()
                self.client.jobs_get.assert_called_once_with(limit=1, skip=0, pending=True, include_mocks=False)

    def test_pending_read_requires_the_original_client_and_instance(self):
        for changed in ("instance", "client"):
            with self.subTest(changed=changed):
                self.client._instance = CRN
                self.service._active_api_client = self.client
                def change_scope(**kwargs):
                    if changed == "client":
                        self.service._active_api_client = Mock(_instance=CRN)
                    else:
                        self.client._instance = "different-instance"
                    return {"count": 0, "offset": 0, "jobs": []}
                self.client.jobs_get.side_effect = change_scope
                code, _output, *_other, dispatch = self.run_cli("submit", inputs=("10.00", f"SUBMIT {self.proposal}"))
                self.assertEqual(code, 1)
                dispatch.assert_not_called()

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
        ledger.bind_verified_job(self.manifest, "private-id")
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
            self.assertEqual(recover.call_args.kwargs, {"as_displayed": True, "support_candidate_id": None})
            self.assertIn("control_failed", output)
            reader.assert_called_once()
            self.assertEqual(reader.call_args.kwargs, {"discover_backends": False})
            dispatch.assert_not_called()
            iam.assert_not_called()


class IncidentReadTests(unittest.TestCase):
    def setUp(self):
        self.plan, _, _ = fixture()
        self.attempt = {
            "instance": self.plan["instance_fingerprint"], "manifest": campaign.manifest_digest(self.plan),
            "backend": self.plan["target"]["backend"], "tag": "fixture-tag", "job_id": "saved-fixture", "candidates": [],
        }
        self.client = Mock(_instance=CRN, _session=SimpleNamespace(hooks={"response": []}))
        self.service = Mock(_active_api_client=self.client)
        self.service.active_instance.return_value = CRN
        self.service.usage.return_value = {"usage_consumed_seconds": 18}

    def sdk_report(self):
        with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")):
            return incident.collect_sdk_incident(
                self.plan, self.attempt, CRN, self.service, NOW, time_source="local_reservation",
            )

    def test_sdk_pages_without_tag_filter_and_preserves_usage_period_and_units(self):
        def page(**kwargs):
            offset = kwargs["skip"]
            scheme = ["Bearer", "apikey"][offset]
            for hook in self.client._session.hooks["response"]:
                hook(SimpleNamespace(request=SimpleNamespace(headers={"Authorization": f"{scheme} fixture-secret"})))
            row = {"id": ["saved-fixture", "tagged-fixture"][offset], "created": NOW.isoformat(),
                   "tags": [[], ["fixture-tag"]][offset], "user_id": "fixture-account", "params": "fixture-payload"}
            return {"count": 2, "offset": offset, "jobs": [row]}

        self.client.jobs_get.side_effect = page
        start = NOW - timedelta(hours=1)
        self.service.usage.return_value = {
            "usage_consumed_seconds": 18, "usage_limit_ru": 10, "instance_id": "fixture-instance",
            "usage_period": {"start_time": start.isoformat(), "end_time": NOW.isoformat()},
        }
        report = self.sdk_report()
        self.assertTrue(report["jobs_listing_complete"])
        self.assertEqual(report["matching_job_ids"], ["tagged-fixture"])
        self.assertEqual(report["saved_ids_not_listed"], [])
        self.assertEqual(report["authentication_schemes"], ["apikey", "bearer"])
        self.assertEqual(report["instance_usage"], {
            "usage_consumed_seconds": 18, "usage_limit_ru": 10,
            "usage_period": {"start_time": start.isoformat(), "end_time": NOW.isoformat()},
        })
        for offset, call in enumerate(self.client.jobs_get.call_args_list):
            self.assertEqual(call.kwargs, {"skip": offset, "limit": 50, "created_after": start,
                                           "created_before": NOW + timedelta(hours=1), "include_mocks": False})
        self.assertEqual(self.client.jobs_get.call_count, 2)
        self.service.usage.assert_called_once_with()
        self.service.jobs.assert_not_called()
        self.assertEqual(self.client._session.hooks["response"], [])
        for private in (CRN, "fixture-account", "fixture-payload", "fixture-secret", "fixture-instance"):
            self.assertNotIn(private, json.dumps(report))

    def test_sdk_distinguishes_complete_empty_denial_and_stalled_or_capped_pages(self):
        self.client.jobs_get.return_value = {"count": 0, "offset": 0, "jobs": []}
        self.assertTrue(self.sdk_report()["jobs_listing_complete"])
        self.client.jobs_get.return_value = {"count": 1, "offset": 0, "jobs": []}
        self.assertEqual(self.sdk_report()["coverage"], "no_page_progress")
        self.client.jobs_get.return_value = {
            "count": 2, "offset": 0, "jobs": [{"id": "candidate-a", "created": NOW.isoformat()}],
        }
        with patch.object(incident, "_PAGE_LIMIT", 1):
            self.assertEqual(self.sdk_report()["coverage"], "page_limit")
        self.client.jobs_get.side_effect = RequestsApiError("fixture-private-error", status_code=403)
        report = self.sdk_report()
        self.assertEqual(report["coverage"], "request_failed")
        self.assertEqual(report["responses"][0]["http_status"], 403)
        self.assertEqual(report["instance_usage"], {"usage_consumed_seconds": 18})
        self.assertNotIn("fixture-private-error", json.dumps(report))
        self.assertEqual(self.client._session.hooks["response"], [])

    def test_sdk_refuses_changed_active_instance_before_usage_or_report(self):
        def change_instance(**_kwargs):
            self.service.active_instance.return_value = "wrong-instance"
            return {"count": 0, "offset": 0, "jobs": []}

        self.client.jobs_get.side_effect = change_instance
        with self.assertRaisesRegex(campaign.CampaignError, "bound Open instance"):
            self.sdk_report()
        self.service.usage.assert_not_called()
        self.assertEqual(self.client._session.hooks["response"], [])

        def change_during_usage():
            self.service.active_instance.return_value = "wrong-instance"
            return {"usage_consumed_ru": 0.1}

        self.service.active_instance.return_value = CRN
        self.client.jobs_get.side_effect = None
        self.client.jobs_get.return_value = {"count": 0, "offset": 0, "jobs": []}
        self.service.usage.side_effect = change_during_usage
        with self.assertRaisesRegex(campaign.CampaignError, "bound Open instance"):
            self.sdk_report()
        self.service.usage.assert_called_once_with()
        self.assertEqual(self.client._session.hooks["response"], [])

    def test_sdk_refuses_replacement_client_with_same_instance(self):
        replacement = Mock(_instance=CRN)

        def replace_client(**_kwargs):
            self.service._active_api_client = replacement
            self.client._instance = "fixture-other-instance"
            return {"count": 2, "offset": 0, "jobs": [{"id": "fixture-first", "created": NOW.isoformat()}]}

        self.client.jobs_get.side_effect = replace_client
        with self.assertRaisesRegex(campaign.CampaignError, "SDK client changed"):
            self.sdk_report()
        self.client.jobs_get.assert_called_once()
        replacement.jobs_get.assert_not_called()
        self.service.usage.assert_not_called()
        self.assertEqual(self.client._session.hooks["response"], [])

    def rest_report(self, endpoint, pages):
        responses = iter(pages)

        def read(path, _params, _crn, _bearer):
            if path == endpoint:
                return next(responses), {}
            if path == "/jobs":
                return {"count": 0, "offset": 0, "jobs": []}, {}
            if path == "/workloads":
                return {"total_count": 0, "workloads": []}, {}
            return None, {}

        with patch.object(incident, "_get", side_effect=read):
            return incident.collect_incident(
                self.plan, self.attempt, CRN, "fixture-token", NOW, time_source="local_reservation",
            )

    def test_rest_rejects_changed_counts_wrong_instance_time_and_stalled_cursors(self):
        row = {"id": "fixture-first", "created": NOW.isoformat(), "backend": "fixture-unrelated"}
        second = {**row, "id": "fixture-second"}
        third = {**row, "id": "fixture-third"}
        first_page = {"count": 2, "offset": 0, "jobs": [row]}
        cursor = {"href": "https://untrusted.test/ignored?next=fixture-cursor"}
        first_workload = {"total_count": 2, "workloads": [row], "next": cursor}
        for endpoint, pages, coverage in (
            ("jobs", [first_page, {"count": 1, "offset": 1, "jobs": []}], "inconsistent_pagination"),
            ("jobs", [first_page, {"count": 3, "offset": 1, "jobs": [second, third]}], "inconsistent_pagination"),
            ("jobs", [{"count": 1, "offset": 0, "jobs": [{**row, "instance": "fixture-wrong"}]}],
             "invalid_or_duplicate_row"),
            ("jobs", [{"count": 1, "offset": 0, "jobs": [{**row, "created": (NOW + timedelta(hours=2)).isoformat()}]}],
             "row_outside_window"),
            ("workloads", [first_workload, {"total_count": 1, "workloads": []}], "inconsistent_pagination"),
            ("workloads", [first_workload, {"total_count": 3, "workloads": [second, third]}], "inconsistent_pagination"),
            ("workloads", [first_workload, {"total_count": 2, "workloads": [], "next": cursor}], "no_page_progress"),
            ("workloads", [{**first_workload, "total_count": 3},
                           {"total_count": 3, "workloads": [second], "next": cursor}], "inconsistent_pagination"),
            ("workloads", [{"total_count": 1, "workloads": [row], "next": {}}], "inconsistent_pagination"),
        ):
            with self.subTest(endpoint=endpoint, coverage=coverage):
                report = self.rest_report(f"/{endpoint}", pages)
                self.assertFalse(report[f"{endpoint}_listing_complete"])
                self.assertEqual(report[f"{endpoint}_coverage"], coverage)
                self.assertEqual(report["disposition"], "evidence_only")

    def test_incident_reports_bound_counts_and_filter_historical_and_opaque_metadata(self):
        row = {
            "id": "saved-fixture", "created": NOW.isoformat(), "tags": [self.attempt["tag"]],
            "backend": "fixture-secret-marker", "program": {"id": "fixture-account-marker"},
            "mode": "fixture-mode-marker", "calibration_id": "fixture-calibration-marker",
        }
        self.attempt["diagnostic"] = {
            "attempted_at": NOW.isoformat(), "phase": "http_status", "http_status": 403,
            "extra": "fixture-diagnostic-marker",
            "metadata": json.dumps({
                "content_type": "html", "error_codes": [4, True, 10**200, 4],
                "correlation_ids": {
                    "cf-ray": "abcdef0123456789-ORD", "uber-trace-id": "fixture-malformed-trace",
                    "authorization": "fixture-auth-marker",
                },
                "unlisted": "fixture-history-marker",
            }),
        }
        self.client.jobs_get.side_effect = [
            {"count": 2, "offset": 0, "jobs": [row]},
            {"count": 10**200, "offset": 1, "jobs": []},
        ]
        sdk = self.sdk_report()
        rest = self.rest_report("/jobs", [
            {"count": 2, "offset": 0, "jobs": [row]},
            {"count": 10**200, "offset": 1, "jobs": []},
        ])
        for report in (sdk, rest):
            self.assertFalse(report["jobs_listing_complete"])
            self.assertEqual(report["matching_job_ids"], ["saved-fixture"] if report is sdk else [])
            stored = json.dumps(report)
            self.assertNotIn(str(10**200), stored)
            for value in (*[value for value in row.values() if isinstance(value, str) and value.endswith("-marker")],
                          "fixture-account-marker", "fixture-diagnostic-marker", "fixture-auth-marker",
                          "fixture-history-marker", "fixture-malformed-trace"):
                self.assertNotIn(value, stored)
            self.assertEqual(report["local_dispatch_evidence"], {
                "attempted_at": NOW.isoformat(), "phase": "http_status", "http_status": 403,
                "metadata": {"content_type": "html", "error_codes": [4],
                             "correlation_ids": {"cf-ray": "abcdef0123456789-ORD"}},
            })
        self.assertEqual(sdk["candidate_jobs"][0]["backend_matches"], False)
        self.assertEqual(rest["job_listing"][0]["executor_program"], False)
        self.assertEqual(sdk["coverage"], "inconsistent_pagination")

    def test_time_window_pagination_and_exact_match_use_only_fixed_scope_gets(self):
        plan, _, _ = fixture()
        tag = "fixture-private-tag"
        attempt = {"instance": plan["instance_fingerprint"], "manifest": campaign.manifest_digest(plan),
                   "backend": plan["target"]["backend"], "tag": tag, "job_id": None, "candidates": []}
        job = {"id": "job-a", "backend": attempt["backend"], "program": {"id": "executor"},
               "created": NOW.isoformat(), "tags": [tag], "params": plan["payload"]["params"],
               "user_id": "secret-person", "status_reason": "secret-message"}
        unrelated = {"id": "job-b", "backend": "other", "created": NOW.isoformat()}
        requests = []

        def reply(method, target, *, headers):
            url = urlsplit(target)
            params = parse_qs(url.query)
            requests.append((url.path, params))
            self.assertEqual(method, "GET")
            self.assertEqual(headers["Service-CRN"], CRN)
            self.assertEqual(headers["Authorization"], "Bearer fixture-token")
            self.assertEqual(headers["IBM-API-Version"], "2026-04-15")
            response = Mock(status=200)
            response.getheader.return_value = None
            if url.path == "/api/v1/jobs":
                offset = int(params["offset"][0])
                data = {"jobs": [[unrelated], [job]][offset], "offset": offset, "count": 2}
            elif url.path == "/api/v1/workloads":
                if "next" in params:
                    self.assertEqual(params["next"], ["fixture-cursor"])
                    data = {"workloads": [job], "total_count": 2}
                else:
                    data = {"workloads": [unrelated], "total_count": 2,
                            "next": {"href": "https://untrusted.test/v1/delete?next=fixture-cursor&backend=wrong"}}
            else:
                data = {
                    "/api/v1/instance": {"plan_id": "open-fixture", "crn": CRN},
                    "/api/v1/tags": {"tags": [tag]},
                    "/api/v1/instances/usage": {"usage_consumed_ru": 0},
                    "/api/v1/jobs/job-a": job,
                    "/api/v1/jobs/job-a/metrics": {"usage": {"status": "complete", "unit": "resource_units", "value": 0}},
                }[url.path]
            response.read.return_value = json.dumps(data).encode()
            return response

        def connect(host, timeout):
            self.assertEqual((host, timeout), ("quantum.cloud.ibm.com", 30))
            connection = Mock()
            connection.request.side_effect = lambda *args, **kwargs: setattr(
                connection.getresponse, "return_value", reply(*args, **kwargs),
            )
            return connection

        with patch.object(incident.http.client, "HTTPSConnection", side_effect=connect):
            report = incident.collect_incident(plan, attempt, CRN, "fixture-token", NOW, time_source="operator_estimate")
        self.assertEqual(len(requests), 9)
        self.assertTrue(report["jobs_listing_complete"])
        self.assertTrue(report["workloads_listing_complete"])
        self.assertEqual(report["matching_job_ids"], ["job-a"])
        self.assertEqual(report["disposition"], "evidence_only")
        for path, params in requests:
            if path in ("/api/v1/jobs", "/api/v1/workloads"):
                self.assertIn("created_after", params)
                self.assertIn("created_before", params)
                self.assertFalse({"backend", "tags", "status", "program"} & params.keys())
        stored = json.dumps(report)
        for private in (CRN, "fixture-token", "secret-person", "secret-message", "untrusted.test"):
            self.assertNotIn(private, stored)
        self.assertTrue(all("body_sha256" in receipt for receipt in report["responses"]))

    def test_empty_or_unavailable_listings_produce_observations_only(self):
        plan, _, _ = fixture()
        attempt = {"instance": plan["instance_fingerprint"], "manifest": campaign.manifest_digest(plan),
                   "backend": plan["target"]["backend"], "tag": "fixture-tag", "job_id": None, "candidates": []}

        def read(path, _params, _crn, _bearer):
            if path == "/jobs":
                return {"jobs": [], "count": 0, "offset": 0}, {}
            return None, {"failure": "http_or_schema", "http_status": 403}

        with patch.object(incident, "_get", side_effect=read) as get:
            report = incident.collect_incident(plan, attempt, CRN, "fixture-token", NOW, time_source="operator_estimate")
        self.assertEqual(get.call_count, 5)
        self.assertEqual(report["candidate_count"], 0)
        self.assertEqual(report["disposition"], "evidence_only")
        self.assertTrue(report["jobs_listing_complete"])
        self.assertFalse(report["workloads_listing_complete"])


class DashboardChargeTests(unittest.TestCase):
    def test_rounded_dashboard_display_keeps_precise_final_ru_and_rejects_pending(self):
        with TemporaryDirectory() as tmp:
            ledger = campaign.CampaignLedger(Path(tmp))
            plan, binding, quota = fixture()
            when = campaign.timestamp(binding["checked_at"])
            proposal = campaign.approval_proposal([plan])
            attempt = ledger.reserve(plan, proposal, campaign.manifest_digest(proposal), binding, quota, when)
            digest = attempt["manifest"]
            ledger.bind_verified_job(digest, "private-id")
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
