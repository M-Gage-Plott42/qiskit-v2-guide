"""Private campaign state and a fail-closed boundary for an explicitly approved job."""

from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from uuid import uuid4


MICRO_RU = 1_000_000
CAMPAIGN_LIMIT = 10 * MICRO_RU
RESERVE = MICRO_RU // 2
STAGE_LIMITS = {
    "bell": 250_000, "ghz": 1_250_000, "mitigation": 3_000_000,
    "ising": 2_500_000, "replication": 2_500_000,
}
FRESHNESS = timedelta(minutes=5)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DIGEST_PATTERN = re.compile("[0-9a-f]{64}")
ID_PATTERN = re.compile("[A-Za-z0-9_-]{1,128}")
OPEN_CRN = re.compile(r"crn:v1:bluemix:public:quantum-computing:us-east:a/[0-9a-f]{32}:[A-Za-z0-9-]+::")


class CampaignError(ValueError):
    """A diagnostic suitable for a private operator terminal."""


class AcknowledgementUnknown(CampaignError):
    """An attempt might have been accepted. Lookup only by the persisted tag."""


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def manifest_digest(document: dict) -> str:
    return hashlib.sha256(canonical_json(document)).hexdigest()


def instance_fingerprint(crn: str) -> str:
    if not isinstance(crn, str) or not OPEN_CRN.fullmatch(crn):
        raise CampaignError("The exact Open instance CRN in us-east is required.")
    return hashlib.sha256(crn.encode("utf-8")).hexdigest()


def ru_units(value, *, reserve: bool = True) -> int:
    """Use integer millionths of an RU. Round spend up and remaining quota down."""
    if type(value) not in (str, float, int, Decimal):
        raise CampaignError("Invalid RU value.")
    try:
        units = Decimal(str(value)) * MICRO_RU
    except InvalidOperation:
        raise CampaignError("Invalid RU value.") from None
    if not units.is_finite() or not 0 <= units <= (1 << 62):
        raise CampaignError("Invalid RU value.")
    return int(units.to_integral_value(rounding=ROUND_CEILING if reserve else ROUND_FLOOR))


def final_usage(metrics: dict) -> int:
    """Require complete billing in RUs. A pending zero must retain its reservation."""
    usage = metrics.get("usage") if isinstance(metrics, dict) else None
    if not isinstance(usage, dict) or usage.get("status") != "complete" or usage.get("unit") != "resource_units":
        raise CampaignError("Final billed usage in RUs is unavailable.")
    return ru_units(usage.get("value"))


def timestamp(value) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise CampaignError("A timezone-aware observation timestamp is required.") from None
    if result.utcoffset() is None:
        raise CampaignError("A timezone-aware observation timestamp is required.")
    return result.astimezone(UTC)


def _fresh(value, now: datetime) -> None:
    if not timedelta(0) <= now - timestamp(value) <= FRESHNESS:
        raise CampaignError("Refresh the instance or quota observation before execution.")


def private_directory(path: Path, *, create: bool = True) -> Path:
    path = Path(path).expanduser()
    resolved = path.resolve()
    if resolved.is_relative_to(PROJECT_ROOT) or path.is_symlink():
        raise CampaignError("Use a private state directory outside the checkout.")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise CampaignError("The state directory must be owned by the operator and have mode 0700.")
    return resolved


