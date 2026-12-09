"""Exercise the optional device gate and GPU execution cell with simulated Aer."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

NOTEBOOK = Path(__file__).resolve().parents[1] / "notebooks" / "04_aer_gpu_smoke.ipynb"


class GpuSmokeTests(unittest.TestCase):
    def setUp(self):
        self.cells = {
            cell["id"]: compile("".join(cell["source"]), f"{NOTEBOOK.name}:{cell['id']}", "exec")
            for cell in json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
            if cell["cell_type"] == "code"
        }
        self.simulator = Mock()
        self.devices = self.simulator.return_value.available_devices
        self.sampler = Mock()
        self.namespace = {
            "AerSimulator": self.simulator,
            "generate_preset_pass_manager": Mock(),
            "qc": object(),
            "SamplerV2": self.sampler,
        }

    def run_gpu_cells(self):
        with redirect_stdout(io.StringIO()) as output:
            exec(self.cells["cell-03"], self.namespace)
            exec(self.cells["cell-05"], self.namespace)
        return output.getvalue()

    def test_explicit_cpu_only_skips(self):
        self.devices.return_value = ("CPU",)
        self.assertIn("Skipping GPU", self.run_gpu_cells())
        self.sampler.from_backend.assert_not_called()

    def test_device_query_error_propagates(self):
        self.devices.side_effect = RuntimeError("device query failed")
        with self.assertRaisesRegex(RuntimeError, "device query failed"):
            self.run_gpu_cells()

    def test_unknown_device_inventory_fails(self):
        for devices in (None, (), "CPU", ("",), (None,)):
            with self.subTest(devices=devices):
                self.devices.return_value = devices
                with self.assertRaises(ValueError):
                    self.run_gpu_cells()

    def test_advertised_gpu_execution_error_propagates(self):
        self.devices.return_value = ("CPU", "GPU")
        self.sampler.from_backend.return_value.run.side_effect = RuntimeError("GPU execution failed")
        with self.assertRaisesRegex(RuntimeError, "GPU execution failed"):
            self.run_gpu_cells()

    def test_advertised_gpu_completes(self):
        self.devices.return_value = ("CPU", "GPU")
        sampler = self.sampler.from_backend.return_value
        measurement = Mock()
        measurement.get_counts.return_value = {"00": 512}
        sampler.run.return_value.result.return_value = [Mock(data={"meas": measurement})]
        self.assertIn("GPU counts: {'00': 512}", self.run_gpu_cells())
        sampler.run.assert_called_once_with(
            [self.namespace["generate_preset_pass_manager"].return_value.run.return_value], shots=512
        )
