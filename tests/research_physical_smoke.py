"""Pinned SDK and synthetic recovery tests for the physical Bell boundary."""

from copy import deepcopy
from datetime import timedelta
import socket
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from qiskit_ibm_runtime import QiskitRuntimeService
from qiskit_ibm_runtime.fake_provider import FakeManilaV2

from scripts import plan_physical_campaign as planner
from src.hardware_benchmarking.physical_bell import plan_bell, recover_bell, verified_binding
from src.hardware_benchmarking.physical_campaign import (
    CampaignError, CampaignLedger, approval_proposal, instance_fingerprint, manifest_digest,
)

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
        for ambiguous, message in (([], "No job"), ([job, job], "Multiple jobs"), (None, "usable recovery listing")):
            service.jobs.return_value = ambiguous
            with self.assertRaisesRegex(CampaignError, message):
                recover_bell(self.ledger, plan, service, CRN)
            self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        service.jobs.return_value = [job]
        job.tags = ["wrong-tag"]
        with self.assertRaisesRegex(CampaignError, "instance or tag"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertIsNone(self.ledger.attempt(digest)["job_id"])
        job.tags = [attempt["tag"]]
        job.backend.return_value = SimpleNamespace(name="wrong-target")
        with self.assertRaisesRegex(CampaignError, "target or primitive differs"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertEqual(self.ledger.attempt(digest)["job_id"], "mock-id")
        job.result.assert_not_called()
        job.backend.return_value = backend
        job.inputs = {}
        with self.assertRaisesRegex(CampaignError, "parameters disagree"):
            recover_bell(self.ledger, plan, service, CRN)
        self.assertEqual(self.ledger.attempt(digest)["job_id"], "mock-id")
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
        service.jobs.assert_called_with(limit=2, instance=CRN, job_tags=[attempt["tag"]], include_mocks=False)
        service.job.assert_not_called()
        service._run.assert_not_called()
