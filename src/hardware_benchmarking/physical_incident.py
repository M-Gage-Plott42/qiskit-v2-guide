"""Bounded, GET-only evidence collection for a single reserved Bell attempt."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
import hashlib
import http.client
import json
from math import isfinite
import re
from urllib.parse import urlencode

from .physical_bell import compare_executor_params, scoped_runtime_client
from .physical_campaign import (
    CampaignError, DISPATCH_PHASES, ID_PATTERN, instance_fingerprint, manifest_digest, response_metadata,
    sanitize_response_metadata,
)
from .physical_listing import collect_listing, observation_time


_LIST_PATHS = {"/instance", "/jobs", "/workloads", "/tags", "/instances/usage"}
_JOB_PATH = re.compile(r"/jobs/[A-Za-z0-9_-]{1,128}(?:/metrics)?")
_PAGE_LIMIT = 20
_PAGE_SIZE = 50
_DETAIL_LIMIT = 20
_BODY_LIMIT = 2_097_152


def _get(path, params, crn, bearer):
    if path not in _LIST_PATHS and not _JOB_PATH.fullmatch(path):
        raise CampaignError("This endpoint is outside the read-only incident diagnostic.")
    target = "/api/v1" + path
    if params:
        target += "?" + urlencode(params)
    headers = {"Authorization": "Bearer " + bearer, "Service-CRN": crn,
               "IBM-API-Version": "2026-04-15", "Accept": "application/json"}
    receipt = {"endpoint": path, "observed_at": datetime.now(UTC).isoformat()}
    try:
        with closing(http.client.HTTPSConnection("quantum.cloud.ibm.com", timeout=30)) as connection:
            connection.request("GET", target, headers=headers)
            with closing(connection.getresponse()) as response:
                receipt["http_status"] = response.status
                receipt.update(response_metadata(response))
                raw = response.read(_BODY_LIMIT + 1)
                if len(raw) > _BODY_LIMIT:
                    receipt["failure"] = "body_limit"
                    return None, receipt
                receipt["body_sha256"] = hashlib.sha256(raw).hexdigest()
                document = json.loads(raw)
                receipt.update(response_metadata(response, document))
                if response.status == 200 and isinstance(document, dict):
                    return document, receipt
                receipt["failure"] = "http_or_schema"
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        receipt["failure"] = "transport_or_json"
    return None, receipt


def _identifier(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def _usage(value):
    if not isinstance(value, dict):
        return {}
    summary = {key: value[key] for key in ("value", "qpu_charge_time_seconds")
               if type(value.get(key)) in (float, int) and 0 <= value[key] <= 1e12 and isfinite(value[key])}
    if value.get("status") in ("pending", "complete"):
        summary["status"] = value["status"]
    if value.get("unit") == "resource_units":
        summary["unit"] = value["unit"]
    return summary


def _job_fields(item, tag, backend):
    fields = {}
    if _identifier(item.get("id")):
        fields["id"] = item["id"]
    if isinstance(item.get("backend"), str):
        fields["backend_matches"] = item["backend"] == backend
    if item.get("mode") in ("job", "session", "batch"):
        fields["mode"] = item["mode"]
    if created := observation_time(item.get("created")):
        fields["created"] = created.isoformat()
    status = item.get("status")
    if status in ("Queued", "Running", "Completed", "Cancelled", "Failed",
                  "pending", "in_progress", "completed", "canceled", "failed"):
        fields["status"] = status
    program = item.get("program")
    if isinstance(program, dict) and isinstance(program.get("id"), str):
        fields["executor_program"] = program["id"] == "executor"
    tags = item.get("tags")
    fields["exact_tag"] = isinstance(tags, list) and tag in tags
    fields["tag_comparable"] = isinstance(tags, list) and all(isinstance(entry, str) for entry in tags)
    if usage := _usage(item.get("usage")):
        fields["usage"] = usage
    return fields


def _verify_attempt(plan, attempt, crn):
    digest = manifest_digest(plan)
    if (instance_fingerprint(crn) != attempt["instance"] or attempt["manifest"] != digest
            or plan["instance_fingerprint"] != attempt["instance"] or not _identifier(attempt["tag"])):
        raise CampaignError("The diagnostic requires the exact instance, manifest and saved tag.")
    return digest


def _saved_ids(attempt):
    ids = {item["job_id"] for item in attempt["candidates"] if _identifier(item["job_id"])}
    if _identifier(attempt["job_id"]):
        ids.add(attempt["job_id"])
    return ids


def _dispatch_evidence(diagnostic):
    if not isinstance(diagnostic, dict):
        return None
    evidence = {}
    if diagnostic.get("phase") in ("reserved", *DISPATCH_PHASES):
        evidence["phase"] = diagnostic["phase"]
    if type(status := diagnostic.get("http_status")) is int and 100 <= status <= 599:
        evidence["http_status"] = status
    if attempted_at := observation_time(diagnostic.get("attempted_at")):
        evidence["attempted_at"] = attempted_at.isoformat()
    metadata = diagnostic.get("metadata")
    if isinstance(metadata, str) and len(metadata) <= 4096:
        try:
            metadata = json.loads(metadata)
        except (ValueError, RecursionError):
            metadata = None
    if isinstance(metadata, dict):
        evidence["metadata"] = sanitize_response_metadata(metadata)
    return evidence or None


def _instance_usage(usage):
    if not isinstance(usage, dict):
        return {}
    fields = (
        "usage_consumed_ru", "usage_limit_ru", "usage_allocation_ru", "usage_remaining_ru",
        "usage_consumed_seconds", "usage_limit_seconds", "usage_allocation_seconds", "usage_remaining_seconds",
    )
    summary = {
        key: value for key in fields
        if type(value := usage.get(key)) in (int, float) and 0 <= value <= 1e12
    }
    if isinstance(period := usage.get("usage_period"), dict):
        summary["usage_period"] = {
            key: value.isoformat() for key in ("start_time", "end_time")
            if (value := observation_time(period.get(key))) is not None
        }
    return summary


def collect_sdk_incident(plan, attempt, crn, service, center, *, time_source) -> dict:
    """Collect scoped SDK listing and usage evidence without touching the ledger."""
    from qiskit_ibm_runtime.api.exceptions import RequestsApiError

    digest = _verify_attempt(plan, attempt, crn)
    client = scoped_runtime_client(service, crn)
    receipts, schemes = [], set()
    hooks = getattr(getattr(client, "_session", None), "hooks", None)
    response_hooks = hooks.get("response") if isinstance(hooks, dict) else None

    def observe(response, *args, **kwargs):
        # Requests exposes the prepared request. Keep only the known scheme.
        header = getattr(getattr(response, "request", None), "headers", {}).get("Authorization", "")
        if isinstance(header, str) and header[:7].lower() in ("bearer ", "apikey "):
            schemes.add(header[:6].lower())
        # The hook runs inside the SDK call for this receipt. Never read the response body here.
        receipts[-1].update(response_metadata(response))

    def read(operation, **parameters):
        scoped_runtime_client(service, crn, expected=client)
        receipt = {"operation": operation, "observed_at": datetime.now(UTC).isoformat()}
        if operation == "jobs":
            receipt["offset"] = parameters["skip"]
        receipts.append(receipt)
        try:
            data = client.jobs_get(**parameters) if operation == "jobs" else service.usage()
            if isinstance(data, dict):
                return data, receipt
            receipt["failure"] = "response_schema"
        except Exception as error:
            receipt["failure"] = "sdk_request_failed"
            if isinstance(error, RequestsApiError) and type(error.status_code) is int and 100 <= error.status_code <= 599:
                receipt["http_status"] = error.status_code
        finally:
            scoped_runtime_client(service, crn, expected=client)
        return None, receipt

    start, end = center - timedelta(hours=1), center + timedelta(hours=1)

    def read_page(paging):
        return read(
            "jobs", limit=_PAGE_SIZE, skip=paging["offset"], created_after=start, created_before=end, include_mocks=False,
        )

    if isinstance(response_hooks, list):
        response_hooks.append(observe)
    try:
        # Runtime 0.51 jobs() hides the service count and can retry internally
        # without offset progress. Use its same SDK client for single-page reads.
        rows, coverage = collect_listing(read_page, crn, page_size=_PAGE_SIZE, page_limit=_PAGE_LIMIT, window=(start, end))
        raw_usage, usage_receipt = read("usage")
    finally:
        if isinstance(response_hooks, list):
            response_hooks.remove(observe)
    usage = _instance_usage(raw_usage)
    if not any(key.startswith("usage_consumed_") for key in usage):
        usage_receipt.setdefault("failure", "usage_consumption_unavailable")
    projected = [_job_fields(row, attempt["tag"], attempt["backend"]) for row in rows]
    saved_ids = _saved_ids(attempt)
    candidates = [
        row for row in projected if row["id"] in saved_ids or row["exact_tag"]
        or (row.get("backend_matches", True) and row.get("executor_program", True))
    ]
    return {
        "schema_version": 1, "kind": "bell_incident_sdk_observations", "manifest_sha256": digest,
        "instance_fingerprint": attempt["instance"],
        "window": {"created_after": start.isoformat(), "created_before": end.isoformat()},
        "time_source": time_source, "local_dispatch_evidence": _dispatch_evidence(attempt.get("diagnostic")),
        "authentication_schemes": sorted(schemes) or ["unobserved"],
        "jobs_listing_complete": coverage == "complete", "coverage": coverage,
        "listed_jobs": len(rows), "jobs_without_comparable_tags": sum(not row["tag_comparable"] for row in projected),
        "candidate_count": len(candidates), "candidate_jobs": candidates,
        "saved_ids_not_listed": sorted(saved_ids - {row["id"] for row in rows}),
        "matching_job_ids": [row["id"] for row in candidates if row["exact_tag"]],
        "instance_usage": usage, "disposition": "evidence_only", "responses": receipts,
    }


def collect_incident(plan, attempt, crn, bearer, center, *, time_source) -> dict:
    """Report direct REST evidence without touching the campaign ledger."""
    digest = _verify_attempt(plan, attempt, crn)
    if not isinstance(bearer, str) or not bearer or any(character.isspace() for character in bearer):
        raise CampaignError("The diagnostic requires an ephemeral bearer token.")
    receipts = []

    def read(endpoint, params=None):
        document, receipt = _get(endpoint, params, crn, bearer)
        receipts.append(receipt)
        return document, receipt

    start, end = center - timedelta(hours=1), center + timedelta(hours=1)
    window = {"created_after": start.isoformat().replace("+00:00", "Z"),
              "created_before": end.isoformat().replace("+00:00", "Z")}

    def listing(key):
        def read_page(paging):
            return read(f"/{key}", {**window, **paging, "limit": _PAGE_SIZE})

        rows, coverage = collect_listing(
            read_page, crn, key=key, page_size=_PAGE_SIZE, page_limit=_PAGE_LIMIT, window=(start, end),
        )
        return [_job_fields(row, attempt["tag"], attempt["backend"]) for row in rows], coverage

    instance, receipt = read("/instance")
    if instance is not None and instance.get("plan_id") == "open":
        receipt["plan_reported_open"] = True
    jobs, jobs_coverage = listing("jobs")
    workloads, workloads_coverage = listing("workloads")
    tags, receipt = read("/tags", {"type": "job", "search": attempt["tag"]})
    if tags is not None and isinstance(tags.get("tags"), list):
        receipt["exact_tag"] = attempt["tag"] in tags["tags"]
    usage, receipt = read("/instances/usage")
    receipt.update(_instance_usage(usage))
    saved_ids = _saved_ids(attempt)
    listed_ids = {
        item["id"] for item in jobs + workloads if "id" in item and item.get("mode", "job") == "job"
        and (item["exact_tag"] or item.get("backend_matches", True) or item.get("executor_program", False))
    }
    candidates = sorted(saved_ids) + sorted(listed_ids - saved_ids)
    matches = []
    for job_id in candidates[:_DETAIL_LIMIT]:
        detail, receipt = read(f"/jobs/{job_id}", {"exclude_params": "false"})
        if detail is None or detail.get("id") != job_id or detail.get("instance", crn) != crn:
            receipt.setdefault("failure", "job_id_or_schema")
            continue
        summary = _job_fields(detail, attempt["tag"], attempt["backend"])
        params = detail.get("params")
        try:
            summary["payload_sha256"] = manifest_digest(params) if isinstance(params, dict) else None
        except (ValueError, RecursionError):
            summary["payload_sha256"] = None
        summary["payload_comparison"] = compare_executor_params(plan["payload"]["params"], params)
        receipt["job"] = summary
        metrics, metrics_receipt = read(f"/jobs/{job_id}/metrics")
        # Metrics may have useful final billing even for a mismatched payload.
        # Project only the billing fields, never freeform service messages.
        if metrics is not None:
            metrics_receipt["usage"] = _usage(metrics.get("usage"))
        if (summary["exact_tag"] and summary.get("backend_matches")
                and summary.get("executor_program") and summary["payload_comparison"] != "different"):
            matches.append(job_id)
    return {
        "schema_version": 1, "kind": "bell_incident_observations", "manifest_sha256": digest,
        "instance_fingerprint": attempt["instance"], "window": window, "time_source": time_source,
        "authentication_schemes": ["bearer"],
        "local_dispatch_evidence": _dispatch_evidence(attempt.get("diagnostic")),
        "jobs_listing_complete": jobs_coverage == "complete", "workloads_listing_complete": workloads_coverage == "complete",
        "jobs_coverage": jobs_coverage, "workloads_coverage": workloads_coverage,
        "job_listing": jobs, "workload_listing": workloads,
        "candidate_count": len(candidates), "detail_limit_reached": len(candidates) > _DETAIL_LIMIT,
        "matching_job_ids": matches, "disposition": "evidence_only", "responses": receipts,
    }
