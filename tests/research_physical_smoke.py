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
from src.hardware_benchmarking import physical_bell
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
            response.headers.update({
                "content-type": "application/json; charset=utf-8",
                "cf-ray": "abcdef0123456789-ORD",
                "uber-trace-id": "abcd:12:0:1",
                "set-cookie": "fixture-cookie=private",
            })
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
        for receipt in report["responses"]:
            self.assertEqual(receipt["content_type"], "json")
            self.assertEqual(receipt["correlation_ids"], {
                "cf-ray": "abcdef0123456789-ORD", "uber-trace-id": "abcd:12:0:1",
            })
        self.assertNotIn("synthetic-bearer", json.dumps(report))
        self.assertNotIn("fixture-cookie", json.dumps(report))
        self.assertEqual(sdk._session.hooks["response"], [])

    def test_pinned_sdk_recovers_and_settles_only_scoped_reads(self):
        backend = SyntheticBoundTarget()
        plan = plan_bell([backend], CRN, now=NOW)
        digest = manifest_digest(plan)
        binding = verified_binding(backend, CRN, plan, NOW)
        quota = {"instance_fingerprint": instance_fingerprint(CRN), "checked_at": NOW.isoformat(),
                 "pending_workloads": 0, "remaining_regular_micro_ru": 10_000_000}
        proposal = approval_proposal([plan])
        attempt = self.ledger.reserve(plan, proposal, manifest_digest(proposal), binding, quota, NOW)
        service = object.__new__(QiskitRuntimeService)
        sdk = RuntimeClient(ClientParameters(
            "ibm_quantum_platform", "synthetic-key", url=IBM_QUANTUM_PLATFORM_API_URL, instance=CRN,
        ))
        sdk._session.auth.tm.get_token = Mock(return_value="synthetic-bearer")
        service._active_api_client = sdk
        service._backend_instance_groups = []
        service._create_backend_obj = Mock(return_value=SimpleNamespace(name=attempt["backend"], _instance=CRN))
        job_id = "fixture-job"
        detail = f"/api/v1/jobs/{job_id}"
        raw = {
            "id": job_id, "backend": attempt["backend"], "tags": [attempt["tag"]],
            "program": {"id": "executor"}, "params": plan["payload"]["params"],
            "created": NOW.isoformat(), "state": {"status": "Cancelled"},
        }
        requests = []

        def respond(request, **kwargs):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["Service-CRN"], CRN)
            url = urlsplit(request.url)
            requests.append(url)
            document = {
                "/api/v1/jobs": self._page(1, 0, job_id),
                detail: raw,
                f"{detail}/metrics": {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}},
            }[url.path]
            if url.path == detail and "exclude_params" in parse_qs(url.query):
                document = {key: value for key, value in raw.items() if key != "params"}
            response = Response()
            response.status_code, response._content = 200, json.dumps(document).encode()
            response.request, response.url = request, request.url
            return response

        with patch.object(HTTPAdapter, "send", side_effect=respond):
            self.assertEqual(recover_bell(self.ledger, plan, service, CRN, 0.04), "reconciled")
        self.assertEqual([request.path for request in requests], ["/api/v1/jobs", detail, detail, f"{detail}/metrics"])
        self.assertEqual(parse_qs(requests[0].query)["tags"], [attempt["tag"]])
        self.assertNotIn("exclude_params", parse_qs(requests[1].query))
        self.assertEqual(parse_qs(requests[2].query)["exclude_params"], ["true"])
        record = self.ledger.attempt(digest)
        self.assertEqual((record["outcome"], record["usage"]), ("job_failed", 40_000))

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
        client = self._mock_recovery_client(service)
        job._api_client = client
        service._decode_job.return_value = job
        client.raw_job.side_effect = lambda job_id: {"id": job_id, "params": job.inputs}
        for page, message in (
            (self._page(0, 0), "No matching job"),
            (None, "usable recovery listing"),
        ):
            client.jobs_get.return_value = page
            with self.assertRaisesRegex(CampaignError, message):
                recover_bell(self.ledger, plan, service, CRN)
            self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        client.jobs_get.return_value = self._page(1, 0, "mock-id")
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
        job.metrics.return_value = {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, 0.04), "reconciled")
        self.assertEqual(self.ledger.attempt(digest)["usage"], 40_000)
        job.result.assert_called_once()
        client.jobs_get.assert_called_with(limit=2, skip=0, job_tags=[attempt["tag"]], include_mocks=False)
        service.jobs.assert_not_called()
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
        client = self._mock_recovery_client(service)
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor", _api_client=client)
        job.backend.return_value.name = attempt["backend"]
        job.job_id.return_value = "wrong-id"
        job.inputs = {}
        service._decode_job.return_value = job
        client.jobs_get.return_value = self._page(1, 0, "wrong-id")
        client.raw_job.return_value = {"id": "wrong-id", "params": {"schema_version": "v1.0"}}
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        # Reproduce a row already written by the old implementation.
        with sqlite3.connect(self.ledger.path) as db:
            db.execute("UPDATE attempts SET job_id='wrong-id' WHERE manifest=?", (digest,))
        job.job_id.return_value = "correct-id"
        job.inputs = plan["payload"]["params"]
        job.status.return_value = "QUEUED"
        client.raw_job.reset_mock()
        client.jobs_get.return_value = self._page(1, 0, "correct-id")
        client.raw_job.side_effect = [
            RequestsApiError("not visible", status_code=404), {"id": "correct-id", "params": job.inputs},
        ]
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN), "waiting_for_terminal_result_incomplete")
        row = self.ledger.attempt(digest)
        self.assertEqual(row["job_id"], "correct-id")
        self.assertTrue(row["job_verified"])
        self.assertIn({"job_id": "wrong-id", "source": "legacy"}, row["candidates"])
        self.assertIn({"job_id": "wrong-id", "source": "payload_mismatch"}, row["candidates"])
        self.assertEqual(client.raw_job.call_args_list, [call("wrong-id"), call("correct-id")])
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
        service.active_instance.return_value = CRN
        client = self._mock_recovery_client(service)
        client.jobs_get.return_value = self._page(0, 0)
        client.raw_job.return_value = {"id": "saved-id", "params": plan["payload"]["params"]}
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor", creation_date=NOW, _api_client=client)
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
        client.jobs_get.return_value = self._page(1, 0, "saved-id")
        with self.assertRaisesRegex(CampaignError, "disagree"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, "0.03", as_displayed=True), "reconciled")
        row = self.ledger.attempt(digest)
        self.assertEqual((row["usage"], row["outcome"]), (33_000, "unavailable"))
        self.assertIn(NOW.isoformat(), row["result"])
        self.assertNotIn("private upstream detail", row["result"])
        client.raw_job.assert_called_with("saved-id")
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
        client = self._mock_recovery_client(service)
        client.jobs_get.side_effect = RequestsApiError("fixture upstream secret", status_code=403)
        target = SimpleNamespace(name=attempt["backend"])
        job = Mock(instance=CRN, tags=[attempt["tag"]], primitive_id="executor", creation_date=NOW, _api_client=client)
        job.job_id.return_value = "candidate-fixture"
        job.backend.return_value = target
        job.status.return_value = "ERROR"
        job.inputs = plan["payload"]["params"]
        raw = {"id": "candidate-fixture", "params": plan["payload"]["params"]}
        client.raw_job.return_value = raw
        service._decode_job.return_value = job
        return plan, digest, service, job, raw

    @staticmethod
    def _mock_recovery_client(service):
        client = service._active_api_client
        client._instance = CRN
        client._api.program_job.side_effect = lambda job_id: SimpleNamespace(get_url=lambda _: f"/jobs/{job_id}")
        client._session.get.side_effect = lambda path, **_: SimpleNamespace(
            json=lambda: client.raw_job(path.removeprefix("/jobs/")),
        )
        return client

    @staticmethod
    def _page(count, offset, *job_ids):
        return {"count": count, "offset": offset, "jobs": [{"id": job_id} for job_id in job_ids]}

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
            service.mock_calls.index(call._active_api_client.raw_job("candidate-fixture")),
            service.mock_calls.index(call._active_api_client.jobs_get(
                limit=2, skip=0, job_tags=[row["tag"]], include_mocks=False,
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
                service._active_api_client.raw_job.return_value = wire
                job.job_id.return_value = decoded_id
                job.instance = instance
                with self.assertRaisesRegex(CampaignError, "usable recovery listing|No unique workload"):
                    recover_bell(self.ledger, plan, service, CRN)
                self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        with sqlite3.connect(self.ledger.path) as db:
            db.execute("UPDATE attempts SET job_id=? WHERE manifest=?", ("../fixture", digest))
        service._active_api_client.raw_job.reset_mock()
        with self.assertRaisesRegex(CampaignError, "invalid format"):
            recover_bell(self.ledger, plan, service, CRN)
        service._active_api_client.raw_job.assert_not_called()
        job.result.assert_not_called()
        job.metrics.assert_not_called()
        service._run.assert_not_called()

    def test_support_candidate_cannot_bypass_validation_and_multiple_plausible_jobs(self):
        plan, digest, service, job, raw = self._recovery_fixture()
        with self.assertRaisesRegex(CampaignError, "valid private job ID"):
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="invalid id")
        client = service._active_api_client
        client.raw_job.assert_not_called()
        other = Mock(instance=CRN, tags=job.tags, primitive_id="executor", _api_client=client)
        other.job_id.return_value = "other-fixture"
        other.backend.return_value = job.backend.return_value
        other.inputs = job.inputs
        client.jobs_get.side_effect = None
        client.jobs_get.return_value = self._page(1, 0, "other-fixture")
        client.raw_job.side_effect = [raw, {**raw, "id": "other-fixture"}]
        service._decode_job.side_effect = [job, other]
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="candidate-fixture")
        row = self.ledger.attempt(digest)
        self.assertIn({"job_id": "candidate-fixture", "source": "ibm_support"}, row["candidates"])
        self.assertIsNone(row["job_id"])
        client.raw_job.side_effect = None
        service._decode_job.side_effect = None
        client.jobs_get.side_effect = RequestsApiError("fixture-private-error", status_code=403)
        self.assertEqual(
            recover_bell(self.ledger, plan, service, CRN, support_candidate_id="candidate-fixture"),
            "result_saved_listing_incomplete",
        )
        self.assertTrue(self.ledger.attempt(digest)["job_verified"])
        self.assertIsNone(self.ledger.attempt(digest)["usage"])
        service._run.assert_not_called()

    def test_historical_listing_candidates_need_positive_disposition(self):
        plan, digest, service, job, raw = self._recovery_fixture()
        client = service._active_api_client
        first_id = raw["id"]
        other_id = "other-fixture"
        client.jobs_get.side_effect = None
        client.jobs_get.return_value = self._page(2, 0, first_id, other_id)
        with self.assertRaisesRegex(CampaignError, "Multiple jobs"):
            recover_bell(self.ledger, plan, service, CRN)
        client.jobs_get.return_value = self._page(1, 0, first_id)
        other = Mock(instance=CRN, tags=job.tags, primitive_id="executor", _api_client=client)
        other.job_id.return_value = other_id
        other.backend.return_value = job.backend.return_value
        service._decode_job.side_effect = lambda item: job if item["id"] == first_id else other
        job.metrics.return_value = {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}

        # The other workload is absent from the listing, but both still match directly.
        client.raw_job.side_effect = lambda ident: {**raw, "id": ident}
        with self.assertRaisesRegex(CampaignError, "No unique workload"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        self.assertIsNone(self.ledger.attempt(digest)["usage"])
        client.raw_job.side_effect = [raw, RequestsApiError("not visible", status_code=404)]
        with self.assertRaisesRegex(CampaignError, "coverage is incomplete"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        pending = self.ledger.attempt(digest)
        self.assertTrue(pending["job_verified"])
        self.assertIsNotNone(pending["result"])
        self.assertIsNone(pending["usage"])
        self.assertIn({"job_id": other_id, "source": "tag_listing"}, pending["candidates"])
        self.assertIn({"job_id": other_id, "source": "direct_not_found"}, pending["candidates"])
        job.metrics.assert_not_called()

        # Missing wire evidence is not a positive mismatch.
        client.raw_job.side_effect = [raw, {"id": other_id, "params": {}}]
        with self.assertRaisesRegex(CampaignError, "coverage is incomplete"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        client.raw_job.side_effect = [raw, {"id": other_id, "params": {"schema_version": "v1.0"}}]
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True), "reconciled")
        settled = self.ledger.attempt(digest)
        self.assertEqual(settled["usage"], 40_000)
        self.assertIn({"job_id": other_id, "source": "payload_mismatch"}, settled["candidates"])
        self.assertIn({"job_id": other_id, "source": "tag_listing"}, settled["candidates"])

    def test_new_candidate_during_metrics_read_blocks_settlement(self):
        plan, digest, service, job, _ = self._recovery_fixture()
        client = service._active_api_client
        client.jobs_get.side_effect = None
        client.jobs_get.return_value = self._page(1, 0, "candidate-fixture")

        def metrics():
            self.ledger.observe_candidate(digest, "new-fixture", "tag_listing")
            return {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}

        job.metrics.side_effect = metrics
        with self.assertRaisesRegex(CampaignError, "Additional recovery candidates"):
            recover_bell(self.ledger, plan, service, CRN, "0.04", as_displayed=True)
        self.assertIsNone(self.ledger.attempt(digest)["usage"])

    def test_malformed_recovery_pages_cannot_settle_an_independently_verified_job(self):
        plan, digest, service, job, _ = self._recovery_fixture()
        self.ledger.observe_candidate(digest, "candidate-fixture", "dispatch")
        client = service._active_api_client
        first = self._page(2, 0, "candidate-fixture")
        for label, pages, coverage, page_limit in (
            ("shrinks", [first, self._page(1, 1)], "inconsistent_pagination", 20),
            ("increases", [first, self._page(3, 1, "second", "third")], "inconsistent_pagination", 20),
            ("offset", [self._page(1, 50, "candidate-fixture")], "inconsistent_pagination", 20),
            ("stalled", [self._page(1, 0)], "no_page_progress", 20),
            ("duplicate", [first, self._page(2, 1, "candidate-fixture")], "invalid_or_duplicate_row", 20),
            ("cap", [first], "page_limit", 1),
        ):
            with self.subTest(label=label), patch.object(physical_bell, "_RECOVERY_PAGE_LIMIT", page_limit):
                client.jobs_get.reset_mock()
                client.jobs_get.side_effect = pages
                with self.assertRaisesRegex(CampaignError, "coverage is incomplete"):
                    recover_bell(self.ledger, plan, service, CRN, 0.04)
                attempt = self.ledger.attempt(digest)
                self.assertTrue(attempt["job_verified"])
                self.assertIsNone(attempt["usage"])
                self.assertIn({"status": coverage, "http_status": None}, attempt["recovery_listings"])
                self.assertEqual([request.kwargs["skip"] for request in client.jobs_get.call_args_list],
                                 list(range(len(pages))))
        job.metrics.assert_not_called()
        service.jobs.assert_not_called()

    def test_listing_contradicting_direct_404_needs_fresh_scoped_read(self):
        plan, digest, service, job, raw = self._recovery_fixture()
        self.ledger.observe_candidate(digest, "candidate-fixture", "dispatch")
        client = service._active_api_client
        client.jobs_get.side_effect = None
        client.jobs_get.return_value = self._page(1, 0, "candidate-fixture")
        missing = RequestsApiError("fixture private text", status_code=404)
        client.raw_job.side_effect = [missing, missing]
        with self.assertRaisesRegex(CampaignError, "usable recovery listing or direct match"):
            recover_bell(self.ledger, plan, service, CRN, 0.04)
        row = self.ledger.attempt(digest)
        self.assertFalse(row["job_verified"])
        self.assertIsNone(row["result"])
        self.assertIsNone(row["usage"])
        for source in ("direct_not_found", "direct_404_listing_conflict"):
            self.assertIn({"job_id": "candidate-fixture", "source": source}, row["candidates"])
        self.assertNotIn("fixture private text", json.dumps(row))
        self.assertEqual(client.raw_job.call_count, 2)
        job.metrics.assert_not_called()

        client.raw_job.side_effect = [missing, raw]
        job.metrics.return_value = {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}
        self.assertEqual(recover_bell(self.ledger, plan, service, CRN, 0.04), "reconciled")
        self.assertEqual(client.raw_job.call_count, 4)
        self.assertEqual(self.ledger.attempt(digest)["usage"], 40_000)

    def test_scope_changes_block_result_persistence_and_settlement(self):
        for operation in ("status", "result", "metrics"):
            with self.subTest(operation=operation), TemporaryDirectory() as scratch:
                self.ledger = CampaignLedger(Path(scratch))
                plan, digest, service, job, _ = self._recovery_fixture()
                self.ledger.observe_candidate(digest, "candidate-fixture", "dispatch")
                client = service._active_api_client
                client.jobs_get.side_effect = None
                client.jobs_get.return_value = self._page(1, 0, "candidate-fixture")

                def changed_status():
                    service.active_instance.return_value = "fixture-other-instance"
                    return "DONE"

                def changed_result():
                    job._api_client = Mock(_instance=CRN)
                    return []

                def changed_metrics():
                    service._active_api_client = Mock(_instance=CRN)
                    return {"usage": {"status": "complete", "value": 0.04, "unit": "resource_units"}}

                job.status.return_value = "DONE" if operation == "result" else "ERROR"
                getattr(job, operation).side_effect = {
                    "status": changed_status, "result": changed_result, "metrics": changed_metrics,
                }[operation]
                with self.assertRaisesRegex(CampaignError, "bound Open instance|SDK client changed|job binding changed"):
                    recover_bell(self.ledger, plan, service, CRN, 0.04)
                row = self.ledger.attempt(digest)
                self.assertEqual(row["result"] is not None, operation == "metrics")
                self.assertIsNone(row["usage"])
                self.assertIsNone(row["disposition"])
