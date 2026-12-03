"""Independent mathematical and record checks for the GHZ experiment."""

from copy import deepcopy
import json
import socket
import unittest
from unittest.mock import patch

import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit
from qiskit.providers.fake_provider import GenericBackendV2
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager

from src.hardware_benchmarking.ghz import WIDTHS, _verify_compiled_distribution, run_ghz, validate_ghz


class OfflineGHZTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")):
            cls.record = run_ghz()

    def test_exact_projectors_and_fidelity_inequality_on_positive_density_matrices(self) -> None:
        x = np.array([[0, 1], [1, 0]])
        rng = np.random.default_rng(2026)
        for width in WIDTHS:
            with self.subTest(width=width):
                size = 2 ** width
                x_product = np.array([[1]])
                for _ in range(width):
                    x_product = np.kron(x_product, x)
                p_x = (np.eye(size) + x_product) / 2
                p_z = np.zeros((size, size))
                p_z[0, 0] = p_z[-1, -1] = 1
                ghz = np.zeros(size)
                ghz[[0, -1]] = 1 / np.sqrt(2)
                projector = np.outer(ghz, ghz)
                np.testing.assert_allclose(p_z @ p_x, projector, rtol=0, atol=1e-12)
                np.testing.assert_allclose(p_x @ p_z, projector, rtol=0, atol=1e-12)
                for _ in range(100):
                    samples = rng.normal(size=(size, size)) + 1j * rng.normal(size=(size, size))
                    density = samples @ samples.conj().T
                    density /= np.trace(density)
                    pz = np.trace(p_z @ density).real
                    px = np.trace(p_x @ density).real
                    fidelity = np.trace(projector @ density).real
                    self.assertGreaterEqual(fidelity + 1e-12, max(0, pz + px - 1))

    def test_reference_phase_signs_and_incoherent_mixture(self) -> None:
        for width in WIDTHS:
            row = self.record["widths"][str(width)]
            for state, expected_x in (("plus", 1.0), ("minus", 0.0), ("mixture", 0.5)):
                with self.subTest(width=width, state=state):
                    reference = row["reference"][state]
                    pz = reference["z"][0] + reference["z"][-1]
                    px = sum(p for index, p in enumerate(reference["x"]) if index.bit_count() % 2 == 0)
                    self.assertAlmostEqual(pz, 1, delta=1e-12)
                    self.assertAlmostEqual(px, expected_x, delta=1e-12)
                    self.assertAlmostEqual(max(0, pz + px - 1), expected_x, delta=1e-12)
                    if state == "mixture":
                        np.testing.assert_allclose(reference["x"], 2.0 ** -width, atol=1e-12, rtol=0)

    def test_ideal_shots_controls_and_confidence_bound(self) -> None:
        for width in WIDTHS:
            with self.subTest(width=width):
                row = self.record["widths"][str(width)]
                for basis in ("z", "x"):
                    self.assertEqual(row["shots"][f"zero_{basis}"] + row["shots"][f"one_{basis}"], 1024)
                self.assertEqual(row["ideal"]["counts"]["control_z"], {f"{1:0{width}b}": 1024})
                summary = row["ideal"]["summary"]
                self.assertEqual(summary["plus"]["global_x"], 1)
                self.assertEqual(summary["minus"]["global_x"], -1)
                self.assertLess(abs(summary["mixture"]["global_x"]), 0.10)
                self.assertAlmostEqual(summary["plus"]["fidelity_lower_confidence_bound_95"],
                                       2 * 0.025 ** (1 / 1024) - 1, delta=1e-12)

    def test_seeded_replay_and_validation_from_disk_representation(self) -> None:
        validate_ghz(json.loads(json.dumps(self.record, allow_nan=False)))
        self.assertEqual(run_ghz(), self.record)

    def test_rejects_reversed_bit_order_and_stale_summary(self) -> None:
        record = deepcopy(self.record)
        counts = record["widths"]["5"]["ideal"]["counts"]
        counts["control_z"] = {"10000": 1024}
        with self.assertRaisesRegex(ValueError, "bit order"):
            validate_ghz(record)
        record = deepcopy(self.record)
        record["widths"]["3"]["ideal"]["summary"]["plus"]["fidelity_lower_bound_estimate"] = 0.0
        with self.assertRaisesRegex(ValueError, "from counts"):
            validate_ghz(record)

    def test_compiled_distribution_fails_with_swapped_classical_wires(self) -> None:
        logical = QuantumCircuit(2)
        logical.add_register(ClassicalRegister(2, "c"))
        logical.x(0)
        logical.measure([0, 1], [0, 1])
        backend = GenericBackendV2(2, seed=2026, noise_info=False)
        manager = generate_preset_pass_manager(1, backend=backend, initial_layout=[1, 0], seed_transpiler=2026)
        compiled = manager.run(logical)
        _verify_compiled_distribution(compiled, 2, "control_z")

        for index, instruction in enumerate(compiled.data):
            if instruction.operation.name == "measure":
                classical = compiled.find_bit(instruction.clbits[0]).index
                compiled.data[index] = instruction.replace(clbits=[compiled.clbits[1 - classical]])
        with self.assertRaisesRegex(ValueError, "distribution differs"):
            _verify_compiled_distribution(compiled, 2, "control_z")
