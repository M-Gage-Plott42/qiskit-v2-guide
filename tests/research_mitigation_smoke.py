"""Pinned optional Runtime tests. Run separately from classroom discovery."""

from copy import deepcopy
import json
import socket
import unittest
from unittest.mock import patch

import numpy as np
from qiskit_ibm_runtime import QiskitRuntimeService

from src.hardware_benchmarking.mitigation import _array_data, _zne_diagnostics, run_mitigation, validate_mitigation


class MitigationSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with (
            patch.object(QiskitRuntimeService, "__init__", side_effect=AssertionError("service forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")),
        ):
            cls.record = run_mitigation()

    def test_record_round_trip_and_frozen_observable_mapping(self) -> None:
        saved = json.loads(json.dumps(self.record, allow_nan=False))
        validate_mitigation(saved)
        self.assertEqual(saved["circuit"]["final_layout"], [4, 3, 2])
        self.assertEqual(saved["circuit"]["isa_observables"], ["XXXII", "ZZIII"])
        np.testing.assert_allclose(saved["circuit"]["statevector_expectations"], [1, 1], atol=1e-12, rtol=0)
        self.assertEqual(saved["source"], "calibration_snapshot_simulation")

    def test_observed_expansion_and_matched_execution_controls(self) -> None:
        for block in self.record["blocks"]:
            runs = block["runs"]
            expanded = {name: run["accounting"]["expanded_executions"] for name, run in runs.items()}
            self.assertEqual(expanded, {
                "raw": 2048, "measurement_twirling": 2048, "trex": 3072, "gate_twirling": 2048,
                "zne": 6144, "raw_at_trex_cost": 3072, "raw_at_zne_cost": 6144,
            })
            learning = runs["trex"]["accounting"]["items"][1]
            self.assertEqual((learning["role"], learning["bindings"], learning["executions"]),
                             ("readout_learning", 8, 1024))
            folds = runs["zne"]["accounting"]["items"]
            self.assertEqual([factor["template_cx"] for factor in folds], [2, 6, 10])

    def test_single_factor_controls_and_zne_output_roles(self) -> None:
        runs = self.record["blocks"][0]["runs"]
        raw = runs["raw"]["finalized_options"]
        measurement = runs["measurement_twirling"]["finalized_options"]
        trex = runs["trex"]["finalized_options"]
        gate = runs["gate_twirling"]["finalized_options"]
        self.assertFalse(raw["twirling"]["enable_measure"])
        self.assertFalse(raw["twirling"]["enable_gates"])
        self.assertFalse(measurement["resilience"]["measure_mitigation"])
        self.assertTrue(trex["resilience"]["measure_mitigation"])
        self.assertEqual(measurement["twirling"], trex["twirling"])
        self.assertTrue(gate["twirling"]["enable_gates"])
        self.assertFalse(gate["twirling"]["enable_measure"])
        zne = runs["zne"]
        zne_options = zne["metadata"]["options"]["resilience"]["zne"]
        self.assertEqual(zne_options["noise_factors"], [1, 3, 5])
        self.assertEqual(zne_options["extrapolated_noise_factors"], [0, 1, 3, 5])
        self.assertEqual(np.shape(zne["data"]["evs_noise_factors"]), (2, 3))
        np.testing.assert_allclose(np.array(zne["data"]["evs_extrapolated"])[:, 0, 0],
                                   zne["data"]["evs"], atol=1e-12, rtol=0)

    def test_nonfinite_uncertainties_are_explicit_and_out_of_range_values_are_preserved(self) -> None:
        encoded, markers = _array_data({"stds": [float("inf"), float("nan")], "evs": [1.05, -1.06]})
        self.assertEqual(encoded, {"stds": [None, None], "evs": [1.05, -1.06]})
        self.assertEqual(markers, [{"field": "stds", "index": [0], "value": "inf"},
                                   {"field": "stds", "index": [1], "value": "nan"}])
        record = deepcopy(self.record)
        zne = record["blocks"][0]["runs"]["zne"]
        zne["data"]["stds"][0] = None
        with self.assertRaisesRegex(ValueError, "unreported nonfinite"):
            validate_mitigation(record)
        zne["nonfinite"].append({"field": "stds", "index": [0], "value": "inf"})
        zne["zne_diagnostics"] = _zne_diagnostics(zne["data"])
        self.assertEqual(zne["zne_diagnostics"][0]["status"], "incomplete_fit_or_uncertainty")
        validate_mitigation(record)

    def test_missing_detailed_zne_uncertainties_invalidate_finite_status(self) -> None:
        for field, index in (
            ("stds_noise_factors", [0, 1]),
            ("ensemble_stds_noise_factors", [0, 1]),
            ("stds_extrapolated", [0, 0, 2]),
        ):
            with self.subTest(field=field):
                record = deepcopy(self.record)
                zne = record["blocks"][0]["runs"]["zne"]
                container = zne["data"][field]
                for axis in index[:-1]:
                    container = container[axis]
                container[index[-1]] = None
                zne["nonfinite"].append({"field": field, "index": index, "value": "inf"})
                with self.assertRaisesRegex(ValueError, "ZNE diagnostics"):
                    validate_mitigation(record)
                zne["zne_diagnostics"] = _zne_diagnostics(zne["data"])
                self.assertEqual(zne["zne_diagnostics"][0]["status"], "incomplete_fit_or_uncertainty")
                self.assertEqual(zne["zne_diagnostics"][1]["status"], "finite_model_uncertainty")
                validate_mitigation(record)

    def test_zne_expectation_matches_fitted_zero_noise_value_when_available(self) -> None:
        record = deepcopy(self.record)
        zne = record["blocks"][0]["runs"]["zne"]
        zero = zne["data"]["evs_extrapolated"][1][0]
        zero[0] += 5e-13
        validate_mitigation(record)
        zero[0] += 0.01
        with self.assertRaisesRegex(ValueError, "ZNE zero-noise expectation"):
            validate_mitigation(record)
        zero[0] = None
        zne["nonfinite"].append({"field": "evs_extrapolated", "index": [1, 0, 0], "value": "nan"})
        zne["zne_diagnostics"] = _zne_diagnostics(zne["data"])
        self.assertEqual(zne["zne_diagnostics"][1]["status"], "incomplete_fit_or_uncertainty")
        validate_mitigation(record)

    def test_forged_counts_labels_or_summary_are_rejected(self) -> None:
        for subject in ("expanded cost", "source", "summaries"):
            with self.subTest(subject=subject):
                record = deepcopy(self.record)
                if subject == "expanded cost":
                    record["blocks"][0]["runs"]["trex"]["accounting"]["expanded_executions"] = 2048
                elif subject == "source":
                    record["source"] = "physical"
                else:
                    record["summary"]["arms"]["raw"]["XXX"]["signed_error"] = 0.0
                with self.assertRaisesRegex(ValueError, subject):
                    validate_mitigation(record)
