"""Pinned SDK and synthetic recovery tests for the physical Bell boundary."""

from copy import deepcopy
from datetime import timedelta
import json
import socket
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
import sqlite3

from qiskit_ibm_runtime import QiskitRuntimeService
from qiskit_ibm_runtime.accounts.account import IBM_QUANTUM_PLATFORM_API_URL
from qiskit_ibm_runtime.api.client import RuntimeClient
from qiskit_ibm_runtime.api.client_parameters import ClientParameters
from qiskit_ibm_runtime.api.exceptions import RequestsApiError
from qiskit_ibm_runtime.executor import Executor
from qiskit_ibm_runtime.exceptions import IBMRuntimeError
from qiskit_ibm_runtime.executor_sampler.prepare import prepare
from qiskit_ibm_runtime.fake_provider import FakeManilaV2
from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS
from requests import Response, Session
from requests.adapters import HTTPAdapter

from scripts import plan_physical_campaign as planner
from src.hardware_benchmarking.physical_bell import compare_executor_params, plan_bell, recover_bell, verified_binding
from src.hardware_benchmarking.physical_campaign import (
    CampaignError, CampaignLedger, approval_proposal, instance_fingerprint, manifest_digest, post_job_once,
)
from src.hardware_benchmarking.physical_incident import collect_sdk_incident

from tests.test_physical_campaign import CRN, NOW


class SyntheticBoundTarget(FakeManilaV2):
    """Reuse a calibrated target with synthetic live metadata and no SDK queries."""

    is_mock = False
    _instance = CRN
    calibration_date = NOW - timedelta(hours=1)

    def refresh(self):
        pass

    def properties(self, refresh=False):
        return SimpleNamespace(last_update_date=self.calibration_date)

    def status(self):
        return SimpleNamespace(operational=True, status_msg="active", pending_jobs=7)


