"""Required checks for a fresh optional Runtime install, run separately from classroom CI."""

from copy import deepcopy
from importlib.metadata import version
import json
import socket
import unittest
from unittest.mock import patch

from qiskit.quantum_info import SparsePauliOp
from qiskit_ibm_runtime import QiskitRuntimeService

from src.hardware_benchmarking.bell import run_bell, validate_result


class OfflineRuntimeBellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for patcher in (
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            patcher.start()
            cls.addClassCleanup(patcher.stop)
        cls.result = run_bell(fake_backend=True)

    def test_runtime_install_and_saved_record(self) -> None:
        self.assertEqual(version("qiskit-ibm-runtime"), "0.51.0")
        self.assertEqual(version("pydantic-core"), "2.50.2")
        validate_result(json.loads(json.dumps(self.result, allow_nan=False)))

    def test_calibration_simulation_and_physical_layout(self) -> None:
        fake = self.result["fake"]
        self.assertEqual(fake["source"], "calibration_snapshot_simulation")
        self.assertEqual(fake["measurements"]["x_q0_z"]["final_layout"], [1, 0])
        self.assertGreater(fake["measurements"]["x_q0_z"]["counts"]["01"], 128)
        self.assertLess(fake["estimator"]["control"]["evs"][0], -0.5)
        self.assertGreater(fake["summary"]["fidelity_lower_confidence_bound_95"], 0.5)
        self.assertEqual(run_bell(fake_backend=True), self.result)

    def test_rejects_mislabeled_fake_result_and_nonfinite_uncertainty(self) -> None:
        result = deepcopy(self.result)
        result["fake"]["source"] = "physical"
        with self.assertRaisesRegex(ValueError, "fake source"):
            validate_result(result)
        result = deepcopy(self.result)
        result["fake"]["estimator"]["control"]["stds"] = [float("inf")]
        with self.assertRaisesRegex(ValueError, "Estimator control stds"):
            validate_result(result)

    def test_unpermuted_pauli_fails_asymmetric_estimator_control(self) -> None:
        original = SparsePauliOp.apply_layout

        def use_identity(operator, layout):
            # Expand to all five fake-target qubits but ignore the actual [1, 0] mapping.
            return original(operator, [0, 1], num_qubits=5)

        with patch.object(SparsePauliOp, "apply_layout", use_identity):
            with self.assertRaisesRegex(ValueError, "mapped logical Z"):
                run_bell(fake_backend=True)
