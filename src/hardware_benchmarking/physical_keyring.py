"""Opt-in owner credentials from the desktop Secret Service, bound to a Bell manifest."""

from contextlib import closing, contextmanager
import json

from .physical_campaign import CampaignError, DIGEST_PATTERN, canonical_json, instance_fingerprint


def _attributes(plan: dict) -> dict[str, str]:
    binding = plan.get("instance_fingerprint")
    if (plan.get("scope") != "open_plan_candidate" or plan.get("stage") != "bell"
            or not isinstance(binding, str) or not DIGEST_PATTERN.fullmatch(binding)):
        raise CampaignError("Keyring access requires a verified Open-instance Bell manifest.")
    return {"application": "qiskit-v2-guide", "purpose": "ibm-open-bell", "instance_sha256": binding}


def validate_credentials(plan: dict, key: str, crn: str) -> tuple[str, str]:
    """Require explicit credentials for the exact instance named by the manifest."""
    binding = _attributes(plan)["instance_sha256"]
    if not isinstance(key, str) or not key or any(character.isspace() for character in key):
        raise CampaignError("Supply a nonempty API key without whitespace.")
    if instance_fingerprint(crn) != binding:
        raise CampaignError("The supplied CRN differs from the priced Open instance.")
    return key, crn


@contextmanager
def _collection():
    try:
        from jeepney.wrappers import DBusErrorResponse
        from secretstorage import dbus_init
        from secretstorage.collection import get_collection_by_alias
        from secretstorage.exceptions import SecretStorageException
    except ModuleNotFoundError:
        raise CampaignError("Install the optional requirements-keyring.txt in the research environment.") from None

    try:
        with closing(dbus_init()) as connection:
            # Unlike get_default_collection(), alias lookup does not create a collection.
            collection = get_collection_by_alias(connection, "default")
            if collection.is_locked():
                raise CampaignError("Unlock the default GNOME Keyring collection in your desktop session.")
            yield collection
    except (SecretStorageException, DBusErrorResponse, OSError, EOFError):
        # Desktop service errors can include details of the request. Keep them private.
        raise CampaignError("GNOME Keyring is unavailable. Check your desktop session and default collection.") from None


def enroll_credentials(plan: dict, key: str, crn: str) -> None:
    """Save one pair in an existing, unlocked Secret Service collection. No IBM call."""
    validate_credentials(plan, key, crn)
    attrs = _attributes(plan)
    with _collection() as collection:
        if len(list(collection.search_items(attrs))) > 1:
            raise CampaignError("Multiple keyring entries match this Open instance. Resolve them in GNOME Keyring.")
        collection.create_item(
            "Qiskit research Bell pilot (IBM Open)",
            attrs,
            canonical_json({"version": 1, "key": key, "crn": crn}),
            replace=True,
            content_type="application/json",
        )


def saved_credentials(plan: dict) -> tuple[str, str]:
    """Read and verify exactly one saved pair. No fallback to other storage."""
    attrs = _attributes(plan)
    with _collection() as collection:
        matches = list(collection.search_items(attrs))
        if not matches:
            raise CampaignError("No keyring entry for this manifest. Run enroll-keyring first.")
        if len(matches) != 1:
            raise CampaignError("Multiple keyring entries match this Open instance. Resolve them in GNOME Keyring.")
        (item,) = matches
        if item.is_locked():
            raise CampaignError("Unlock the Bell credentials in GNOME Keyring.")
        try:
            raw = item.get_secret()
            value = json.loads(raw)
            if (not isinstance(value, dict) or set(value) != {"version", "key", "crn"}
                    or type(value["version"]) is not int or value["version"] != 1
                    or canonical_json(value) != raw):
                raise ValueError("invalid stored pair")
        except (ValueError, TypeError, RecursionError):
            raise CampaignError("The saved Bell credential pair is invalid. Enroll it again.") from None
        return validate_credentials(plan, value["key"], value["crn"])
