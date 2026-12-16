"""Release gates use local fixtures only: no publishing or credentials."""

import io
import json
import os
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
import yaml

from scripts import check_pypi

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
PIPELINE = yaml.safe_load((WORKFLOWS / "publish-pypi.yml").read_text(encoding="utf-8"))
JOBS = PIPELINE["jobs"]


def test_publish_is_the_only_oidc_job_and_does_not_build():
    triggers = PIPELINE[True]  # YAML 1.1 parses 'on' as True.
    assert set(triggers) == {"release", "workflow_dispatch"}
    assert triggers["release"]["types"] == ["published"]
    assert PIPELINE["permissions"] == {"contents": "read"}
    assert [name for name, job in JOBS.items() if "id-token" in job.get("permissions", {})] == [
        "publish"
    ]
    assert "refs/tags/v" in JOBS["test"]["if"]
    assert JOBS["build"]["needs"] == "test"
    assert JOBS["install"]["needs"] == "build"
    publish = JOBS["publish"]
    assert publish["permissions"]["id-token"] == "write"
    assert publish["environment"]["name"] == "pypi"
    assert set(publish["needs"]) == {"build", "install"}
    download, verify, upload = publish["steps"]
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"]["artifact-ids"] == "${{ needs.build.outputs.artifact }}"
    assert verify["run"] == JOBS["test"]["steps"][0]["run"]
    assert upload["uses"] == "pypa/gh-action-pypi-publish@release/v1"
    assert upload["with"] == {"packages-dir": "dist/"}
    assert "secrets." not in str(PIPELINE)
    release = yaml.safe_load((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
    bridge = release["jobs"]["dispatch-pypi"]
    assert bridge["needs"] == "build-and-release"
    assert bridge["permissions"] == {"actions": "write"}
    assert "publish-pypi.yml/dispatches" in bridge["steps"][0]["run"]


@pytest.mark.skipif(not shutil.which("bash") or not shutil.which("jq"), reason="runner tools")
@pytest.mark.parametrize(
    ("changes", "commit", "allowed"),
    [
        ({}, "current", True),
        ({"draft": True}, "current", False),
        ({"prerelease": True}, "current", False),
        ({"published_at": None}, "current", False),
        ({"id": 999}, "current", False),
        ({"tag_name": "v1.0.1"}, "current", False),
        ({}, "moved", False),
    ],
)
def test_release_gate(changes, commit, allowed):
    record = {
        "id": 123,
        "tag_name": "v1.0.0",
        "draft": False,
        "prerelease": False,
        "published_at": "2026-12-16T01:00:00Z",
    }
    fake = """
    gh() {
      case "$2" in
        repos/test/repo/releases/tags/v1.0.0) echo "$RECORD" ;;
        repos/test/repo/commits/refs/tags/v1.0.0) echo "$COMMIT" ;;
        *) return 1 ;;
      esac
    }
    """
    env = {
        "PATH": os.environ["PATH"],
        "GITHUB_REPOSITORY": "test/repo",
        "GITHUB_REF": "refs/tags/v1.0.0",
        "GITHUB_REF_NAME": "v1.0.0",
        "GITHUB_SHA": "current",
        "RELEASE_ID": "123",
        "RECORD": json.dumps(record | changes),
        "COMMIT": commit,
    }
    run = subprocess.run(
        ["bash", "-c", fake + JOBS["test"]["steps"][0]["run"]], env=env, check=False
    )
    assert (run.returncode == 0) is allowed


def test_tag_must_equal_the_stable_project_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    if version.count(".") == 2 and version.replace(".", "").isdigit():
        assert check_pypi.check_tag(f"v{version}") == version
    for tag in ("1.0.0", "v1.0", "v01.0.0", "v1.0.0-rc.1", f"v9{version}"):
        with pytest.raises(ValueError):
            check_pypi.check_tag(tag)


def distributions(tmp_path, *, version="1.0.0", extra="readme", data=b"ok"):
    info = f"Name: deltarag\nVersion: {version}\n".encode()
    with zipfile.ZipFile(tmp_path / "deltarag-1.0.0-py3-none-any.whl", "w") as wheel:
        wheel.writestr("deltarag-1.0.0.dist-info/METADATA", info)
        wheel.writestr("deltarag/studio/index.html", b"index")
    with tarfile.open(tmp_path / "deltarag-1.0.0.tar.gz", "w:gz") as source:
        for name, blob in [
            ("PKG-INFO", info),
            ("src/deltarag/studio/index.html", b"index"),
            (extra, data),
        ]:
            entry = tarfile.TarInfo("deltarag-1.0.0/" + name)
            entry.size = len(blob)
            source.addfile(entry, io.BytesIO(blob))


@pytest.mark.parametrize("path", ["../escape", ".env.prod", "app/master.key", "node_modules/a.js"])
def test_forbidden_sdist_paths(tmp_path, path):
    distributions(tmp_path, extra=path)
    with pytest.raises(ValueError, match="sensitive file|unsafe distribution"):
        check_pypi.check_dist(tmp_path, "1.0.0")


def test_no_secret_in_failure_message(tmp_path):
    marker = b"pypi-" + b"x" * 48
    distributions(tmp_path, data=marker)
    with pytest.raises(ValueError, match="credential marker") as exc:
        check_pypi.check_dist(tmp_path, "1.0.0")
    assert marker.decode() not in str(exc.value)


def test_wrong_metadata(tmp_path):
    distributions(tmp_path, version="1.0.1")
    with pytest.raises(ValueError, match="metadata"):
        check_pypi.check_dist(tmp_path, "1.0.0")


def test_check_both_distributions_but_not_other_release_assets(tmp_path, monkeypatch):
    distributions(tmp_path)

    def scan(root):
        assert (root / "sdist/PKG-INFO").is_file()
        assert (root / "wheel/deltarag/studio/index.html").is_file()

    monkeypatch.setattr(check_pypi, "scan", scan)
    check_pypi.check_dist(tmp_path, "1.0.0")
    (tmp_path / "compose.tar.gz").touch()
    with pytest.raises(ValueError, match="only"):
        check_pypi.check_dist(tmp_path, "1.0.0")


def test_wheel_rejects_sensitive_file(tmp_path):
    distributions(tmp_path)
    with zipfile.ZipFile(next(tmp_path.glob("*.whl")), "a") as wheel:
        wheel.writestr("deltarag/studio/.env", "fixture")
    with pytest.raises(ValueError, match="sensitive file"):
        check_pypi.check_dist(tmp_path, "1.0.0")


def test_scanner_rejects_changed_fixture(tmp_path, monkeypatch):
    root = tmp_path / "scan"
    sample = root / "sdist/tests/test_extensions.py"
    sample.parent.mkdir(parents=True)
    sample.write_text("changed fixture", encoding="utf-8")
    hit = {"RuleID": "generic-api-key", "File": str(sample), "StartLine": 1, "EndLine": 1}
    (tmp_path / "findings.json").write_text(json.dumps([hit]), encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 10))
    with pytest.raises(ValueError, match="generic-api-key"):
        check_pypi.scan(root)
