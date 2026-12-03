"""Local JSON I/O and checkout metadata for research commands."""

from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]


def git_provenance() -> tuple[str | None, bool | None]:
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            ["git", "--no-optional-locks", "status", "--porcelain"], cwd=ROOT, text=True,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None, None
    return revision, bool(status)


def write_json(path: Path, record: dict) -> None:
    data = json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False) as temporary:
        temporary.write(data)
        temporary.close()
        Path(temporary.name).replace(path)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("JSON contains a duplicate object key")
        value[key] = item
    return value


def _finite_float(literal: str) -> float:
    number = float(literal)
    if not math.isfinite(number):
        raise ValueError("JSON contains a nonfinite number")
    return number


def read_json(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys,
                           parse_constant=_finite_float, parse_float=_finite_float)
        # Reject escaped lone surrogates as well as malformed UTF-8 input bytes.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeError:
        raise ValueError("JSON contains invalid Unicode") from None
    except RecursionError:
        raise ValueError("JSON is nested too deeply") from None
    return value
