"""Validate a release tag and, optionally, the exact two distributions before upload."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9][0-9]*)"
FORBIDDEN = {
    ".git",
    ".venv",
    ".ssh",
    ".aws",
    ".gnupg",
    ".pypirc",
    ".npmrc",
    ".netrc",
    ".bootstrap-token",
    "node_modules",
    "__pycache__",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "deltarag.yaml",
    "deltarag.yml",
}
# Only exact reviewed single lines for generic-api-key, never entire tests or files.
# A changed value, different path or more specific detector requires fresh review.
REVIEWED = {
    "deltarag/storage/index_maintenance.py": {
        "4bc51005f0197d96dd4beec236bfdf5947316cd8d9e828bba33625658208db03"
    },
    "tests/test_settings_security.py": {
        "81247720239132e701f2616a5d5b3109bb7397a1d2d778273e4a930d2a55b105"
    },
    "tests/test_rbac_and_infra.py": {
        "fccfbe947671592e8e25b2309eee3b5c216c7ff3e4be1b1943ff2cbd874d846a"
    },
    "tests/test_extensions.py": {
        "d80cb6c8e9b482eb2567f6a2557efb7f9e8ae197a4940269c739426ba8a23856",
        "e120f527628adc672c6bcc71d84528d42d8b9a5cd8106b3dd95e6650147da53d",
    },
}


def check_tag(tag: str) -> str:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if not re.fullmatch(rf"v{NUMBER}\.{NUMBER}\.{NUMBER}", tag):
        raise ValueError("expected a stable vX.Y.Z tag")
    if project["name"] != "deltarag" or project["version"] != tag[1:]:
        raise ValueError("tag does not match deltarag pyproject.toml")
    return tag[1:]


def unpack(archive: Path, dest: Path, version: str, *, wheel: bool) -> None:
    prefix = "" if wheel else f"deltarag-{version}/"
    package = "deltarag" if wheel else "src/deltarag"
    metadata = f"deltarag-{version}.dist-info/METADATA" if wheel else "PKG-INFO"

    def save(name: str, data: bytes) -> None:
        path = PurePosixPath(name.removeprefix(prefix))
        if (
            not name.startswith(prefix)
            or path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or ":" in name
            or not path.name
        ):
            raise ValueError("unsafe distribution path")
        parts = {part.lower() for part in path.parts}
        if (
            parts & FORBIDDEN
            or any(p.startswith(".env") for p in parts)
            or path.suffix.lower() in {".key", ".p12", ".pfx", ".pem", ".db", ".sqlite", ".sqlite3"}
        ):
            raise ValueError(f"unexpected local or sensitive file: {path}")
        if re.search(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|pypi-[A-Za-z0-9_-]{32,}", data):
            raise ValueError(f"credential marker in {path}")
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)

    if wheel:
        with zipfile.ZipFile(archive) as zf:
            for item in zf.infolist():
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("wheel symlink")
                if not item.is_dir():
                    save(item.filename, zf.read(item))
    else:
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("non-regular sdist member")
                save(member.name, tf.extractfile(member).read())

    with (dest / metadata).open("rb") as fh:
        headers = BytesHeaderParser().parse(fh)
    if headers.get_all("Name") != ["deltarag"] or headers.get_all("Version") != [version]:
        raise ValueError("distribution metadata does not match tag")
    if not (dest / package / "studio/index.html").stat().st_size:
        raise ValueError("empty Studio index")


def scan(root: Path) -> None:
    report = root.parent / "findings.json"
    result = subprocess.run(
        [
            "gitleaks",
            "dir",
            str(root),
            "--no-banner",
            "--redact=100",
            "--log-level=error",
            "--ignore-gitleaks-allow",
            "--max-archive-depth=2",
            "--exit-code=10",
            "--report-format=json",
            "--report-path",
            str(report),
        ],
        cwd=root.parent,
        check=False,
    )
    if result.returncode == 0:
        return
    findings = json.loads(report.read_text()) if result.returncode == 10 else []
    if not findings:
        raise RuntimeError("Gitleaks scan failed")
    for hit in findings:
        path = Path(hit["File"])
        relative = path.relative_to(root)
        local = PurePosixPath(*relative.parts[1:]).as_posix()
        if relative.parts[0] == "sdist":
            local = local.removeprefix("src/")
        if (
            hit["RuleID"] == "generic-api-key"
            and local in REVIEWED
            and hit["StartLine"] == hit["EndLine"]
        ):
            line = path.read_bytes().splitlines()[hit["StartLine"] - 1]
            if hashlib.sha256(line).hexdigest() in REVIEWED[local]:
                continue
        raise ValueError(f"secret scan: {hit['RuleID']} at {relative}:{hit['StartLine']}")


def check_dist(dist: Path, version: str) -> None:
    wheel = dist / f"deltarag-{version}-py3-none-any.whl"
    source = dist / f"deltarag-{version}.tar.gz"
    if set(dist.iterdir()) != {wheel, source} or any(p.is_symlink() for p in (wheel, source)):
        raise ValueError("expected only the tagged deltarag wheel and sdist")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "scan"
        unpack(wheel, root / "wheel", version, wheel=True)
        unpack(source, root / "sdist", version, wheel=False)
        scan(root)
    print(f"deltarag {version}: wheel + sdist metadata, Studio and secret checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("dist", nargs="?", type=Path)
    args = parser.parse_args()
    version = check_tag(args.tag)
    if args.dist:
        check_dist(args.dist, version)
