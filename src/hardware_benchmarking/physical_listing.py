"""Validate bounded, instance-scoped job and workload pages before using them."""

from urllib.parse import parse_qs, urlsplit

from .physical_campaign import CampaignError, ID_PATTERN, timestamp


MAX_LIST_COUNT = 2**31 - 1  # IBM listing counts are signed 32-bit integers.


def observation_time(value):
    if isinstance(value, str) and len(value) <= 64:
        try:
            return timestamp(value)
        except CampaignError:
            pass
    return None


def _next_cursor(link):
    href = link.get("href") if isinstance(link, dict) else None
    if not isinstance(href, str) or len(href) > 8192:
        return None
    try:
        values = parse_qs(urlsplit(href).query).get("next", [])
    except ValueError:
        return None
    if len(values) == 1 and 0 < len(values[0]) <= 2048:
        return values[0]
    return None


def collect_listing(read_page, crn, *, page_size, page_limit, key="jobs", window=None, stop_after=None):
    """Return checked rows and coverage, using only validated offsets or cursors."""
    uses_offset = key == "jobs"
    count_key = "count" if uses_offset else "total_count"
    rows, ids, cursors = [], set(), set()
    paging = {"offset": 0} if uses_offset else {}
    total = None
    for _ in range(page_limit):
        document, receipt = read_page(paging)
        if document is None:
            return rows, "request_failed"
        if not isinstance(document, dict):
            receipt["failure"] = "inconsistent_pagination"
            return rows, "inconsistent_pagination"
        count, page = document.get(count_key), document.get(key)
        if (type(count) is not int or not 0 <= count <= MAX_LIST_COUNT
                or (total is not None and count != total) or not isinstance(page, list)
                or len(page) > page_size or count < len(rows) + len(page)
                or (uses_offset and (type(document.get("offset")) is not int or document["offset"] != len(rows)))):
            receipt["failure"] = "inconsistent_pagination"
            return rows, "inconsistent_pagination"
        total = count
        receipt.update(count=count, rows=len(page))
        for item in page:
            job_id = item.get("id") if isinstance(item, dict) else None
            if (not isinstance(job_id, str) or not ID_PATTERN.fullmatch(job_id) or job_id in ids
                    or item.get("instance", crn) != crn):
                receipt["failure"] = "invalid_or_duplicate_row"
                return rows, "invalid_or_duplicate_row"
            if window is not None:
                created = observation_time(item.get("created"))
                if created is None or not window[0] <= created <= window[1]:
                    receipt["failure"] = "row_outside_window"
                    return rows, "row_outside_window"
            ids.add(job_id)
            rows.append(item)
        if stop_after is not None and len(rows) >= stop_after:
            return rows, "limit_reached"
        link = document.get("next") if not uses_offset else None
        if len(rows) == total and link is None:
            return rows, "complete"
        if not page:
            receipt["failure"] = "no_page_progress"
            return rows, "no_page_progress"
        if uses_offset:
            paging = {"offset": len(rows)}
        else:
            cursor = _next_cursor(link)
            if cursor is None or cursor in cursors or len(rows) == total:
                receipt["failure"] = "inconsistent_pagination"
                return rows, "inconsistent_pagination"
            cursors.add(cursor)
            paging = {"next": cursor}
    return rows, "page_limit"
