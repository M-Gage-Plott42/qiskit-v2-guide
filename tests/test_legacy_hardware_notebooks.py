"""Execute the actual legacy notebook gates with mocked service and submission."""

import builtins
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src import backend_select


ROOT = Path(__file__).resolve().parents[1]
FLAG = "QISKIT_ENABLE_LEGACY_HARDWARE_SMOKE"
NOTEBOOKS = ("02_ibm_runtime_smoke.ipynb", "Qiskitv2_QPU_Min_Example.ipynb")


def _code_cells(name):
    path = ROOT / "notebooks" / name
    return [
        compile("".join(cell["source"]), f"{path.name}:{cell['id']}", "exec")
        for cell in json.loads(path.read_text(encoding="utf-8"))["cells"]
        if cell["cell_type"] == "code"
    ]


class LegacyHardwareNotebookTests(unittest.TestCase):
    def setUp(self):
        connect = patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden"))
        connection = connect.start()
        self.addCleanup(connect.stop)
        self.addCleanup(connection.assert_not_called)

    def test_default_run_cannot_initialize_service_even_with_credentials(self):
        credentials = {"QISKIT_IBM_TOKEN": "dummy-token", "QISKIT_IBM_INSTANCE": "dummy-instance"}
        for name in NOTEBOOKS:
            for environment in (credentials, {**credentials, FLAG: "true"}):
                with (
                    self.subTest(notebook=name, flag=environment.get(FLAG)),
                    redirect_stdout(io.StringIO()) as output,
                    patch.dict(os.environ, environment, clear=True),
                    patch.object(backend_select, "initialize_service") as initialize,
                ):
                    namespace = {}
                    for cell in _code_cells(name):
                        exec(cell, namespace)
                    initialize.assert_not_called()
                    self.assertIn("legacy cloud smoke is disabled", output.getvalue())

    def test_stale_kernel_state_cannot_bypass_revoked_opt_in(self):
        for name in NOTEBOOKS:
            with self.subTest(notebook=name), patch.dict(os.environ, {}, clear=True), redirect_stdout(io.StringIO()):
                cells = _code_cells(name)
                namespace = {}
                exec(cells[0], namespace)
                if name == NOTEBOOKS[0]:
                    exec(cells[1], namespace)
                service = Mock()
                backend = Mock()
                namespace.update(service=service, backend=backend)

                def forbid_runtime_import(module_name, *args, **kwargs):
                    if module_name == "qiskit_ibm_runtime":
                        raise AssertionError("Runtime import forbidden")
                    return builtins_import(module_name, *args, **kwargs)

                builtins_import = builtins.__import__
                with patch("builtins.__import__", side_effect=forbid_runtime_import) as imports:
                    if name == NOTEBOOKS[0]:
                        exec(cells[-2], namespace)
                        namespace["backend"] = backend
                    exec(cells[-1], namespace)
                service.backends.assert_not_called()
                self.assertFalse(any(call.args[0] == "qiskit_ibm_runtime" for call in imports.call_args_list))

    def test_authorized_mock_path_uses_explicit_account_and_redacts_submit_failure(self):
        marker = "dummy-private-token-and-instance"
        for name in NOTEBOOKS:
            with (
                self.subTest(notebook=name),
                patch.dict(os.environ, {FLAG: "1"}, clear=True),
                redirect_stdout(io.StringIO()) as output,
                patch.object(backend_select, "initialize_service") as initialize,
                patch.object(backend_select, "list_candidate_backends", return_value=[]),
                patch.object(backend_select, "select_least_busy_backend", return_value=object()),
            ):
                namespace = {}
                cells = _code_cells(name)
                for cell in cells[:-1]:
                    exec(cell, namespace)
                initialize.assert_called_once_with(allow_saved_account=False)
                transpile = Mock()
                sampler_class = Mock()
                sampler_class.return_value.run.side_effect = RuntimeError(marker)
                namespace["generate_preset_pass_manager"] = transpile
                runtime = SimpleNamespace(SamplerV2=sampler_class)
                with patch.dict(sys.modules, {"qiskit_ibm_runtime": runtime}):
                    exec(cells[-1], namespace)
                sampler_class.return_value.run.assert_called_once_with([transpile.return_value.run.return_value], shots=256)
                self.assertIn("Check workload status before retrying", output.getvalue())
                self.assertNotIn(marker, output.getvalue())
