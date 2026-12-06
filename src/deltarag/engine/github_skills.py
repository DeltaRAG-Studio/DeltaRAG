"""Read Skill definitions from a public GitHub repository archive."""

from __future__ import annotations

import asyncio
import re
import stat
import zipfile
from pathlib import PurePosixPath
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, Field

_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
_MAX_ARCHIVE = 40 * 1024 * 1024
_MAX_FILE = 256 * 1024
_MAX_SKILLS = 40


class GitHubSkillsImport(BaseModel):
    repository: str = Field(min_length=3, max_length=240)
    ref: str = Field(default="", max_length=240)
    directory: str = Field(default="", max_length=500)


def _read_archive(archive: BinaryIO, repository: str, directory: str) -> list[tuple[str, str]]:
    files = []
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            parts = PurePosixPath(member.filename).parts
            if len(parts) < 2 or parts[-1].upper() != "SKILL.MD" or member.is_dir():
                continue
            if ".." in parts or member.filename.startswith("/") or stat.S_ISLNK(member.external_attr >> 16):
                continue
            path = "/".join(parts[1:])
            if directory and not path.startswith(f"{directory}/"):
                continue
            if len(files) >= _MAX_SKILLS:
                raise ValueError(f"Select a directory containing at most {_MAX_SKILLS} Skills.")
            if member.file_size > _MAX_FILE:
                raise ValueError("Each SKILL.md must be at most 256 KB.")
            with bundle.open(member) as file:
                content = file.read(_MAX_FILE + 1)
            if not content or len(content) > _MAX_FILE:
                raise ValueError("Each SKILL.md must be nonempty and at most 256 KB.")
            files.append((f"{repository}/{path}", content.decode("utf-8-sig")))
    if not files:
        raise ValueError("No SKILL.md files were found in the selected directory.")
    return sorted(files)


async def fetch_github_skills(spec: GitHubSkillsImport) -> list[tuple[str, str]]:
    repository = spec.repository.strip().rstrip("/")
    if "://" in repository:
        url = urlsplit(repository)
        if url.scheme != "https" or url.netloc.lower() != "github.com" or url.query or url.fragment:
            raise ValueError("Use a public GitHub repository URL or owner/repository.")
        repository = url.path.strip("/")
    repository = repository.removesuffix(".git")
    if not _REPOSITORY.fullmatch(repository) or repository.split("/")[1] in {".", ".."}:
        raise ValueError("Use owner/repository and enter the branch or directory separately.")
    directory = spec.directory.strip().strip("/")
    if any(part in {".", ".."} for part in directory.split("/")):
        raise ValueError("Enter a directory relative to the repository root.")
    ref = spec.ref.strip() or "HEAD"
    if any(part in {".", ".."} for part in ref.split("/")):
        raise ValueError("Enter a valid Git reference.")

    # The user can select only a path on GitHub's archive host. ZIP members are
    # read in place and never extracted or executed.
    url = f"https://codeload.github.com/{repository.lower()}/zip/{quote(ref, safe='')}"
    with SpooledTemporaryFile(max_size=1024 * 1024) as archive:
        async with asyncio.timeout(35), httpx.AsyncClient(
            timeout=10, headers={"User-Agent": "DeltaRAG"}, follow_redirects=False,
        ) as client, client.stream("GET", url) as response:
            response.raise_for_status()
            total = 0
            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                total += len(chunk)
                if total > _MAX_ARCHIVE:
                    raise ValueError("The GitHub archive exceeds 40 MB.")
                archive.write(chunk)
        try:
            return await asyncio.to_thread(_read_archive, archive, repository.lower(), directory)
        except zipfile.BadZipFile as exc:
            raise ValueError("GitHub did not return a readable repository archive.") from exc
