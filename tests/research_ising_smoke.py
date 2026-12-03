"""Optional Runtime checks for the isolated snapshot Ising benchmark."""

from copy import deepcopy
import json
import socket
import unittest
from unittest.mock import patch

import numpy as np
from qiskit.quantum_info import SparsePauliOp
from qiskit_ibm_runtime import QiskitRuntimeService

from src.hardware_benchmarking.ising import run_ising, validate_ising


class IsingRuntimeSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with (
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            cls.record = run_ising(fake_backend=True)

    def test_replay_record_layout_and_confirm_actual_shot_expansion(self) -> None:
        validate_ising(json.loads(json.dumps(self.record, allow_nan=False)))
        result = self.record["snapshot"]
        self.assertEqual(result["final_layout"], [4, 3, 2, 1])
        self.assertEqual(result["source"], "calibration_snapshot_simulation")
        for run in result["blocks"]:
            self.assertEqual(run["runs"]["raw"]["expanded_executions"], 6144)
            self.assertEqual(run["runs"]["trex"]["expanded_executions"], 7168)
            self.assertEqual(run["runs"]["trex"]["binding_sizes"], [48, 8])
            self.assertTrue(all(not arm["nonfinite"] for arm in run["runs"].values()))

    def test_energy_decomposition_and_block_uncertainty(self) -> None:
        result = self.record["snapshot"]
        for arm, points in result["summary"].items():
            for name, row in points.items():
                with self.subTest(arm=arm, point=name):
                    ideal = self.record["points"][name]["ideal_energy"]
                    samples = np.array(row["block_energies"])
                    self.assertAlmostEqual(row["energy"]["mean"], np.mean(samples), delta=1e-12)
                    self.assertAlmostEqual(row["energy"]["block_sem"],
                                           np.std(samples, ddof=1) / np.sqrt(4), delta=1e-12)
                    self.assertAlmostEqual(row["energy_minus_ideal"], np.mean(samples) - ideal, delta=1e-12)

    def test_mapped_reference_rejects_identity_layout_before_sampling(self) -> None:
        original = SparsePauliOp.apply_layout

        def ignore_physical_layout(operator, layout):
            return original(operator, [0, 1, 2, 3], num_qubits=5)

        with (
            patch.object(SparsePauliOp, "apply_layout", ignore_physical_layout),
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            with self.assertRaisesRegex(ValueError, "Mapped Ising expectations disagreed"):
                run_ising(fake_backend=True)

    def test_validator_rejects_swapped_groups_and_forged_summary(self) -> None:
        record = deepcopy(self.record)
        values = record["snapshot"]["ideal_mapped_group_expectations"]
        values.reverse()
        with self.assertRaisesRegex(ValueError, "mapped group energy"):
            validate_ising(record)
        record = deepcopy(self.record)
        record["snapshot"]["summary"]["raw"]["zero"]["energy"]["mean"] = -4.0
        with self.assertRaisesRegex(ValueError, "summary from measured groups"):
            validate_ising(record)
        record = deepcopy(self.record)
        record["snapshot"]["final_layout"][-1] = True
        with self.assertRaisesRegex(ValueError, "fixed layout"):
            validate_ising(record)
