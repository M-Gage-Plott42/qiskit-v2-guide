"""Exercise the private ledger and single-send HTTP boundary without any IBM access."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import http.client
import json
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from src.hardware_benchmarking import physical_campaign as campaign


CRN = "crn:v1:bluemix:public:quantum-computing:us-east:a/" + "a" * 32 + ":synthetic-instance::"
NOW = datetime(2026, 12, 3, 19, tzinfo=UTC)


def fixture():
    instance = campaign.instance_fingerprint(CRN)
    stamp = NOW.isoformat()
    target = {"backend": "test-device", "sha256": "c" * 64}
    plan = {
        "scope": "open_plan_candidate", "instance_fingerprint": instance, "stage": "bell",
        "target": target, "reserve_micro_ru": 250_000, "expanded_executions": 768,
        "payload": {"program_id": "executor", "backend": target["backend"],
                    "params": {"schema_version": "v2.0", "quantum_program": {"shots": 256}}},
    }
    binding = {
        "instance_fingerprint": instance, "plan": "open", "operational": True,
        "backend": target["backend"], "target_sha256": target["sha256"], "checked_at": stamp,
        "manifest_sha256": campaign.manifest_digest(plan),
    }
    quota = {"instance_fingerprint": instance, "checked_at": stamp,
             "remaining_regular_micro_ru": 10_000_000, "pending_workloads": 0}
    return plan, binding, quota


class CampaignTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.ledger = campaign.CampaignLedger(self.directory)
        self.plan, self.binding, self.quota = fixture()
        self.proposal = campaign.approval_proposal([self.plan])
        self.approval = campaign.manifest_digest(self.proposal)

    def reserve(self):
        return self.ledger.reserve(self.plan, self.proposal, self.approval, self.binding, self.quota, NOW)

    def test_preview_and_changed_manifest_cannot_be_approved(self):
        preview = dict(self.plan, scope="snapshot_preview", instance_fingerprint=None)
        with self.assertRaises(campaign.CampaignError):
            campaign.approval_proposal([preview])
        with self.assertRaisesRegex(campaign.CampaignError, "Explicit approval"):
            self.ledger.reserve(dict(self.plan, edited=True), self.proposal, self.approval, self.binding, self.quota, NOW)
        with self.assertRaisesRegex(campaign.CampaignError, "Explicit approval"):
            self.ledger.reserve(self.plan, self.proposal, "", self.binding, self.quota, NOW)

    def test_fails_closed_before_reservation_for_stale_or_wrong_authority(self):
        for field, value in (
            ("plan", "pay_as_you_go"), ("target_sha256", "d" * 64),
            ("checked_at", (NOW - timedelta(minutes=6)).isoformat()), ("operational", False),
            ("manifest_sha256", "e" * 64),
        ):
            with self.subTest(field=field), self.assertRaises(campaign.CampaignError):
                binding = dict(self.binding, **{field: value})
                self.ledger.reserve(self.plan, self.proposal, self.approval, binding, self.quota, NOW)
        for field, value in (
            ("pending_workloads", 1), ("remaining_regular_micro_ru", 749_999),
            ("checked_at", (NOW - timedelta(minutes=6)).isoformat()),
        ):
            with self.subTest(quota=field), self.assertRaises(campaign.CampaignError):
                quota = dict(self.quota, **{field: value})
                self.ledger.reserve(self.plan, self.proposal, self.approval, self.binding, quota, NOW)

    def test_unique_reservation_survives_concurrency_and_reopen(self):
        def claim():
            try:
                return self.reserve()
            except campaign.CampaignError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        (attempt,) = [result for result in results if result is not None]
        reopened = campaign.CampaignLedger(self.directory)
        self.assertEqual(reopened.attempt(attempt["manifest"])["tag"], attempt["tag"])
        self.assertIsNone(reopened.attempt(attempt["manifest"])["job_id"])
        with self.assertRaisesRegex(campaign.CampaignError, "already has an attempt"):
            reopened.reserve(self.plan, self.proposal, self.approval, self.binding, self.quota, NOW)

    def test_dispatch_persists_reservation_before_post_and_id_after_ack(self):
        digest = campaign.manifest_digest(self.plan)

        def post(payload, _token, _crn):
            attempt = self.ledger.attempt(digest)
            self.assertIsNone(attempt["job_id"])
            self.assertEqual(attempt["reserved"], 250_000)
            self.assertEqual(payload["tags"], [attempt["tag"]])
            self.assertNotIn("session_id", payload)
            return {"id": "synthetic-job", "backend": payload["backend"], "http_status": 200}

        with patch.object(campaign, "post_job_once", side_effect=post) as transport:
            row = campaign.dispatch_approved_bell(self.ledger, self.plan, self.proposal, self.approval,
                                                  self.binding, self.quota, CRN, "synthetic-token", NOW)
        self.assertEqual(row["id"], "synthetic-job")
        observed = self.ledger.attempt(digest)
        self.assertIsNone(observed["job_id"])
        self.assertEqual(observed["candidates"], [{"job_id": "synthetic-job", "source": "dispatch"}])
        self.assertEqual(observed["diagnostic"]["attempted_at"], NOW.isoformat())
        self.assertEqual(transport.call_count, 1)

    def test_lost_acknowledgement_keeps_budget_reserved_and_never_resends(self):
        error = campaign.AcknowledgementUnknown(
            "sensitive upstream text", "http_status", 503,
            metadata={"unrecognized": "sensitive upstream text", "error_codes": [4317]},
        )
        with patch.object(campaign, "post_job_once", side_effect=error) as post:
            with self.assertRaises(campaign.AcknowledgementUnknown):
                campaign.dispatch_approved_bell(self.ledger, self.plan, self.proposal, self.approval,
                                                self.binding, self.quota, CRN, "synthetic-token", NOW)
            with self.assertRaisesRegex(campaign.CampaignError, "already has an attempt"):
                campaign.dispatch_approved_bell(self.ledger, self.plan, self.proposal, self.approval,
                                                self.binding, self.quota, CRN, "synthetic-token", NOW)
        post.assert_called_once()
        row = campaign.read_attempt_status(self.directory, campaign.manifest_digest(self.plan))
        self.assertIsNone(row["usage"])
        self.assertEqual(row["diagnostic"]["phase"], "http_status")
        self.assertEqual(row["diagnostic"]["http_status"], 503)
        self.assertNotIn(b"sensitive upstream text", self.ledger.path.read_bytes())

    def test_unexpected_success_status_preserves_job_id_for_recovery(self):
        result = {"id": "synthetic-job", "backend": "test-device", "http_status": 202}
        with patch.object(campaign, "post_job_once", return_value=result) as post:
            with self.assertRaisesRegex(campaign.AcknowledgementUnknown, "ID was saved"):
                campaign.dispatch_approved_bell(self.ledger, self.plan, self.proposal, self.approval,
                                                self.binding, self.quota, CRN, "synthetic-token", NOW)
        post.assert_called_once()
        row = campaign.read_attempt_status(self.directory, campaign.manifest_digest(self.plan))
        self.assertIsNone(row["job_id"])
        self.assertEqual(row["candidates"], [{"job_id": "synthetic-job", "source": "dispatch"}])
        self.assertEqual(row["diagnostic"]["phase"], "uncertain_acceptance")
        self.assertEqual(row["diagnostic"]["http_status"], 202)
        self.assertIsNone(row["usage"])

    def test_status_reads_legacy_ledger_without_migrating_it(self):
        attempt = self.reserve()
        db = sqlite3.connect(self.ledger.path)
        try:
            db.execute("DROP TABLE dispatch_diagnostics")
        finally:
            db.close()
        before = self.ledger.path.read_bytes()
        row = campaign.read_attempt_status(self.directory, attempt["manifest"])
        self.assertEqual(row, {**attempt, "diagnostic": None})
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_changed_encoded_shots_rejected_even_with_new_digest(self):
        changed = deepcopy(self.plan)
        changed["payload"]["params"]["quantum_program"]["shots"] = 1024
        proposal = campaign.approval_proposal([changed])
        binding = dict(self.binding, manifest_sha256=campaign.manifest_digest(changed))
        with patch.object(campaign, "post_job_once", side_effect=AssertionError("submission forbidden")):
            with self.assertRaisesRegex(campaign.CampaignError, "payload"):
                campaign.dispatch_approved_bell(self.ledger, changed, proposal, campaign.manifest_digest(proposal),
                                                binding, self.quota, CRN, "synthetic-token", NOW)

    def test_pending_zero_disagreement_and_overrun_remain_conservative(self):
        row = self.reserve()
        digest = row["manifest"]
        self.ledger.bind_verified_job(digest, "mock-id")
        self.ledger.save_result(digest, "mock-id", {
            "source": "physical_qpu", "manifest_sha256": digest, "outcome": "control_passed",
        })
        for state, reported, dashboard in (("pending", 0, 0), ("complete", 0.23, 0.22)):
            with self.subTest(state=state), self.assertRaises(campaign.CampaignError):
                self.ledger.settle(digest, "mock-id", {
                    "usage": {"status": state, "unit": "resource_units", "value": reported},
                }, dashboard)
            self.assertIsNone(self.ledger.attempt(digest)["usage"])
        self.ledger.settle(digest, "mock-id", {"usage": {
            "status": "complete", "unit": "resource_units", "value": 0.3,
        }}, 0.3)
        self.assertEqual(self.ledger.attempt(digest)["usage"], 300_000)
        second = dict(self.plan, attempt_label="separately proposed")
        proposal = campaign.approval_proposal([second])
        with self.assertRaisesRegex(campaign.CampaignError, "overrun"):
            self.ledger.reserve(second, proposal, campaign.manifest_digest(proposal),
                                dict(self.binding, manifest_sha256=campaign.manifest_digest(second)), self.quota, NOW)

    def test_private_manifest_is_immutable_and_restricts_permissions(self):
        output = campaign.save_manifest(self.directory, self.plan)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(campaign.save_manifest(self.directory, self.plan), output)
        output.write_text("{}")
        with self.assertRaisesRegex(campaign.CampaignError, "immutable"):
            campaign.save_manifest(self.directory, self.plan)

    def test_later_stage_requires_resolved_predecessor(self):
        ghz = dict(self.plan, stage="ghz")
        proposal = campaign.approval_proposal([self.plan, ghz])
        with self.assertRaisesRegex(campaign.CampaignError, "prerequisite"):
            self.ledger.reserve(ghz, proposal, campaign.manifest_digest(proposal),
                                dict(self.binding, manifest_sha256=campaign.manifest_digest(ghz)), self.quota, NOW)

    def test_evidence_backed_nonadmission_keeps_the_attempt_and_does_not_unlock_ghz(self):
        row = self.reserve()
        digest = row["manifest"]
        evidence = {
            "manifest_sha256": digest, "instance_fingerprint": row["instance"], "tag": row["tag"],
            "source": "ibm_support", "reference": "synthetic reviewed confirmation",
            "disposition": "no_workload_and_no_usage",
        }
        for invalid in (dict(evidence, source="empty_listing"), dict(evidence, tag="wrong-tag")):
            with self.assertRaises(campaign.CampaignError):
                self.ledger.close_not_admitted(digest, invalid, campaign.manifest_digest(invalid), NOW)
        with self.assertRaises(campaign.CampaignError):
            self.ledger.close_not_admitted(digest, evidence, "", NOW)
        self.assertIsNone(self.ledger.attempt(digest)["disposition"])
        self.ledger.close_not_admitted(digest, evidence, campaign.manifest_digest(evidence), NOW)
        closed = self.ledger.attempt(digest)
        self.assertEqual(closed["disposition"], "not_admitted")
        self.assertEqual(closed["tag"], row["tag"])
        for key in ("job_id", "usage", "result"):
            self.assertIsNone(closed[key])
        with self.assertRaisesRegex(campaign.CampaignError, "already has an attempt"):
            self.reserve()
        ghz = dict(self.plan, stage="ghz")
        proposal = campaign.approval_proposal([ghz])
        with self.assertRaisesRegex(campaign.CampaignError, "prerequisite"):
            self.ledger.reserve(ghz, proposal, campaign.manifest_digest(proposal),
                                dict(self.binding, manifest_sha256=campaign.manifest_digest(ghz)), self.quota, NOW)
        replacement = dict(self.plan, separately_proposed=True)
        proposal = campaign.approval_proposal([replacement])
        allowed = self.ledger.reserve(replacement, proposal, campaign.manifest_digest(proposal),
                                      dict(self.binding, manifest_sha256=campaign.manifest_digest(replacement)),
                                      self.quota, NOW)
        self.assertNotEqual(allowed["manifest"], digest)


class TransportTests(unittest.TestCase):
    def test_response_metadata_classifies_content_and_bounds_vendor_traces(self):
        from types import SimpleNamespace

        headers = {
            "uber-trace-id": "abcdef0123456789:0123abcd:0:1",
            "cf-ray": "abcdef0123456789-ORD",
            "content-type": "application/problem+json; charset=utf-8",
            "x-request-id": "a" * 129,
            "x-correlation-id": "fixture\r\nAuthorization",
            "authorization": "Bearer fixture-secret",
            "set-cookie": "private=fixture-cookie",
        }
        response = SimpleNamespace(getheader=headers.get)
        document = {"error": {"code": "403", "message": "fixture private body"},
                    "errors": [{"code": "9999999"}, {"code": True}, {"code": -1}, {"code": "034"}]}
        self.assertEqual(campaign.response_metadata(response, document), {
            "content_type": "json", "error_codes": [403, 34],
            "correlation_ids": {"uber-trace-id": headers["uber-trace-id"], "cf-ray": headers["cf-ray"]},
        })
        headers.update({"uber-trace-id": "ff:not-hex:0:1", "cf-ray": "abcdef0123456789-fixture",
                        "content-type": "text/html; charset=utf-8"})
        self.assertEqual(campaign.response_metadata(response), {
            "content_type": "html", "error_codes": [], "correlation_ids": {},
        })
        for malformed in ("text/html\r\nprivate", "text/html;" + "a" * 256, "invalid"):
            headers["content-type"] = malformed
            self.assertNotIn("content_type", campaign.response_metadata(response))

    def test_http_error_records_only_allowed_response_metadata(self):
        from unittest.mock import Mock

        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 403
        response.getheader.side_effect = lambda key: {"x-request-id": "fixture-trace"}.get(key)
        response.read.return_value = (
            b'{"error":{"code":"4317","message":"private text"},"errors":[{"code":4317}],"secret":"fixture-secret"}'
        )
        with patch.object(campaign.http.client, "HTTPSConnection", return_value=connection):
            with self.assertRaises(campaign.AcknowledgementUnknown) as error:
                campaign.post_job_once({"backend": "test-device"}, "synthetic-token", CRN)
        self.assertEqual(error.exception.http_status, 403)
        self.assertEqual(error.exception.metadata, {"correlation_ids": {"x-request-id": "fixture-trace"},
                                                    "error_codes": [4317]})
        connection.request.assert_called_once()
        connection.sock.settimeout.assert_called_once_with(900)

    def test_single_http_request_for_redirect_server_error_and_lost_acknowledgement(self):
        for response, phase, status in (
            (b"HTTP/1.1 307 Temporary Redirect\r\nLocation: http://not-used\r\nContent-Length: 0\r\n\r\n",
             "http_status", 307),
            (b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n", "http_status", 503),
            (b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nbad", "response_body", 200),
            (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}", "missing_job_id", 200),
            (b"", "response_headers", None),
        ):
            with self.subTest(response=response):
                client, server = socket.socketpair()
                connection = http.client.HTTPConnection("offline-test")
                connection.sock = client
                wire = []

                def read_request():
                    with server, server.makefile("rb") as stream:
                        line = stream.readline()
                        headers = http.client.parse_headers(stream)
                        body = stream.read(int(headers["Content-Length"]))
                        wire.append((line, headers, body))
                        if response:
                            server.sendall(response)

                thread = Thread(target=read_request, daemon=True)
                thread.start()
                with patch.object(campaign.http.client, "HTTPSConnection", return_value=connection) as factory:
                    with self.assertRaises(campaign.AcknowledgementUnknown) as error:
                        campaign.post_job_once({"backend": "test-device"}, "synthetic-token", CRN)
                self.assertEqual((error.exception.phase, error.exception.http_status), (phase, status))
                thread.join(2)
                self.assertFalse(thread.is_alive())
                factory.assert_called_once_with("quantum.cloud.ibm.com", timeout=30)
                self.assertEqual(len(wire), 1)
                self.assertEqual(wire[0][0], b"POST /api/v1/jobs HTTP/1.1\r\n")
                self.assertEqual(wire[0][1]["Service-CRN"], CRN)
                self.assertEqual(json.loads(wire[0][2]), {"backend": "test-device"})
