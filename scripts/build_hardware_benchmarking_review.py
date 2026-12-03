"""Build and verify a standalone Bell and GHZ review ZIP from committed files."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
from urllib.parse import quote, urlsplit
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "M-Gage-Plott42/qiskit-v2-guide"
RESEARCH = "research/hardware_benchmarking/"
BUILDER = "scripts/build_hardware_benchmarking_review.py"
COMMITTED_PATHS = (
    "LICENSE",
    "constraints-ci.txt",
    "requirements.txt",
    "requirements-ci.txt",
    "requirements-runtime.txt",
    *(RESEARCH + name for name in (
        "AUTHENTICATION.md", "BELL_RECONCILIATION.md", "EXPERIMENT_PROTOCOL.md",
        "GHZ_RESULTS.md", "README.md", "REFERENCES.md", "REVIEW_CHECKPOINT.md",
    )),
    BUILDER,
    *(f"scripts/{name}.py" for name in (
        "check_ibm_authentication", "plot_ghz_results", "research_records",
        "run_bell_experiment", "run_ghz_experiment",
    )),
    *(f"src/hardware_benchmarking/{name}.py" for name in (
        "__init__", "bell", "bell_manifest", "ghz", "measurements",
    )),
    *(f"tests/{name}.py" for name in (
        "research_runtime_smoke", "test_bell_experiment", "test_check_ibm_authentication", "test_ghz_experiment",
    )),
)
GENERATED = {"README.md", "MANIFEST.json"}
EXPECTED_PATHS = {*COMMITTED_PATHS, *GENERATED}
MARKDOWN_LINK = re.compile(r"(\]\()([^\s()]+)(\))")


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def source_snapshot(ref: str) -> tuple[str, dict[str, bytes]]:
    commit = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
    listing = git("ls-tree", "-r", "-z", commit, "--", *COMMITTED_PATHS)
    files = {}
    for item in listing.split(b"\0"):
        if not item:
            continue
        metadata, filename = item.split(b"\t", 1)
        mode, kind, object_id = metadata.decode().split()
        name = filename.decode("utf-8")
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Review source is not a regular file: {name}")
        files[name] = git("cat-file", "blob", object_id)
    missing = sorted(set(COMMITTED_PATHS) - files.keys())
    if missing:
        raise ValueError(f"Files missing from {commit[:12]}: {', '.join(missing)}")
    return commit, files


def adapt_links(name: str, data: bytes, commit: str, archive_names: set[str]) -> bytes:
    def replace(match: re.Match) -> str:
        original = match[2]
        link = urlsplit(original)
        if link.scheme or link.netloc or not link.path:
            return match[0]
        target = posixpath.normpath(posixpath.join(posixpath.dirname(name), link.path))
        if target in archive_names:
            return match[0]
        if target.startswith(("../", "/")):
            raise ValueError(f"Document link escapes source tree: {name} -> {original}")
        try:
            git("cat-file", "-e", f"{commit}:{target}")
        except subprocess.CalledProcessError:
            raise ValueError(f"Document link target is absent at the source commit: {name} -> {original}") from None
        fragment = f"#{link.fragment}" if link.fragment else ""
        query = f"?{link.query}" if link.query else ""
        return f"](https://github.com/{REPOSITORY}/blob/{commit}/{quote(target)}{query}{fragment})"

    return MARKDOWN_LINK.sub(replace, data.decode("utf-8")).encode("utf-8")


def quickstart(commit: str) -> bytes:
    return f"""# Bell and GHZ independent review candidate

