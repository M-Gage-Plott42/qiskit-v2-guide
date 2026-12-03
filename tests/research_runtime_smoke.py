"""Required checks for a fresh optional Runtime install, run separately from classroom CI."""

from copy import deepcopy
from importlib.metadata import version
import json
import socket
import unittest
from unittest.mock import patch

import numpy as np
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

    def test_pinned_seeded_estimator_regression(self) -> None:
        estimates = self.result["fake"]["estimator"]
        self.assertEqual(estimates["bell"]["observables"], ["ZZ", "XX"])
        self.assertEqual(estimates["control"]["observables"], ["IZ"])
        np.testing.assert_allclose(estimates["bell"]["evs"], [0.8515625, 0.8828125], atol=1e-12, rtol=0)
        np.testing.assert_allclose(estimates["control"]["evs"], [-0.953125], atol=1e-12, rtol=0)

    def test_schema_accepts_poor_estimates_but_rejects_swapped_labels(self) -> None:
        result = deepcopy(self.result)
        result["fake"]["estimator"]["bell"]["evs"] = [-0.75, 0.0]
        validate_result(result)
        result["fake"]["estimator"]["bell"]["observables"].reverse()
        with self.assertRaisesRegex(ValueError, "observable order"):
            validate_result(result)

    def test_fake_layout_and_compiler_fields_reject_boolean_indices(self) -> None:
        for field, key in (("compiler", "initial_layout"), ("estimator", "layout")):
            with self.subTest(field=field):
                result = deepcopy(self.result)
                section = result["fake"][field]
                if field == "estimator":
                    section = section["control"]
                section[key] = [True, False]
                with self.assertRaises(ValueError):
                    validate_result(result)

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


class OfflineRuntimeGHZTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from src.hardware_benchmarking.ghz import run_ghz

        for patcher in (
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            patcher.start()
            cls.addClassCleanup(patcher.stop)
        cls.record = run_ghz(fake_backend=True)

    def test_complete_fixed_layout_compilation_and_signs(self) -> None:
        widths = self.record["widths"]
        self.assertEqual(list(widths), ["2", "3", "5"])
        self.assertEqual(self.record["target"]["path"], [4, 3, 2, 1, 0])
        for label, row in widths.items():
            with self.subTest(width=label):
                self.assertEqual(len(row["compilation"]), 12)
                primary = next(item for item in row["compilation"]
                               if (item["optimization_level"], item["seed"]) == (1, 2026))
                plus_x = primary["circuits"]["plus_x"]
                self.assertEqual(plus_x["final_layout"], [4, 3, 2, 1, 0][:int(label)])
                self.assertEqual(plus_x["native_two_qubit_gates"], {"cx": int(label) - 1})
                self.assertGreater(plus_x["duration_s"], 0)
                self.assertGreater(row["snapshot"]["counts"]["control_z"].get(f"{1:0{int(label)}b}", 0), 800)
                np.testing.assert_allclose(row["mapped_exact"]["control"]["evs"], [0, -1, 1], atol=1e-12, rtol=0)
                np.testing.assert_allclose(row["mapped_exact"]["plus"]["evs"], [1], atol=1e-12, rtol=0)
                np.testing.assert_allclose(row["mapped_exact"]["minus"]["evs"], [-1], atol=1e-12, rtol=0)

    def test_saved_record_rejects_wrong_layout_and_swapped_observable_values(self) -> None:
        from src.hardware_benchmarking.ghz import validate_ghz

        validate_ghz(json.loads(json.dumps(self.record, allow_nan=False)))
        for field in ("layout", "observables"):
            with self.subTest(field=field):
                record = deepcopy(self.record)
                row = record["widths"]["5"]
                if field == "layout":
                    row["compilation"][0]["circuits"]["plus_x"]["initial_layout"].reverse()
                else:
                    row["mapped_exact"]["control"]["evs"] = [0, 1, -1]
                with self.assertRaises(ValueError):
                    validate_ghz(record)

    def test_compiler_replay_accepts_all_324_and_rejects_forged_resources(self) -> None:
        from src.hardware_benchmarking.ghz import replay_ghz_compilation, validate_ghz

        self.assertEqual(replay_ghz_compilation(self.record), 324)
        for field, value in (
            ("depth", 999),
            ("isa_sha256", "0" * 64),
            ("duration_s", 1.0),
            ("native_two_qubit_gates", {"cx": 99}),
            ("final_layout", [3, 4]),
        ):
            with self.subTest(field=field):
                forged = deepcopy(self.record)
                forged["widths"]["2"]["compilation"][0]["circuits"]["plus_x"][field] = value
                validate_ghz(forged)
                with self.assertRaisesRegex(ValueError, f"replay mismatch.*{field}"):
                    replay_ghz_compilation(forged)

    def test_compiler_replay_requires_the_recorded_target_and_versions(self) -> None:
        from src.hardware_benchmarking.ghz import replay_ghz_compilation

        forged = deepcopy(self.record)
        forged["target"]["calibration_utc"] = "2000-01-01T00:00:00+00:00"
        with self.assertRaisesRegex(ValueError, "target metadata mismatch"):
            replay_ghz_compilation(forged)
        forged = deepcopy(self.record)
        forged["provenance"]["packages"]["qiskit"] = "0.0.0"
        with self.assertRaisesRegex(ValueError, "package version mismatch: qiskit"):
            replay_ghz_compilation(forged)
