"""Independent matrix, ansatz and record checks in the classroom environment."""

from copy import deepcopy
import json
import socket
import unittest
from unittest.mock import patch

import numpy as np
from qiskit.quantum_info import Statevector
from scipy.linalg import expm

from src.hardware_benchmarking.ising import ansatz, dense_hamiltonian, hamiltonian_groups, run_ising, validate_ising


class OfflineIsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")):
            cls.record = run_ising()

    def test_full_matrix_matches_independent_basis_action(self) -> None:
        independent = np.zeros((16, 16))
        for column in range(16):
            z = [(-1) ** ((column >> site) & 1) for site in range(4)]
            independent[column, column] = -(z[0] * z[1] + z[1] * z[2] + z[2] * z[3])
            for site in range(4):
                independent[column ^ (1 << site), column] = -1
        sparse = sum(hamiltonian_groups()).to_matrix()
        np.testing.assert_allclose(sparse, independent, atol=1e-12, rtol=0)
        np.testing.assert_allclose(dense_hamiltonian(), independent, atol=1e-12, rtol=0)
        np.testing.assert_allclose(sparse, sparse.conj().T, atol=1e-12, rtol=0)
        self.assertAlmostEqual(np.linalg.eigvalsh(independent)[0], -4.758770483143628, delta=1e-12)

    def test_analytic_limits_and_little_endian_site_labels(self) -> None:
        for coupling, field, energy in ((1, 0, -3), (0, 1, -4)):
            with self.subTest(coupling=coupling, field=field):
                sparse = sum(hamiltonian_groups(coupling, field))
                np.testing.assert_allclose(sparse.to_matrix(), dense_hamiltonian(coupling, field), atol=1e-12, rtol=0)
                self.assertAlmostEqual(np.linalg.eigvalsh(sparse.to_matrix())[0], energy, delta=1e-12)
        bonds, fields = hamiltonian_groups()
        self.assertEqual(bonds.paulis.to_labels(), ["IIZZ", "IZZI", "ZZII"])
        self.assertEqual(fields.paulis.to_labels(), ["IIIX", "IIXI", "IXII", "XIII"])
        q0_field = fields[0].to_matrix()
        column = np.eye(16)[:, 4]
        np.testing.assert_array_equal(q0_field @ column, -np.eye(16)[:, 5])

    def test_nontrivial_ansatz_matches_dense_block_exponentials(self) -> None:
        angles = [0.17, -0.28, 0.39, 0.21]
        Hzz, Hx = dense_hamiltonian(1, 0), dense_hamiltonian(0, 1)
        vector = np.full(16, 0.25, dtype=complex)
        for gamma, beta in zip(angles[::2], angles[1::2], strict=True):
            vector = expm(1j * beta * Hx) @ expm(1j * gamma * Hzz) @ vector
        actual = Statevector.from_instruction(ansatz().assign_parameters(angles)).data
        np.testing.assert_allclose(actual, vector, atol=1e-12, rtol=0)
        np.testing.assert_allclose(actual[::-1], actual, atol=1e-12, rtol=0)

    def test_optimizer_bounds_and_point_frozen_before_sampling(self) -> None:
        record = self.record
        ground = record["reference"]["ground_energy"]
        self.assertEqual(record["points"]["zero"]["angles"], [0.0] * 4)
        self.assertAlmostEqual(record["points"]["zero"]["ideal_energy"], -4, delta=1e-12)
        fit = min(record["optimizer"]["runs"], key=lambda run: run["energy"])
        optimized = record["points"]["optimized"]
        perturbed = record["points"]["perturbed"]
        self.assertEqual(optimized["angles"], fit["angles"])
        self.assertGreaterEqual(optimized["ideal_energy"], ground - 1e-10)
        self.assertLess(optimized["ideal_energy"], -4.6)
        self.assertAlmostEqual(perturbed["angles"][0] - optimized["angles"][0], 0.1, delta=1e-12)
        self.assertEqual(perturbed["angles"][1:], optimized["angles"][1:])
        self.assertTrue(all(1 <= run["function_evaluations"] <= 250 for run in record["optimizer"]["runs"]))
        validate_ising(json.loads(json.dumps(record, allow_nan=False)))

    def test_validator_rejects_forged_reference_energy_and_parameter_point(self) -> None:
        for field in ("reference", "ideal", "angles"):
            with self.subTest(field=field):
                record = deepcopy(self.record)
                if field == "reference":
                    record["reference"]["ground_energy"] = -5
                elif field == "ideal":
                    record["points"]["optimized"]["ideal_energy"] = -4.75
                else:
                    record["points"]["perturbed"]["angles"][2] = 0
                with self.assertRaises(ValueError):
                    validate_ising(record)
