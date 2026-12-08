"""Connector source identities and bounded folder traversal."""

import pytest
from connector_import_test_support import MemoryReader, _blank_job, _drain

from deltarag.connectors.importing.catalog import ConnectorNode
from deltarag.connectors.importing.ids import connector_external_id
from deltarag.connectors.importing.walk import take_slice


def test_external_id_is_scoped_to_collection_resource_and_remote() -> None:
    first = connector_external_id("col-a", "res_library", "file_1")
    assert first == connector_external_id("col-a", "res_library", "file_1")
    assert first.startswith("cx.")
    assert first != connector_external_id("col-b", "res_library", "file_1")
    assert first != connector_external_id("col-a", "res_other", "file_1")
    assert "file_1" not in first


@pytest.mark.asyncio
async def test_walk_bounds_pagination_dedupe_and_unchanged() -> None:
    reader = MemoryReader()
    for index in range(201):
        reader.add_file(f"n{index}", f"n{index}.txt", "r", b"x", folder="wide")
    reader.add_file("n0", "duplicate.txt", "r", b"x", folder="wide")
    wide = _blank_job("wide")
    await _drain(reader, wide)
    assert wide["counts"]["discovered"] == 200
    assert wide["counts"]["skipped_budget"] == 1
    assert reader.lists > 1

    chain = MemoryReader()
    cursor = "f0"
    chain.folders[cursor] = []
    for depth in range(1, 7):
        child = f"f{depth}"
        chain.folders[cursor] = [ConnectorNode(remote_id=child, name=child, kind="folder", revision="")]
        chain.folders[child] = []
        cursor = child
    chain.add_file("kept", "kept.txt", "r", b"kept", folder="f5")
    chain.add_file("too-deep", "deep.txt", "r", b"deep", folder="f6")
    nested = _blank_job("f0")
    found: list[str] = []
    for _ in range(40):
        found.extend(item["remote_id"] for item in await take_slice(chain, nested))
        if not nested["queue"]:
            break
    assert "kept" in found
    assert "too-deep" not in found
    assert nested["counts"]["skipped_budget"] >= 1

    same = MemoryReader()
    same.add_file("stable", "stable.txt", "etag-1", b"same", folder="box")
    unchanged = _blank_job("box", {"stable": "etag-1"})
    await _drain(same, unchanged)
    assert unchanged["counts"]["unchanged"] == 1
    assert unchanged["counts"]["discovered"] == 0
