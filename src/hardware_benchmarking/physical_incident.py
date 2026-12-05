"""Bounded, GET-only evidence collection for a single reserved Bell attempt."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
import hashlib
import http.client
import json
from math import isfinite
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from .physical_bell import compare_executor_params
from .physical_campaign import (
    CampaignError, ID_PATTERN, instance_fingerprint, manifest_digest, response_metadata, timestamp,
)


_LIST_PATHS = {"/instance", "/jobs", "/workloads", "/tags", "/instances/usage"}
_JOB_PATH = re.compile(r"/jobs/[A-Za-z0-9_-]{1,128}(?:/metrics)?")
_PAGE_LIMIT = 20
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


def _time(value):
    try:
        return timestamp(value)
    except CampaignError:
        return None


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


def _job_fields(item, tag):
    fields = {key: item[key] for key in ("id", "backend", "mode", "calibration_id") if _identifier(item.get(key))}
    if created := _time(item.get("created")):
        fields["created"] = created.isoformat()
    status = item.get("status")
    if status in ("Queued", "Running", "Completed", "Cancelled", "Failed",
                  "pending", "in_progress", "completed", "canceled", "failed"):
        fields["status"] = status
    program = item.get("program")
    if isinstance(program, dict) and _identifier(program.get("id")):
        fields["program"] = program["id"]
    tags = item.get("tags")
    fields["exact_tag"] = isinstance(tags, list) and tag in tags
    if usage := _usage(item.get("usage")):
        fields["usage"] = usage
    return fields


def _listing(read, endpoint, window, tag):
    key = endpoint[1:]
    count_key = "count" if key == "jobs" else "total_count"
    entries, seen_cursors, seen_ids = [], set(), set()
    paging = {"offset": 0} if key == "jobs" else {}
    for _ in range(_PAGE_LIMIT):
        document, receipt = read(endpoint, {**window, **paging, "limit": 50})
        if document is None or not isinstance(page := document.get(key), list):
            return entries, False
        projected = [_job_fields(item, tag) for item in page if isinstance(item, dict)]
        entries.extend(projected)
        receipt["rows"] = projected
        ids = {item["id"] for item in projected if "id" in item and "created" in item}
        count = document.get(count_key)
        if (type(count) is not int or count < len(entries) or len(projected) != len(page)
                or len(ids) != len(page) or ids & seen_ids):
            return entries, False
        seen_ids.update(ids)
        if key == "jobs":
            if document.get("offset") != paging["offset"]:
                return entries, False
            if len(entries) == count:
                return entries, True
            if not page:
                return entries, False
            paging["offset"] += len(page)
        else:
            link = document.get("next")
            if not link:
                return entries, len(entries) == count
            # Consume only the cursor. Never follow a returned URL or its other parameters.
            try:
                cursors = parse_qs(urlsplit(link["href"]).query).get("next", [])
            except (KeyError, TypeError, ValueError, AttributeError):
                return entries, False
            if len(cursors) != 1 or len(cursors[0]) > 2048 or cursors[0] in seen_cursors:
                return entries, False
            seen_cursors.add(cursors[0])
            paging = {"next": cursors[0]}
    return entries, False


def collect_incident(plan, attempt, crn, bearer, center, *, time_source) -> dict:
    """Report evidence and coverage. This function cannot mutate the campaign ledger."""
    digest = manifest_digest(plan)
    if (instance_fingerprint(crn) != attempt["instance"] or attempt["manifest"] != digest
            or plan["instance_fingerprint"] != attempt["instance"] or not _identifier(attempt["tag"])):
        raise CampaignError("The diagnostic requires the exact instance, manifest and saved tag.")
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
    instance, receipt = read("/instance")
    if instance is not None and _identifier(instance.get("plan_id")):
        receipt["plan_id"] = instance["plan_id"]
    jobs, jobs_complete = _listing(read, "/jobs", window, attempt["tag"])
    workloads, workloads_complete = _listing(read, "/workloads", window, attempt["tag"])
    tags, receipt = read("/tags", {"type": "job", "search": attempt["tag"]})
    if tags is not None and isinstance(tags.get("tags"), list):
        receipt["exact_tag"] = attempt["tag"] in tags["tags"]
    usage, receipt = read("/instances/usage")
    if usage is not None:
        for key in ("usage_consumed_ru", "usage_limit_ru", "usage_allocation_ru"):
            if type(usage.get(key)) in (int, float) and 0 <= usage[key] <= 1e12:
                receipt[key] = usage[key]
        if isinstance(period := usage.get("usage_period"), dict):
            receipt["usage_period"] = {key: value.isoformat() for key in ("start_time", "end_time")
                                       if (value := _time(period.get(key))) is not None}
    saved_ids = {item["job_id"] for item in attempt["candidates"] if _identifier(item["job_id"])}
    if _identifier(attempt["job_id"]):
        saved_ids.add(attempt["job_id"])
    listed_ids = {
        item["id"] for item in jobs + workloads if "id" in item and item.get("mode", "job") == "job"
        and (item["exact_tag"] or (
            (item.get("backend") in (None, attempt["backend"]) or item.get("program") == "executor")
            and (created := _time(item.get("created"))) is not None and start <= created <= end
        ))
    }
    candidates = sorted(saved_ids) + sorted(listed_ids - saved_ids)
    matches = []
    for job_id in candidates[:_DETAIL_LIMIT]:
        detail, receipt = read(f"/jobs/{job_id}", {"exclude_params": "false"})
        if detail is None or detail.get("id") != job_id:
            receipt.setdefault("failure", "job_id_or_schema")
            continue
        summary = _job_fields(detail, attempt["tag"])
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
        if (summary["exact_tag"] and summary.get("backend") == attempt["backend"]
                and summary.get("program") == "executor" and summary["payload_comparison"] != "different"):
            matches.append(job_id)
    return {
        "schema_version": 1, "kind": "bell_incident_observations", "manifest_sha256": digest,
        "instance_fingerprint": attempt["instance"], "window": window, "time_source": time_source,
        "local_dispatch_evidence": attempt.get("diagnostic"),
        "jobs_listing_complete": jobs_complete, "workloads_listing_complete": workloads_complete,
        "candidate_count": len(candidates), "detail_limit_reached": len(candidates) > _DETAIL_LIMIT,
        "matching_job_ids": matches, "disposition": "evidence_only", "responses": receipts,
    }