class PhysicalBellTests(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service disabled")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("outbound connection disabled")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.ledger = CampaignLedger(Path(scratch.name))

    def test_read_only_discovery_reuses_the_explicit_saved_pair(self):
        old = plan_bell([SyntheticBoundTarget()], CRN, now=NOW)
        with (
            patch.object(planner, "getpass", side_effect=AssertionError("unexpected prompt")),
            patch.object(planner, "saved_credentials", return_value=("synthetic-key", CRN)) as saved,
            patch.object(planner, "read_open_instance", return_value=old) as inspect,
        ):
            self.assertIs(planner._discover(old), old)
        saved.assert_called_once_with(old)
        self.assertEqual(inspect.call_args.args[:2], ("synthetic-key", CRN))

    def test_preview_is_priceable_but_cannot_be_approved(self):
        preview = plan_bell([FakeManilaV2()], now=NOW)
        self.assertEqual(preview["scope"], "snapshot_preview")
        self.assertIsNone(preview["instance_fingerprint"])
        self.assertEqual(preview["expanded_executions"], 768)
        self.assertEqual(preview["payload"]["params"]["quantum_program"]["shots"], 256)
        self.assertEqual(preview["pub_order"], ["bell_z", "bell_x", "x_q0_z"])
        self.assertLess(preview["pricing"]["nominal_seconds"], preview["pricing"]["sensitivity_seconds"])
        self.assertLess(preview["pricing"]["sensitivity_seconds"], 15)
        with self.assertRaises(CampaignError):
            approval_proposal([preview])

    def test_bound_pricing_and_fresh_binding_reject_changed_calibration(self):
        backend = SyntheticBoundTarget()
        plan = plan_bell([backend], CRN, now=NOW)
        binding = verified_binding(backend, CRN, plan, NOW)
        self.assertEqual(binding["instance_fingerprint"], instance_fingerprint(CRN))
        self.assertEqual(binding["target_sha256"], plan["target"]["sha256"])
        self.assertEqual(binding["manifest_sha256"], manifest_digest(plan))
        wrong_workload = deepcopy(plan)
        wrong_workload["pubs"]["x_q0_z"]["prepared_sha256"] = "0" * 64
        with self.assertRaisesRegex(CampaignError, "compilation differs"):
            verified_binding(backend, CRN, wrong_workload, NOW)
        changed_payload = deepcopy(plan)
        changed_payload["payload"]["params"]["quantum_program"]["shots"] = 1024
        with self.assertRaisesRegex(CampaignError, "Executor settings differ"):
            verified_binding(backend, CRN, changed_payload, NOW)
        backend.calibration_date += timedelta(minutes=1)
        with self.assertRaisesRegex(CampaignError, "calibration or timing changed"):
            verified_binding(backend, CRN, plan, NOW)
        backend.calibration_date = NOW - timedelta(days=3)
        with self.assertRaisesRegex(CampaignError, "No calibrated Bell pair"):
            plan_bell([backend], CRN, now=NOW)

    def test_pinned_executor_actual_request_matches_guarded_transport(self):
        class TargetWithCalibration(SyntheticBoundTarget):
            calibration_id = "synthetic-calibration-v2"

        service = object.__new__(QiskitRuntimeService)
        service._channel = "ibm_quantum_platform"
        service._check_instance_usage = Mock()
        sdk = RuntimeClient(ClientParameters(
            service.channel, "synthetic-key", url=IBM_QUANTUM_PLATFORM_API_URL, instance=CRN,
        ))
        sdk._session.auth.tm.get_token = Mock(return_value="synthetic-bearer")
        service._api_clients = {CRN: sdk}
        tag = "fixture-compare-wire"
        for backend in (SyntheticBoundTarget(), TargetWithCalibration()):
            with self.subTest(calibration=getattr(backend, "calibration_id", None)):
                prepared = []

                def remember_program(*args, **kwargs):
                    pair = prepare(*args, **kwargs)
                    prepared.append(pair)
                    return pair

                with patch("qiskit_ibm_runtime.executor_sampler.prepare.prepare", side_effect=remember_program):
                    plan = plan_bell([backend], CRN, now=NOW)
                service.backend = Mock(return_value=backend)
                wire_payload = {**plan["payload"], "tags": [tag]}
                ((program, options),) = prepared
                executor = object.__new__(Executor)
                options.environment.job_tags = [tag]
                executor.options = options
                executor._mode, executor._service, executor._backend = None, service, backend
                reply = json.dumps({"id": "fixture-job", "backend": backend.name}).encode()
                response = Response()
                response.status_code, response._content = 200, reply
                with patch.object(Session, "send", return_value=response) as sdk_send:
                    executor.run(program)
                sdk_send.assert_called_once()
                sdk_request = sdk_send.call_args.args[0]
                direct = Mock()
                direct.getresponse.return_value.status = 200
                direct.getresponse.return_value.read.return_value = reply
                direct.getresponse.return_value.getheader.return_value = None
                with patch("http.client.HTTPSConnection", return_value=direct) as connect:
                    post_job_once(wire_payload, "synthetic-bearer", CRN)
                direct.request.assert_called_once()
                (method, path), kwargs = direct.request.call_args
                self.assertEqual(sdk_request.method, method)
                self.assertEqual(sdk_request.url, f"https://{connect.call_args.args[0]}{path}")
                sdk_body, direct_body = json.loads(sdk_request.body), json.loads(kwargs["body"])
                sdk_params, direct_params = sdk_body.pop("params"), direct_body.pop("params")
                self.assertEqual(sdk_body, direct_body)
                self.assertIn(compare_executor_params(sdk_params, direct_params), ("exact", "circuit_equivalent"))
                changed = deepcopy(sdk_params)
                changed["quantum_program"]["shots"] = 255
                self.assertEqual(compare_executor_params(changed, direct_params), "different")
                program.items[0].circuit.x(0)
                codec = QUANTUM_PROGRAM_PARAMS_CONVERTERS["v2.0"]
                changed = codec.encoder(program, options).model_dump(mode="json")
                self.assertEqual(compare_executor_params(changed, direct_params), "different")
                for key, value in kwargs["headers"].items():
                    if key != "Accept":
                        self.assertEqual(sdk_request.headers[key], value)
                self.assertEqual(sdk_send.call_args.kwargs["timeout"], 900)
                direct.sock.settimeout.assert_called_once_with(900)

    def test_pinned_incident_sdk_uses_only_scoped_gets_and_observes_auth_scheme(self):
        from tests.test_physical_campaign import fixture

        plan, binding, quota = fixture()
        proposal = approval_proposal([plan])
        attempt = self.ledger.reserve(plan, proposal, manifest_digest(proposal), binding, quota, NOW)
        service = object.__new__(QiskitRuntimeService)
        sdk = RuntimeClient(ClientParameters(
            "ibm_quantum_platform", "synthetic-key", url=IBM_QUANTUM_PLATFORM_API_URL, instance=CRN,
        ))
        sdk._session.auth.tm.get_token = Mock(return_value="synthetic-bearer")
        service._active_api_client = sdk
        requests = []

        def respond(request, **kwargs):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["Service-CRN"], CRN)
            requests.append(urlsplit(request.url))
            doc = {"count": 0, "offset": 0, "jobs": []} if len(requests) == 1 else {"usage_consumed_ru": 0.2}
            response = Response()
            response.status_code, response._content = 200, json.dumps(doc).encode()
            response.request, response.url = request, request.url
            return response

        with patch.object(HTTPAdapter, "send", side_effect=respond):
            report = collect_sdk_incident(plan, attempt, CRN, service, NOW, time_source="operator_estimate")
        self.assertEqual([request.path for request in requests], ["/api/v1/jobs", "/api/v1/instances/usage"])
        query = parse_qs(requests[0].query)
        self.assertEqual(set(query), {"limit", "exclude_params", "created_after", "created_before"})
        self.assertEqual(query["limit"], ["50"])
        self.assertEqual(query["exclude_params"], ["true"])
        self.assertEqual(report["authentication_schemes"], ["bearer"])
        self.assertTrue(report["jobs_listing_complete"])
        self.assertEqual(report["instance_usage"], {"usage_consumed_ru": 0.2})
        self.assertNotIn("synthetic-bearer", json.dumps(report))

    def test_recovery_verifies_job_and_keeps_failed_control_observations(self):
        backend = SyntheticBoundTarget()
        plan = plan_bell([backend], CRN, now=NOW)
        digest = manifest_digest(plan)
        proposal = approval_proposal([plan])
        quota = {"instance_fingerprint": instance_fingerprint(CRN), "checked_at": NOW.isoformat(),
                 "pending_workloads": 0, "remaining_regular_micro_ru": 10_000_000}
        attempt = self.ledger.reserve(
            plan, proposal, manifest_digest(proposal), verified_binding(backend, CRN, plan, NOW), quota, NOW,
        )

        def pub(counts):
            return SimpleNamespace(data=SimpleNamespace(c=SimpleNamespace(
                num_shots=256, num_bits=2, get_counts=lambda: counts,
            )))

        job = Mock()
        job.instance = CRN
        job.primitive_id = "executor"
        job.tags = [attempt["tag"]]
        job.inputs = plan["payload"]["params"]
        job.backend.return_value = backend
        job.job_id.return_value = "mock-id"
        job.status.return_value = "DONE"
        job.result.return_value = [pub({"00": 128, "11": 128}), pub({"00": 128, "11": 128}), pub({"10": 256})]
        job.metrics.return_value = {"usage": {"status": "pending", "value": 0, "unit": "resource_units"}}
        service = Mock()
        service.active_instance.return_value = CRN
        for ambiguous, message in (([], "No matching job"), ([job, job], "Multiple jobs"), (None, "usable recovery listing")):
            service.jobs.return_value = ambiguous
            with self.assertRaisesRegex(CampaignError, message):
                recover_bell(self.ledger, plan, service, CRN)
            self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        service.jobs.return_value = [job]
        job.tags = ["wrong-tag"]
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        job.tags = [attempt["tag"]]
        job.backend.return_value = SimpleNamespace(name="wrong-target")
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        job.result.assert_not_called()
        job.backend.return_value = backend
        job.inputs = {}
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        job.inputs = plan["payload"]["params"]
        with self.assertRaisesRegex(CampaignError, "Final billed usage"):
            recover_bell(self.ledger, plan, service, CRN, 0)
        self.assertIn('"outcome":"control_failed"', self.ledger.attempt(digest)["result"])
        self.assertIn('"10":256', self.ledger.attempt(digest)["result"])
        self.assertNotIn("mock-id", self.ledger.attempt(digest)["result"])
        self.assertIsNone(self.ledger.attempt(digest)["usage"])
        service._active_api_client._instance = CRN
        service._active_api_client.job_get.return_value = {"id": "mock-id", "params": job.inputs}
        service._decode_job.return_value = job
        job.metrics.return_value = {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, 0.04), "reconciled")
        self.assertEqual(self.ledger.attempt(digest)["usage"], 40_000)
        job.result.assert_called_once()
        service.jobs.assert_called_with(limit=2, instance=CRN, job_tags=[attempt["tag"]], include_mocks=False)
        service.job.assert_not_called()
        service._run.assert_not_called()

    def test_incorrect_candidate_and_legacy_binding_cannot_poison_valid_recovery(self):
        from tests.test_physical_campaign import fixture

        plan, binding, quota = fixture()
        digest = manifest_digest(plan)
        proposal = approval_proposal([plan])
        attempt = self.ledger.reserve(plan, proposal, manifest_digest(proposal), binding, quota, NOW)
        service = Mock()
        service.active_instance.return_value = CRN
        service._active_api_client._instance = CRN
        service._active_api_client.job_get.side_effect = RequestsApiError("not visible", status_code=404)
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor")
        job.backend.return_value.name = attempt["backend"]
        job.job_id.return_value = "wrong-id"
        job.inputs = {}
        service.jobs.return_value = [job]
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        # Reproduce a row already written by the old implementation.
        with sqlite3.connect(self.ledger.path) as db:
            db.execute("UPDATE attempts SET job_id='wrong-id' WHERE manifest=?", (digest,))
        job.job_id.return_value = "correct-id"
        job.inputs = plan["payload"]["params"]
        job.status.return_value = "QUEUED"
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN), "waiting_for_terminal_result")
        row = self.ledger.attempt(digest)
        self.assertEqual(row["job_id"], "correct-id")
        self.assertTrue(row["job_verified"])
        self.assertIn({"job_id": "wrong-id", "source": "legacy"}, row["candidates"])
        self.assertIn({"job_id": "wrong-id", "source": "payload_mismatch"}, row["candidates"])
        service._active_api_client.job_get.assert_called_once_with("wrong-id", exclude_params=False)
        service.job.assert_not_called()

    def test_scoped_lookup_by_observed_id_can_bill_when_results_are_unavailable(self):
        backend = SyntheticBoundTarget()
        plan = plan_bell([backend], CRN, now=NOW)
        digest = manifest_digest(plan)
        proposal = approval_proposal([plan])
        quota = {"instance_fingerprint": instance_fingerprint(CRN), "checked_at": NOW.isoformat(),
                 "pending_workloads": 0, "remaining_regular_micro_ru": 10_000_000}
        attempt = self.ledger.reserve(
            plan, proposal, manifest_digest(proposal), verified_binding(backend, CRN, plan, NOW), quota, NOW,
        )
        self.ledger.observe_candidate(digest, "saved-id", "dispatch")
        service = Mock()
        service.jobs.return_value = []
        service.active_instance.return_value = CRN
        service._active_api_client._instance = CRN
        service._active_api_client.job_get.return_value = {"id": "saved-id", "params": plan["payload"]["params"]}
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor", creation_date=NOW)
        job.job_id.return_value = "saved-id"
        job.backend.return_value = backend
        job.status.return_value = "DONE"
        job.inputs = plan["payload"]["params"]
        job.result.side_effect = IBMRuntimeError("private upstream detail")
        job.metrics.return_value = {"usage": {"status": "complete", "value": 0.033, "unit": "resource_units"}}
        service._decode_job.return_value = job
        with self.assertRaisesRegex(CampaignError, "coverage is incomplete"):
            recover_bell(self.ledger, plan, service, CRN, "0.03", as_displayed=True)
        pending = self.ledger.attempt(digest)
        self.assertTrue(pending["job_verified"])
        self.assertIsNone(pending["usage"])
        self.assertIn({"status": "candidate_not_listed", "http_status": None}, pending["recovery_listings"])
        service.jobs.return_value = [job]
        with self.assertRaisesRegex(CampaignError, "disagree"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, "0.03", as_displayed=True), "reconciled")
        row = self.ledger.attempt(digest)
        self.assertEqual((row["usage"], row["outcome"]), (33_000, "unavailable"))
        self.assertIn(NOW.isoformat(), row["result"])
        self.assertNotIn("private upstream detail", row["result"])
        service._active_api_client.job_get.assert_called_with("saved-id", exclude_params=False)
        service.job.assert_not_called()
        job.result.assert_called_once()

    def _recovery_fixture(self):
        from tests.test_physical_campaign import fixture

        plan, binding, quota = fixture()
        plan["target"]["calibration_utc"] = NOW.isoformat()
        digest = manifest_digest(plan)
        binding["manifest_sha256"] = digest
        proposal = approval_proposal([plan])
        attempt = self.ledger.reserve(plan, proposal, manifest_digest(proposal), binding, quota, NOW)
        service = Mock()
        service.active_instance.return_value = CRN
        service._active_api_client._instance = CRN
        service.jobs.side_effect = RequestsApiError("fixture upstream secret", status_code=403)
        target = SimpleNamespace(name=attempt["backend"])
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor", creation_date=NOW)
        job.job_id.return_value = "candidate-fixture"
        job.backend.return_value = target
        job.status.return_value = "ERROR"
        job.inputs = plan["payload"]["params"]
        raw = {"id": "candidate-fixture", "params": plan["payload"]["params"]}
        service._active_api_client.job_get.return_value = raw
        service._decode_job.return_value = job
        return plan, digest, service, job, raw

    def test_failed_listing_still_recovers_exact_saved_id_and_holds_reservation(self):
        plan, digest, service, job, _raw = self._recovery_fixture()
        self.ledger.observe_candidate(digest, "candidate-fixture", "dispatch")
        with self.assertRaisesRegex(CampaignError, "coverage is incomplete"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        row = self.ledger.attempt(digest)
        self.assertTrue(row["job_verified"])
        self.assertIsNone(row["usage"])
        self.assertIsNone(row["disposition"])
        self.assertEqual(row["recovery_listings"], [{"status": "failed", "http_status": 403}])
        self.assertNotIn("fixture upstream secret", json.dumps(row))
        self.assertLess(
            service.mock_calls.index(call._active_api_client.job_get("candidate-fixture", exclude_params=False)),
            service.mock_calls.index(call.jobs(
                limit=2, instance=CRN, job_tags=[row["tag"]], include_mocks=False,
            )),
        )
        job.metrics.assert_not_called()
        service._run.assert_not_called()

    def test_failed_listing_rejects_wrong_wire_or_decoded_identity_instance_and_payload(self):
        plan, digest, service, job, raw = self._recovery_fixture()
        self.ledger.observe_candidate(digest, "candidate-fixture", "dispatch")
        for wire, decoded_id, instance in (
            ({**raw, "id": "wrong-fixture"}, "candidate-fixture", CRN),
            (raw, "wrong-fixture", CRN),
            (raw, "candidate-fixture", "wrong-instance"),
            ({**raw, "params": {}}, "candidate-fixture", CRN),
        ):
            with self.subTest(wire=wire, decoded_id=decoded_id, instance=instance):
                service._active_api_client.job_get.return_value = wire
                job.job_id.return_value = decoded_id
                job.instance = instance
                with self.assertRaisesRegex(CampaignError, "usable recovery listing|No unique workload"):
                    recover_bell(self.ledger, plan, service, CRN)
                self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        job.result.assert_not_called()
        job.metrics.assert_not_called()
        service._run.assert_not_called()

    def test_support_candidate_cannot_bypass_validation_and_multiple_plausible_jobs(self):
        plan, digest, service, job, _raw = self._recovery_fixture()
        with self.assertRaisesRegex(CampaignError, "valid private job ID"):
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="invalid id")
        service._active_api_client.job_get.assert_not_called()
        other = Mock(instance=CRN, tags=job.tags, primitive_id="executor")
        other.job_id.return_value = "other-fixture"
        other.backend.return_value = job.backend.return_value
        other.inputs = job.inputs
        service.jobs.side_effect = None
        service.jobs.return_value = [other]
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="candidate-fixture")
        row = self.ledger.attempt(digest)
        self.assertIn({"job_id": "candidate-fixture", "source": "ibm_support"}, row["candidates"])
        self.assertIsNone(row["job_id"])
        service.jobs.side_effect = RequestsApiError("fixture-private-error", status_code=403)
        self.assertEqual(
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="candidate-fixture"),
            "result_saved_listing_incomplete",
        )
        self.assertTrue(self.ledger.attempt(digest)["job_verified"])
        self.assertIsNone(self.ledger.attempt(digest)["usage"])
        service._run.assert_not_called()