def save_manifest(path: Path, document: dict) -> Path:
    """Write content-addressed data once, with an atomic no-replace rename equivalent."""
    directory = private_directory(path)
    payload = canonical_json(document)
    target = directory / (manifest_digest(document) + ".json")
    temporary = directory / (uuid4().hex + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != payload:
                raise CampaignError("The immutable manifest file does not match its digest.") from None
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink()
    return target


def load_manifest(path: Path, digest: str) -> dict:
    """Read an immutable owner-only manifest by its full content digest."""
    if not DIGEST_PATTERN.fullmatch(digest):
        raise CampaignError("Use the full SHA-256 digest from the private JSON filename.")
    directory = private_directory(path, create=False)
    try:
        fd = os.open(directory / (digest + ".json"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise CampaignError("Each private manifest must be an owner-owned regular file with mode 0600.")
            raw = stream.read()
    except OSError:
        raise CampaignError("The requested private manifest is unavailable.") from None
    try:
        value = json.loads(raw)
        if isinstance(value, dict) and hashlib.sha256(raw).hexdigest() == digest and canonical_json(value) == raw:
            return value
    except (ValueError, RecursionError):
        pass
    raise CampaignError("The private manifest bytes do not match the expected digest and format.")


def approval_proposal(plans: list[dict]) -> dict:
    """Identify the exact plans and limits for future explicit owner approval."""
    if not plans:
        raise CampaignError("Provide at least one priced workload.")
    instance = plans[0].get("instance_fingerprint")
    if not isinstance(instance, str) or not DIGEST_PATTERN.fullmatch(instance):
        raise CampaignError("A priced Open-instance manifest is required.")
    approved = {}
    for plan in plans:
        stage = plan.get("stage")
        bound = plan.get("reserve_micro_ru")
        if (plan.get("scope") != "open_plan_candidate" or plan.get("instance_fingerprint") != instance
                or stage not in STAGE_LIMITS or type(bound) is not int or not 0 < bound <= STAGE_LIMITS[stage]):
            raise CampaignError("The proposed workload has an invalid scope or stage reservation.")
        digest = manifest_digest(plan)
        if digest in approved:
            raise CampaignError("The proposal repeats a workload manifest.")
        approved[digest] = stage
    # This is a proposal only. The execution boundary also needs the operator's exact approval digest.
    return {
        "approval_version": 1,
        "instance_fingerprint": instance,
        "manifests": approved,
        "campaign_limit_micro_ru": CAMPAIGN_LIMIT,
        "temporary_reserve_micro_ru": RESERVE,
        "stage_limit_micro_ru": {stage: STAGE_LIMITS[stage] for stage in sorted(set(approved.values()))},
    }


class CampaignLedger:
    """One owner-private ledger per instance. Outstanding attempts prevent more spend."""

    def __init__(self, directory: Path):
        self.path = private_directory(directory) / "campaign.sqlite3"
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
                raise CampaignError("The ledger must be owned by the operator and have mode 0600.")
        finally:
            os.close(fd)
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS attempts (
                    manifest TEXT PRIMARY KEY, instance TEXT NOT NULL, stage TEXT NOT NULL,
                    backend TEXT NOT NULL, tag TEXT UNIQUE NOT NULL,
                    reserved INTEGER NOT NULL, job_id TEXT UNIQUE,
                    usage INTEGER, outcome TEXT, result TEXT
                )
            """)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def reserve(self, plan: dict, proposal: dict, owner_approval: str, binding: dict, quota: dict, now: datetime) -> dict:
        digest = manifest_digest(plan)
        instance, stage, reserved = plan["instance_fingerprint"], plan["stage"], plan["reserve_micro_ru"]
        if (not owner_approval or owner_approval != manifest_digest(proposal)
                or plan.get("scope") != "open_plan_candidate"
                or proposal.get("approval_version") != 1 or proposal.get("instance_fingerprint") != instance
                or proposal.get("manifests", {}).get(digest) != stage
                or proposal.get("campaign_limit_micro_ru") != CAMPAIGN_LIMIT
                or proposal.get("temporary_reserve_micro_ru") != RESERVE
                or stage not in STAGE_LIMITS or proposal.get("stage_limit_micro_ru", {}).get(stage) != STAGE_LIMITS[stage]
                or type(reserved) is not int or not 0 < reserved <= STAGE_LIMITS[stage]):
            raise CampaignError("Explicit approval for this exact workload and budget is required.")
        if (binding.get("instance_fingerprint") != instance or binding.get("plan") != "open"
                or binding.get("manifest_sha256") != digest
                or binding.get("operational") is not True or binding.get("backend") != plan["target"]["backend"]
                or binding.get("target_sha256") != plan["target"]["sha256"]):
            raise CampaignError("The live Open instance or backend calibration differs from the manifest.")
        _fresh(binding.get("checked_at"), now)
        _fresh(quota.get("checked_at"), now)
        remaining = quota.get("remaining_regular_micro_ru")
        if (quota.get("instance_fingerprint") != instance or type(quota.get("pending_workloads")) is not int
                or quota["pending_workloads"] != 0 or type(remaining) is not int or not 0 <= remaining <= CAMPAIGN_LIMIT):
            raise CampaignError("Verified regular quota with no pending workloads is required.")
        with self._transaction() as db:
            attempts = db.execute("SELECT * FROM attempts").fetchall()
            if any(row["instance"] != instance for row in attempts):
                raise CampaignError("Use the private ledger for this exact instance.")
            if any(row["manifest"] == digest for row in attempts):
                raise CampaignError("This manifest already has an attempt. Recover it instead.")
            if any(row["usage"] is None for row in attempts):
                raise CampaignError("An outstanding reservation requires reconciliation.")
            if any(row["usage"] > row["reserved"] or row["outcome"] != "control_passed" for row in attempts):
                raise CampaignError("Resolve the previous usage overrun or failed control before progressing.")
            predecessors = tuple(STAGE_LIMITS)[:tuple(STAGE_LIMITS).index(stage)]
            all_settled = {row["manifest"] for row in attempts}
            stages_settled = {row["stage"] for row in attempts}
            if (any(predecessor not in stages_settled for predecessor in predecessors)
                    or any(s in predecessors and h not in all_settled for h, s in proposal["manifests"].items())):
                raise CampaignError("An approved prerequisite stage remains incomplete.")
            spent = sum(row["usage"] for row in attempts)
            spent_stage = sum(row["usage"] for row in attempts if row["stage"] == stage)
            if reserved > min(remaining - RESERVE, CAMPAIGN_LIMIT - RESERVE - spent, STAGE_LIMITS[stage] - spent_stage):
                raise CampaignError("Regular quota or the approved stage limit cannot cover the reservation.")
            tag = "research-" + uuid4().hex
            db.execute(
                "INSERT INTO attempts (manifest,instance,stage,backend,tag,reserved) VALUES (?,?,?,?,?,?)",
                (digest, instance, stage, binding["backend"], tag, reserved),
            )
        return self.attempt(digest)

    def find_attempt(self, digest: str) -> dict | None:
        with self._transaction() as db:
            row = db.execute("SELECT * FROM attempts WHERE manifest=?", (digest,)).fetchone()
        return None if row is None else dict(row)

    def attempt(self, digest: str) -> dict:
        attempt = self.find_attempt(digest)
        if attempt is None:
            raise CampaignError("No reserved attempt exists for this manifest.")
        return attempt

    def record_acknowledgement(self, digest: str, job_id: str) -> None:
        if not isinstance(job_id, str) or not ID_PATTERN.fullmatch(job_id):
            raise AcknowledgementUnknown("No trustworthy job ID was returned. Recover by the persisted tag.")
        with self._transaction() as db:
            row = db.execute("SELECT job_id FROM attempts WHERE manifest=?", (digest,)).fetchone()
            if row is None or row["job_id"] not in (None, job_id):
                raise CampaignError("The acknowledgement conflicts with the ledger.")
            try:
                db.execute("UPDATE attempts SET job_id=? WHERE manifest=?", (job_id, digest))
            except sqlite3.IntegrityError:
                raise CampaignError("This job is already bound to a different manifest.") from None

    def save_result(self, digest: str, job_id: str, result: dict) -> None:
        if result.get("source") != "physical_qpu" or result.get("manifest_sha256") != digest:
            raise CampaignError("The result does not correspond to the approved physical workload.")
        data = canonical_json(result).decode()
        with self._transaction() as db:
            row = db.execute("SELECT job_id,result FROM attempts WHERE manifest=?", (digest,)).fetchone()
            if row is None or row["job_id"] != job_id or row["result"] not in (None, data):
                raise CampaignError("This result conflicts with the ledger.")
            db.execute("UPDATE attempts SET result=? WHERE manifest=?", (data, digest))

    def settle(self, digest: str, job_id: str, metrics: dict, dashboard_confirmed_ru, *, as_displayed=False) -> None:
        usage = final_usage(metrics)
        if as_displayed:
            if not isinstance(dashboard_confirmed_ru, str) or not re.fullmatch(r"\d{1,6}\.\d{2,9}", dashboard_confirmed_ru):
                raise CampaignError("Enter the dashboard RU value with its displayed decimal places.")
            display = Decimal(dashboard_confirmed_ru)
            billed = Decimal(str(metrics["usage"]["value"]))
            # The dashboard may abbreviate the charge. The ledger always uses billed RUs.
            matches = abs(display - billed) <= Decimal(5).scaleb(display.as_tuple().exponent - 1)
        else:
            matches = ru_units(dashboard_confirmed_ru) == usage
        if not matches:
            raise CampaignError("Dashboard confirmation and final billed RUs disagree.")
        with self._transaction() as db:
            row = db.execute("SELECT * FROM attempts WHERE manifest=?", (digest,)).fetchone()
            if row is None or row["job_id"] != job_id or row["result"] is None or row["usage"] not in (None, usage):
                raise CampaignError("Complete the result and job binding before settling usage.")
            result = json.loads(row["result"])
            outcome = result.get("outcome")
            if outcome not in ("control_passed", "control_failed", "malformed", "job_failed"):
                raise CampaignError("A terminal result assessment is required before settling usage.")
            db.execute("UPDATE attempts SET usage=?,outcome=? WHERE manifest=?", (usage, outcome, digest))


def post_job_once(payload: dict, bearer: str, instance_crn: str) -> dict:
    """Submit directly over one TLS connection. No SDK retry, redirect, proxy or fallback."""
    instance_fingerprint(instance_crn)
    if not isinstance(bearer, str) or not bearer or any(character.isspace() for character in bearer):
        raise CampaignError("An explicit temporary IAM bearer token is required.")
    headers = {
        "Authorization": "Bearer " + bearer,
        "Service-CRN": instance_crn,
        "IBM-API-Version": "2026-04-15",  # Matches pinned Runtime 0.51.
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    # Reserving before entering this boundary makes any exception conservative.
    try:
        with closing(http.client.HTTPSConnection("quantum.cloud.ibm.com", timeout=30)) as connection:
            connection.request("POST", "/api/v1/jobs", body=canonical_json(payload), headers=headers)
            response = connection.getresponse()
            if response.status == 200:
                raw = response.read(65_537)
                if len(raw) <= 65_536:
                    data = json.loads(raw)
                    if (isinstance(data, dict) and data.get("backend") == payload["backend"]
                            and isinstance(data.get("id"), str) and ID_PATTERN.fullmatch(data["id"])):
                        return {"id": data["id"], "backend": data["backend"]}
    except (OSError, ValueError, http.client.HTTPException):
        pass
    raise AcknowledgementUnknown("Job acknowledgement is unresolved. Recover by the saved tag.")


def dispatch_approved_bell(ledger, plan, proposal, owner_approval, binding, quota, crn, bearer, now) -> dict:
    """Persist the reservation, make one transport attempt, then persist the ID."""
    if plan.get("stage") != "bell" or instance_fingerprint(crn) != plan.get("instance_fingerprint"):
        raise CampaignError("Only the approved Bell pilot on the bound Open instance is supported.")
    # The prepared payload is part of the approved digest. Job mode only.
    payload = plan.get("payload")
    if not isinstance(payload, dict) or set(payload) != {"backend", "program_id", "params"}:
        raise CampaignError("Expected the frozen Bell Executor job-mode payload.")
    params = payload["params"]
    program = params.get("quantum_program") if isinstance(params, dict) else None
    if (payload["backend"] != binding.get("backend") or payload["program_id"] != "executor"
            or plan.get("expanded_executions") != 768 or not isinstance(program, dict)
            or params.get("schema_version") != "v2.0" or program.get("shots") != 256):
        raise CampaignError("The Bell payload does not match the approved workload.")
    if not isinstance(bearer, str) or not bearer or any(character.isspace() for character in bearer):
        raise CampaignError("An explicit temporary IAM bearer token is required.")
    attempt = ledger.reserve(plan, proposal, owner_approval, binding, quota, now)
    ack = post_job_once({**payload, "tags": [attempt["tag"]]}, bearer, crn)
    ledger.record_acknowledgement(attempt["manifest"], ack["id"])
    return ledger.attempt(attempt["manifest"])
