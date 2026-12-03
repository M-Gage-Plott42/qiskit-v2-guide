"""Compare Bell records to a separately retained experiment manifest."""

import json

from .bell import SCHEMA_VERSION, validate_result


def build_manifest(record: dict) -> dict:
    """Extract run inputs and circuit identities without freezing observations."""
    validate_result(record)
    if record["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Manifest verification requires a Bell v2 record")
    manifest = {
        "manifest_version": 1,
        "record_schema_version": record["schema_version"],
        "experiment": record["experiment"],
        "checkout_at_start_and_environment": record["provenance"],
        "configuration": record["configuration"],
        "sampler_circuits": {
            arm: {
                name: {key: measurement[key] for key in ("circuit_sha256", "final_layout")}
                for name, measurement in record[arm]["measurements"].items()
            }
            for arm in ("ideal", "fake") if arm in record
        },
    }
    if "fake" in record:
        fake = record["fake"]
        manifest["fake_target_and_options"] = {
            key: fake[key] for key in ("target", "calibration_utc", "compiler", "sampler_options", "estimator_options")
        }
        manifest["estimator_circuits"] = {
            name: {key: estimate[key] for key in ("circuit_sha256", "layout", "observables")}
            for name, estimate in fake["estimator"].items()
        }
    # Detach nested metadata so modifying a record cannot also update its comparator.
    return json.loads(json.dumps(manifest, allow_nan=False))


def verify_manifest(record: dict, trusted_manifest: dict) -> None:
    """Require exact input metadata agreement with a manifest supplied independently."""
    observed = build_manifest(record)
    if not isinstance(trusted_manifest, dict) or trusted_manifest.keys() != observed.keys():
        raise ValueError("Bell manifest fields do not match the result")
    for field, value in observed.items():
        # JSON equality keeps booleans, integers, and floats distinct.
        if json.dumps(value, sort_keys=True) != json.dumps(trusted_manifest[field], sort_keys=True):
            raise ValueError(f"Bell manifest mismatch: {field}")