Source revision `{commit}`. [GitHub snapshot](https://github.com/{REPOSITORY}/tree/{commit})

[Research guide]({RESEARCH}README.md) · [Validation evidence]({RESEARCH}REVIEW_CHECKPOINT.md) · [Scope and methods]({RESEARCH}EXPERIMENT_PROTOCOL.md) · [Read-only authentication safety]({RESEARCH}AUTHENTICATION.md)

Use CPython 3.12 in a fresh virtual environment. Extract this archive outside
a Git checkout and run the commands from the directory containing this file.
Local execution needs no IBM account. The simulated data and plot are generated
under `artifacts/hardware-benchmarking/`.

```bash
python3.12 scripts/build_hardware_benchmarking_review.py --verify-extraction .
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-runtime.txt
python -m pip check
python -m unittest -v tests.test_bell_experiment tests.test_ghz_experiment tests.test_check_ibm_authentication tests.research_runtime_smoke
python -m scripts.run_bell_experiment
python -m scripts.run_bell_experiment --fake-backend --write-manifest artifacts/hardware-benchmarking/bell-manifest.json
python -m scripts.run_bell_experiment --validate artifacts/hardware-benchmarking/bell-fake-v2.json --expected-manifest artifacts/hardware-benchmarking/bell-manifest.json
python -m scripts.run_ghz_experiment
python -m scripts.run_ghz_experiment --fake-backend
python -m scripts.run_ghz_experiment --validate artifacts/hardware-benchmarking/ghz-fake-v1.json --replay-compilation
python -m scripts.plot_ghz_results artifacts/hardware-benchmarking/ghz-fake-v1.json
```

The manifest identifies every payload file by SHA-256 and byte count. The
archive digest identifies the manifest itself along with the complete archive.
Research documents with omitted repository links resolve those links to the
source revision on GitHub. Run the extraction check before creating the
environment or generated outputs. The legacy notebooks and classroom suite
are outside the review payload.
""".encode("utf-8")


def describe(data: bytes, origin: str) -> dict:
    return {"sha256": digest(data), "bytes": len(data), "origin": origin}


def payload(ref: str) -> tuple[str, dict[str, bytes]]:
    commit, source = source_snapshot(ref)
    files = {"README.md": quickstart(commit)}
    descriptions = {"README.md": describe(files["README.md"], "generated-quickstart")}
    for name, original in source.items():
        data = adapt_links(name, original, commit, EXPECTED_PATHS) if name.endswith(".md") else original
        files[name] = data
        descriptions[name] = describe(data, "committed" if data == original else "committed-with-links-rebased")
    manifest = {"manifest_version": 1, "repository": REPOSITORY, "source_commit": commit, "files": descriptions}
    files["MANIFEST.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    return commit, files


def verify_payload(files: dict[str, bytes]) -> str:
    if files.keys() != EXPECTED_PATHS:
        missing = sorted(EXPECTED_PATHS - files.keys())
        extras = sorted(files.keys() - EXPECTED_PATHS)
        raise ValueError(f"Review inventory mismatch. Missing {missing}. Extra {extras}.")
    manifest = json.loads(files["MANIFEST.json"])
    if (
        not isinstance(manifest, dict) or manifest.get("repository") != REPOSITORY
        or type(manifest.get("manifest_version")) is not int or manifest["manifest_version"] != 1
        or not isinstance(manifest.get("source_commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", manifest["source_commit"])
        or not isinstance(manifest.get("files"), dict)
        or manifest["files"].keys() != files.keys() - {"MANIFEST.json"}
    ):
        raise ValueError("Invalid review manifest or manifest inventory")
    for name, expected in manifest["files"].items():
        origins = ("committed", "committed-with-links-rebased") if name.endswith(".md") else ("committed",)
        if name == "README.md":
            origins = ("generated-quickstart",)
        if not any(expected == describe(files[name], origin) for origin in origins):
            raise ValueError(f"Manifest hash, size or origin mismatch: {name}")
    return manifest["source_commit"]


def archive_bytes(files: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in sorted(files.items()):
            member = ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return output.getvalue()


def verify_zip(path: Path) -> str:
    with ZipFile(path) as archive:
        members = archive.infolist()
        names = {member.filename for member in members}
        if len(members) != len(names) or names != EXPECTED_PATHS or any(
            member.external_attr >> 16 != 0o100644 for member in members
        ):
            raise ValueError("ZIP has extra, missing, duplicate or non-regular members")
        return verify_payload({member.filename: archive.read(member) for member in members})


def verify_extraction(directory: Path) -> str:
    expected_dirs = {
        str(parent)
        for path in EXPECTED_PATHS for parent in PurePosixPath(path).parents
        if str(parent) != "."
    }
    files = {}
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink() or (path.is_dir() and name not in expected_dirs):
            raise ValueError(f"Unexpected extraction entry: {name}")
        if path.is_dir():
            continue
        if not path.is_file() or name not in EXPECTED_PATHS:
            raise ValueError(f"Unexpected extraction entry: {name}")
        files[name] = path.read_bytes()
    return verify_payload(files)


def build(ref: str, output_directory: Path) -> tuple[Path, str, str]:
    commit, files = payload(ref)
    verify_payload(files)
    data = archive_bytes(files)
    path = output_directory / f"hardware-benchmarking-review-{commit[:12]}.zip"
    checksum = digest(data)
    outputs = {
        path: data,
        path.with_suffix(".zip.sha256"): f"{checksum}  {path.name}\n".encode(),
    }
    output_directory.mkdir(parents=True, exist_ok=True)
    for destination, expected in outputs.items():
        if destination.is_symlink() or (destination.exists() and destination.read_bytes() != expected):
            raise ValueError(f"Refusing to replace a different existing artifact: {destination}")
    for destination, expected in outputs.items():
        if not destination.exists():
            with destination.open("xb") as stream:
                stream.write(expected)
    return path, commit, checksum


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ref", help="build the candidate from an exact committed revision")
    mode.add_argument("--verify-zip", type=Path)
    mode.add_argument("--verify-extraction", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/hardware-benchmarking-review"))
    args = parser.parse_args()
    try:
        if args.verify_zip:
            print(f"Verified ZIP payload from {verify_zip(args.verify_zip)}")
        elif args.verify_extraction:
            print(f"Verified extracted payload from {verify_extraction(args.verify_extraction)}")
        else:
            archive, commit, checksum = build(args.ref or "HEAD", args.output_dir)
            print(f"Built {archive}\nSource {commit}\nSHA-256 {checksum}")
    except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
