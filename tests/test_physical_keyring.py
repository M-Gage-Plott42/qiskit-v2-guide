"""Synthetic tests for the optional Secret Service credential boundary."""

from contextlib import nullcontext
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.hardware_benchmarking import physical_keyring as ring
from src.hardware_benchmarking.physical_campaign import CampaignError, canonical_json
from tests.test_physical_campaign import CRN, fixture


class SecretPairTests(unittest.TestCase):
    def setUp(self):
        self.plan, _, _ = fixture()
        self.collection = Mock()
        self.item = Mock()
        self.item.is_locked.return_value = False
        self.collection.search_items.return_value = [self.item]
        patcher = patch.object(ring, "_collection", return_value=nullcontext(self.collection))
        self.open_collection = patcher.start()
        self.addCleanup(patcher.stop)

    def test_enrollment_keeps_both_values_in_one_secret_and_no_public_attributes(self):
        ring.enroll_credentials(self.plan, "synthetic-key", CRN)
        label, attributes, payload = self.collection.create_item.call_args.args
        kwargs = self.collection.create_item.call_args.kwargs
        self.assertNotIn(CRN, json.dumps(attributes))
        self.assertEqual(attributes["instance_sha256"], self.plan["instance_fingerprint"])
        self.assertNotIn("synthetic-key", label)
        self.assertEqual(json.loads(payload), {"version": 1, "key": "synthetic-key", "crn": CRN})
        self.assertEqual(kwargs, {"replace": True, "content_type": "application/json"})

    def test_retrieval_rechecks_the_record_crn_against_the_manifest(self):
        self.item.get_secret.return_value = canonical_json({"version": 1, "key": "synthetic-key", "crn": CRN})
        self.assertEqual(ring.saved_credentials(self.plan), ("synthetic-key", CRN))
        self.item.get_secret.return_value = canonical_json({
            "version": 1, "key": "synthetic-key", "crn": CRN.replace("synthetic-instance", "different"),
        })
        with self.assertRaisesRegex(CampaignError, "differs from the priced Open instance"):
            ring.saved_credentials(self.plan)

    def test_wrong_enrollment_crn_and_preview_never_open_the_service(self):
        with self.assertRaisesRegex(CampaignError, "differs from the priced Open instance"):
            ring.enroll_credentials(self.plan, "synthetic-key", CRN.replace("synthetic-instance", "different"))
        preview = {**self.plan, "scope": "snapshot_preview"}
        with self.assertRaisesRegex(CampaignError, "Open-instance Bell"):
            ring.saved_credentials(preview)
        self.open_collection.assert_not_called()

    def test_missing_or_duplicate_match_never_reads_or_replaces_credentials(self):
        self.collection.search_items.return_value = []
        with self.assertRaisesRegex(CampaignError, "No keyring entry"):
            ring.saved_credentials(self.plan)
        self.collection.search_items.return_value = [self.item, self.item]
        with self.assertRaisesRegex(CampaignError, "Multiple keyring entries"):
            ring.saved_credentials(self.plan)
        with self.assertRaisesRegex(CampaignError, "Multiple keyring entries"):
            ring.enroll_credentials(self.plan, "synthetic-key", CRN)
        self.item.get_secret.assert_not_called()
        self.collection.create_item.assert_not_called()

    def test_locked_item_refuses_to_read_it(self):
        self.item.is_locked.return_value = True
        with self.assertRaisesRegex(CampaignError, "Unlock the Bell credentials"):
            ring.saved_credentials(self.plan)
        self.item.get_secret.assert_not_called()


class SecretServiceTests(unittest.TestCase):
    def fake_modules(self):
        class BusError(Exception):
            pass

        self.connection = Mock()
        self.collection = Mock()
        self.collection.is_locked.return_value = False
        self.get_alias = Mock(return_value=self.collection)
        return {
            "secretstorage": SimpleNamespace(dbus_init=Mock(return_value=self.connection)),
            "secretstorage.collection": SimpleNamespace(get_collection_by_alias=self.get_alias),
            "secretstorage.exceptions": SimpleNamespace(SecretStorageException=BusError),
            "jeepney.wrappers": SimpleNamespace(DBusErrorResponse=BusError),
        }

    def test_only_existing_default_collection_and_locked_state_is_fail_closed(self):
        modules = self.fake_modules()
        with patch.dict("sys.modules", modules):
            with ring._collection() as collection:
                self.assertIs(collection, self.collection)
            self.get_alias.assert_called_once_with(self.connection, "default")
            self.connection.close.assert_called_once()
            self.collection.is_locked.return_value = True
            with self.assertRaisesRegex(CampaignError, "Unlock the default GNOME Keyring"):
                with ring._collection():
                    self.fail("Locked collection was returned")
            self.collection.unlock.assert_not_called()

    def test_service_diagnostic_redacts_backend_exception_details(self):
        modules = self.fake_modules()
        self.get_alias.side_effect = modules["secretstorage.exceptions"].SecretStorageException("synthetic-secret")
        with patch.dict("sys.modules", modules):
            with self.assertRaisesRegex(CampaignError, "GNOME Keyring is unavailable") as error:
                with ring._collection():
                    self.fail("Unexpected collection")
        self.assertNotIn("synthetic-secret", str(error.exception))

    def test_missing_optional_package_has_an_install_hint(self):
        with patch.dict("sys.modules", {"secretstorage": None}):
            with self.assertRaisesRegex(CampaignError, "requirements-keyring.txt"):
                with ring._collection():
                    self.fail("Unexpected collection")
