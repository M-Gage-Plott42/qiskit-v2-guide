"""Mathematical and record checks that need only the classroom environment."""

from contextlib import redirect_stderr
from copy import deepcopy
from io import StringIO
import json
import math
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from qiskit import QuantumCircuit
from qiskit.primitives import StatevectorEstimator
from qiskit.providers.fake_provider import GenericBackendV2
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from scripts.run_bell_experiment import main
from src.hardware_benchmarking.bell import ESTIMATOR_LABELS, run_bell, validate_result
from src.hardware_benchmarking.bell_manifest import build_manifest, verify_manifest
from src.hardware_benchmarking.measurements import mapped_observable_pub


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

    def test_noiseless_layout_and_observable_order_on_asymmetric_state(self) -> None:
        circuit = QuantumCircuit(2)
        circuit.x(0)
        backend = GenericBackendV2(2, noise_info=False, seed=2026)
        isa = generate_preset_pass_manager(
            optimization_level=0, backend=backend, initial_layout=[1, 0], seed_transpiler=2026,
        ).run(circuit)
        self.assertEqual(isa.layout.final_index_layout(), [1, 0])
        estimator = StatevectorEstimator()
        bell_labels = ESTIMATOR_LABELS["bell"]
        pubs = [
            mapped_observable_pub(isa, bell_labels),
            mapped_observable_pub(isa, ESTIMATOR_LABELS["control"]),
            mapped_observable_pub(isa, bell_labels[::-1]),
            mapped_observable_pub(isa, ("ZI",)),
        ]
        first, control, reordered, wrong_qubit = estimator.run(pubs).result()
        np.testing.assert_allclose(first.data.evs, [-1, 0], atol=1e-12, rtol=0)
        np.testing.assert_allclose(control.data.evs, [-1], atol=1e-12, rtol=0)
        np.testing.assert_allclose(reordered.data.evs, [0, -1], atol=1e-12, rtol=0)
        np.testing.assert_allclose(wrong_qubit.data.evs, [1], atol=1e-12, rtol=0)

    def test_version_one_record_still_validates(self) -> None:
        old = deepcopy(self.result)
        old["schema_version"] = 1
        del old["provenance"]["circuit_serializer"]
        validate_result(old)
        with self.assertRaisesRegex(ValueError, "requires a Bell v2 record"):
            build_manifest(old)

    def test_manifest_rejects_plausible_but_wrong_metadata(self) -> None:
        result = run_bell(revision="a" * 40, dirty=False)
        manifest = build_manifest(result)
        verify_manifest(result, manifest)
        for location, key, value in (
            (("ideal", "measurements", "bell_z"), "circuit_sha256", "f" * 64),
            (("provenance",), "git_revision", "b" * 40),
            (("provenance", "versions"), "qiskit", "2.6.2"),
        ):
            with self.subTest(field=key):
                changed = deepcopy(result)
                owner = changed
                for component in location:
                    owner = owner[component]
                owner[key] = value
                validate_result(changed)
                with self.assertRaisesRegex(ValueError, "manifest mismatch"):
                    verify_manifest(changed, manifest)
        other = deepcopy(manifest)
        other["manifest_version"] = True
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            verify_manifest(result, other)

    def test_manifest_allows_different_valid_sample_counts(self) -> None:
        manifest = build_manifest(self.result)
        result = deepcopy(self.result)
        counts = result["ideal"]["measurements"]["bell_z"]["counts"]
        counts.update({"00": 64, "11": 192})
        verify_manifest(result, manifest)

    def test_manifest_v2_rejects_changed_sampler_resources(self) -> None:
        manifest = build_manifest(self.result)
        self.assertEqual(manifest["manifest_version"], 2)
        retained = manifest["sampler_circuits"]["ideal"]["bell_z"]
        self.assertIsNone(retained["estimated_duration_s"])
        for field in ("depth", "two_qubit_gates"):
            with self.subTest(field=field):
                changed = deepcopy(self.result)
                changed["ideal"]["measurements"]["bell_z"][field] = 999
                validate_result(changed)
                with self.assertRaisesRegex(ValueError, "manifest mismatch: sampler_circuits"):
                    verify_manifest(changed, manifest)

    def test_manifest_v1_remains_readable_with_original_scope(self) -> None:
        manifest = build_manifest(self.result)
        manifest["manifest_version"] = 1
        # Match the sampler metadata retained by the original manifest format.
        manifest["sampler_circuits"]["ideal"] = {
            name: {"circuit_sha256": row["circuit_sha256"], "final_layout": row["final_layout"]}
            for name, row in self.result["ideal"]["measurements"].items()
        }
        verify_manifest(self.result, manifest)
        changed = deepcopy(self.result)
        changed["ideal"]["measurements"]["bell_z"]["depth"] = 999
        verify_manifest(changed, manifest)
        changed["ideal"]["measurements"]["bell_z"]["circuit_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "manifest mismatch: sampler_circuits"):
            verify_manifest(changed, manifest)

    def test_cli_rejects_malformed_json_without_tracebacks(self) -> None:
        wrong_nested_type = deepcopy(self.result)
        wrong_nested_type["reference"]["exact_probabilities"] = []
        for data, message in (
            (b'{"x":{"key":1,"key":2}}', "duplicate"),
            (b'{"x":NaN}', "nonfinite"),
            (b'{"x":Infinity}', "nonfinite"),
            (b'{"x":1e400}', "nonfinite"),
            (b'{"x":"\xff"}', "Unicode"),
            (br'{"x":"\ud800"}', "Unicode"),
            (b'{"x":', "Expecting value"),
            (b'[]', "record fields"),
            (json.dumps(wrong_nested_type).encode(), "exact cases"),
        ):
            with self.subTest(message=message), TemporaryDirectory() as directory:
                path = Path(directory) / "result.json"
                path.write_bytes(data)
                errors = StringIO()
                with patch("sys.argv", ["run_bell_experiment", "--validate", str(path)]), redirect_stderr(errors):
                    with self.assertRaises(SystemExit) as result:
                        main()
                self.assertEqual(result.exception.code, 1)
                self.assertIn(message, errors.getvalue())
                self.assertNotIn("Traceback", errors.getvalue())

    def test_ideal_schema_rejects_boolean_counts_and_layout_indices(self) -> None:
        for key, value in (("counts", {"00": 255, "01": 0, "10": 0, "11": True}),
                           ("shots", True), ("final_layout", [False, True])):
            with self.subTest(field=key):
                changed = deepcopy(self.result)
                changed["ideal"]["measurements"]["bell_z"][key] = value
                with self.assertRaises(ValueError):
                    validate_result(changed)
