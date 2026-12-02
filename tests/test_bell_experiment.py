"""Mathematical and record checks that need only the classroom environment."""

from copy import deepcopy
import json
import math
import socket
import unittest
from unittest.mock import patch

from src.hardware_benchmarking.bell import run_bell, validate_result


class BellExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")):
            cls.result = run_bell()

    def test_exact_bell_amplitudes_and_both_basis_distributions(self) -> None:
        reference = self.result["reference"]
        expected = (math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5))
        for (real, imaginary), value in zip(reference["exact_bell_amplitudes"], expected, strict=True):
            self.assertAlmostEqual(real, value, delta=1e-12)
            self.assertEqual(imaginary, 0.0)
        for name in ("bell_z", "bell_x"):
            probabilities = reference["exact_probabilities"][name]
            for bit, probability in probabilities.items():
                self.assertAlmostEqual(probability, 0.5 if bit[0] == bit[1] else 0.0, delta=1e-12)

    def test_asymmetric_control_and_simultaneous_lower_confidence_bound(self) -> None:
        ideal = self.result["ideal"]
        self.assertEqual(ideal["measurements"]["x_q0_z"]["counts"], {"00": 0, "01": 256, "10": 0, "11": 0})
        self.assertEqual(ideal["summary"]["xx"], 1)
        self.assertEqual(ideal["summary"]["zz"], 1)
        # With every shot a success, the exact binomial lower limit solves p^n = alpha.
        self.assertAlmostEqual(ideal["summary"]["fidelity_lower_confidence_bound_95"],
                               2 * 0.025 ** (1 / 256) - 1, delta=1e-12)

    def test_saved_json_round_trip_and_seeded_replay(self) -> None:
        validate_result(json.loads(json.dumps(self.result, allow_nan=False)))
        self.assertEqual(run_bell(), self.result)

    def test_result_rejects_reversed_classical_bits(self) -> None:
        result = deepcopy(self.result)
        counts = result["ideal"]["measurements"]["x_q0_z"]["counts"]
        counts["10"], counts["01"] = counts["01"], counts["10"]
        with self.assertRaisesRegex(ValueError, "ideal outcome support"):
            validate_result(result)

    def test_result_rejects_mislabeled_and_inconsistent_evidence(self) -> None:
        for field, value, message in (
            ("source", "physical", "ideal source"),
            ("summary", {**self.result["ideal"]["summary"], "xx": float("nan")}, "summary from counts"),
            ("summary", {**self.result["ideal"]["summary"], "zz": 0.5}, "summary from counts"),
        ):
            with self.subTest(field=field, message=message):
                result = deepcopy(self.result)
                result["ideal"][field] = value
                with self.assertRaisesRegex(ValueError, message):
                    validate_result(result)
        result = deepcopy(self.result)
        result["ideal"]["measurements"]["bell_z"]["shots"] -= 1
        with self.assertRaisesRegex(ValueError, "shot total"):
            validate_result(result)

    def test_result_rejects_missing_provenance(self) -> None:
        result = deepcopy(self.result)
        del result["provenance"]["versions"]["qiskit"]
        with self.assertRaisesRegex(ValueError, "package names"):
            validate_result(result)
