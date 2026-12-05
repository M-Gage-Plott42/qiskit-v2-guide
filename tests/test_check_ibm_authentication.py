"""Offline tests for the explicitly opt-in IBM Quantum access check."""

from contextlib import redirect_stderr, redirect_stdout
from getpass import GetPassWarning
from io import StringIO
import logging
import unittest
from unittest.mock import Mock, patch
import warnings

from scripts import check_ibm_authentication as authentication


TOKEN = "synthetic-api-key"
INSTANCE_CRN = "crn:v1:bluemix:public:quantum-computing:us-east:a/00000000000000000000000000000000:fake::"


class CheckIbmAuthenticationTests(unittest.TestCase):
    def test_default_does_not_prompt_or_construct_a_service(self):
        with (
            patch("sys.argv", ["check_ibm_authentication"]),
            patch.object(authentication, "version") as metadata,
            patch.object(authentication, "getpass") as prompt,
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(authentication.main(), 0)
        self.assertIn("inactive", output.getvalue())
        metadata.assert_not_called()
        prompt.assert_not_called()

    def test_opt_in_requires_a_real_terminal(self):
        with (
            patch("sys.argv", ["check_ibm_authentication", "--authenticate"]),
            patch.object(authentication.sys.stdin, "isatty", return_value=False),
            patch.object(authentication, "getpass") as prompt,
            redirect_stderr(StringIO()) as error,
            self.assertRaises(SystemExit) as exit_status,
        ):
            authentication.main()
        self.assertEqual(exit_status.exception.code, 1)
        self.assertIn("interactive terminal", error.getvalue())
        prompt.assert_not_called()

    def test_opt_in_requires_the_pinned_runtime(self):
        with (
            patch("sys.argv", ["check_ibm_authentication", "--authenticate"]),
            patch.object(authentication.sys.stdin, "isatty", return_value=True),
            patch.object(authentication, "version", return_value="0.50.0"),
            patch.object(authentication, "getpass") as prompt,
            redirect_stderr(StringIO()) as error,
            self.assertRaises(SystemExit) as exit_status,
        ):
            authentication.main()
        self.assertEqual(exit_status.exception.code, 1)
        self.assertIn("requirements-runtime.txt", error.getvalue())
        prompt.assert_not_called()

    def test_invalid_credentials_are_rejected_before_discovery(self):
        service_factory = Mock()
        for token, crn in (
            ("", INSTANCE_CRN),
            ("synthetic key", INSTANCE_CRN),
            (TOKEN, "auto"),
            (TOKEN, "instance name"),
            (TOKEN, INSTANCE_CRN.replace("us-east", "eu-de")),
        ):
            with self.subTest(token_present=bool(token), instance=crn):
                with self.assertRaises(authentication.ReadinessError):
                    authentication.check_access(token, crn, service_factory)
        service_factory.assert_not_called()

    def test_service_construction_and_scope_are_explicit_and_read_only(self):
        service = Mock(spec_set=["instances", "active_instance", "backends"])
        service.instances.return_value = [{"crn": INSTANCE_CRN, "plan": "open", "name": "private"}]
        service.active_instance.return_value = INSTANCE_CRN
        service.backends.return_value = [object(), object()]
        service_factory = Mock(return_value=service)

        self.assertEqual(authentication.check_access(TOKEN, INSTANCE_CRN, service_factory), 2)
        service_factory.assert_called_once_with(
            channel="ibm_quantum_platform", token=TOKEN, instance=INSTANCE_CRN, verify=True,
        )
        service.backends.assert_called_once_with(
            instance=INSTANCE_CRN, operational=True, simulator=False, include_mocks=False,
        )
        self.assertEqual(service.active_instance.call_count, 2)

    def test_manual_cli_reports_only_sanitized_access_result(self):
        runtime = Mock()
        service = runtime.QiskitRuntimeService.return_value
        service.instances.return_value = [{"crn": INSTANCE_CRN, "plan": "open", "name": "synthetic-private"}]
        service.active_instance.return_value = INSTANCE_CRN
        service.backends.return_value = [Mock(name="synthetic-private-backend")]
        with (
            patch("sys.argv", ["check_ibm_authentication", "--authenticate"]),
            patch.object(authentication.sys.stdin, "isatty", return_value=True),
            patch.object(authentication, "version", return_value=authentication.RUNTIME_VERSION),
            patch.object(authentication, "getpass", side_effect=[TOKEN, INSTANCE_CRN]),
            patch.dict("sys.modules", {"qiskit_ibm_runtime": runtime}),
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(authentication.main(), 0)
        self.assertIn("backends visible: 1", output.getvalue())
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertNotIn(INSTANCE_CRN, output.getvalue())
        self.assertNotIn("synthetic-private", output.getvalue())

    def test_explicit_scope_can_be_verified_without_discovering_operational_backends(self):
        service = Mock()
        service.instances.return_value = [{"crn": INSTANCE_CRN, "plan": "open"}]
        service.active_instance.return_value = INSTANCE_CRN
        reader = Mock(return_value="recovery status")
        result = authentication.read_open_instance(
            TOKEN, INSTANCE_CRN, Mock(return_value=service), reader, discover_backends=False,
        )
        self.assertEqual(result, "recovery status")
        reader.assert_called_once_with(service, [])
        service.backends.assert_not_called()
        self.assertEqual(service.active_instance.call_count, 2)

    def test_missing_paid_and_ambiguous_instances_fail_before_backend_discovery(self):
        valid_entry = {"crn": INSTANCE_CRN, "plan": "open"}
        for entries in (
            [],
            [{"crn": "other", "plan": "open"}],
            [{"crn": INSTANCE_CRN, "plan": "pay-as-you-go"}],
            [valid_entry, valid_entry],
            [{"crn": INSTANCE_CRN}],
        ):
            with self.subTest(entries=entries):
                service = Mock()
                service.instances.return_value = entries
                service.active_instance.return_value = INSTANCE_CRN
                with self.assertRaisesRegex(authentication.ReadinessError, "verify the exact"):
                    authentication.check_access(TOKEN, INSTANCE_CRN, Mock(return_value=service))
                service.backends.assert_not_called()

    def test_active_instance_switch_and_empty_backend_list_fail_closed(self):
        for active_instances, backends, message in (
            (["other"], [], "verify the exact"),
            ([INSTANCE_CRN, "other"], [object()], "verify the exact"),
            ([INSTANCE_CRN, INSTANCE_CRN], [], "No operational physical backend"),
        ):
            with self.subTest(expected=message):
                service = Mock()
                service.instances.return_value = [{"crn": INSTANCE_CRN, "plan": "open"}]
                service.active_instance.side_effect = active_instances
                service.backends.return_value = backends
                with self.assertRaisesRegex(authentication.ReadinessError, message):
                    authentication.check_access(TOKEN, INSTANCE_CRN, Mock(return_value=service))

    def test_sdk_logs_warnings_output_and_exception_chain_are_redacted(self):
        def noisy_failure(**_kwargs):
            print(TOKEN, INSTANCE_CRN)
            print(TOKEN, INSTANCE_CRN, file=authentication.sys.stderr)
            warnings.warn(f"{TOKEN} {INSTANCE_CRN}", stacklevel=2)
            logging.getLogger("synthetic-sdk").error("%s %s", TOKEN, INSTANCE_CRN)
            raise RuntimeError(f"{TOKEN} {INSTANCE_CRN}")

        previous_logging_disable = logging.root.manager.disable
        with (
            redirect_stdout(StringIO()) as output,
            redirect_stderr(StringIO()) as error,
            warnings.catch_warnings(record=True) as caught_warnings,
            self.assertRaisesRegex(authentication.ReadinessError, "read-only SDK request failed") as failure,
        ):
            authentication.check_access(TOKEN, INSTANCE_CRN, noisy_failure)
        self.assertEqual(output.getvalue() + error.getvalue(), "")
        self.assertFalse(caught_warnings)
        self.assertIsNone(failure.exception.__context__)
        self.assertEqual(logging.root.manager.disable, previous_logging_disable)

    def test_hidden_prompt_echo_fallback_aborts_authentication(self):
        with (
            patch("sys.argv", ["check_ibm_authentication", "--authenticate"]),
            patch.object(authentication.sys.stdin, "isatty", return_value=True),
            patch.object(authentication, "version", return_value=authentication.RUNTIME_VERSION),
            patch.object(authentication, "getpass", side_effect=GetPassWarning("unsafe fallback")),
            patch.dict("sys.modules", {"qiskit_ibm_runtime": Mock()}),
            patch.object(authentication, "check_access") as check_access,
            redirect_stderr(StringIO()) as error,
            self.assertRaises(SystemExit) as exit_status,
        ):
            authentication.main()
        self.assertEqual(exit_status.exception.code, 1)
        self.assertIn("unavailable", error.getvalue())
        check_access.assert_not_called()
