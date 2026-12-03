"""Compare Bell records to a separately retained experiment manifest."""

import json

from .bell import SCHEMA_VERSION, validate_result


MANIFEST_VERSION = 2
SAMPLER_IDENTITY_FIELDS = ("circuit_sha256", "final_layout")
SAMPLER_RESOURCE_FIELDS = ("depth", "two_qubit_gates", "estimated_duration_s")


def build_manifest(record: dict) -> dict:
    """Retain run inputs and deterministic sampler resources for Bell v2 records."""
    return _build_manifest(record, MANIFEST_VERSION)


def _build_manifest(record: dict, manifest_version: int) -> dict:
    validate_result(record)
    if record["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Manifest verification requires a Bell v2 record")
    sampler_fields = SAMPLER_IDENTITY_FIELDS
    if manifest_version == MANIFEST_VERSION:
        sampler_fields += SAMPLER_RESOURCE_FIELDS
    manifest = {
        "manifest_version": manifest_version,
        "record_schema_version": record["schema_version"],
        "experiment": record["experiment"],
        "checkout_at_start_and_environment": record["provenance"],
        "configuration": record["configuration"],
        "sampler_circuits": {
            arm: {
                name: {key: measurement[key] for key in sampler_fields}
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
    """Compare against a retained manifest using its declared version.

    Version 1 checks inputs and circuit identities. Version 2 also compares
    deterministic sampler resources. Both versions exclude sampled observations.
    """
    if not isinstance(trusted_manifest, dict):
        raise ValueError("Bell manifest fields do not match the result")
    manifest_version = trusted_manifest.get("manifest_version")
    if type(manifest_version) is not int or manifest_version not in (1, MANIFEST_VERSION):
        raise ValueError("Bell manifest mismatch: manifest_version")
    observed = _build_manifest(record, manifest_version)
    if trusted_manifest.keys() != observed.keys():
        raise ValueError("Bell manifest fields do not match the result")
    for field, value in observed.items():
        # JSON equality keeps booleans, integers, and floats distinct.
        if json.dumps(value, sort_keys=True) != json.dumps(trusted_manifest[field], sort_keys=True):
            raise ValueError(f"Bell manifest mismatch: {field}")
