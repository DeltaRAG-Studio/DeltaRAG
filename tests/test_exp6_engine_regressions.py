from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from random import Random
from statistics import mean, median

import pytest
from scipy.sparse import csr_matrix

from deltarag.engine.diff_engine import DeltaDiffEngine
from deltarag.engine.hasher import fastcdc_split_cjk_safe, normalize_text
from deltarag.models import ChunkRecord, ParsedUnit


@pytest.mark.parametrize("split", [True, False], ids=["split", "merge"])
def test_csr_alignment_matches_pairwise_with_tied_templates(monkeypatch, split: bool) -> None:
    left = "load seed counter compute"
    right = "emit polynomial vector result"
    joined = f"{left} {right}"
    members = [left, f"{left} seed", right, f"{right} vector"]
    old_texts, new_texts = ([joined], members) if split else (members, [joined])
    old = [
        ChunkRecord(
            chunk_id=str(i), anchor_id=str(i), lineage_id="doc", collection_id="kb",
            version=1, modality="text", exact_hash=str(i), text_content=text,
            valid_from=datetime.now(UTC),
        )
        for i, text in enumerate(old_texts)
    ]
    new = [ParsedUnit(modality="text", text_content=text) for text in new_texts]

    # Independent all-pairs containment oracle for this fixture. Every accepted member
    # is either a perfect subset or a duplicate of an earlier member's token set.
    covered: set[str] = set()
    expected = []
    for oi, old_text in enumerate(old_texts):
        for ni, new_text in enumerate(new_texts):
            old_tokens, new_tokens = set(old_text.split()), set(new_text.split())
            smaller, larger = (new_tokens, old_tokens) if split else (old_tokens, new_tokens)
            if smaller <= larger and smaller.isdisjoint(covered):
                expected.append((oi, ni, "split" if split else "merged", 1.0, 1.0))
                covered.update(smaller)
    assert len(expected) == 2

    matmul = csr_matrix.__matmul__

    def reverse_csr_columns(self, other):
        result = matmul(self, other).tocsr()
        result.sort_indices()
        for start, end in zip(result.indptr[:-1], result.indptr[1:], strict=True):
            result.indices[start:end] = result.indices[start:end][::-1]
            result.data[start:end] = result.data[start:end][::-1]
        result.has_sorted_indices = False
        result.has_canonical_format = False
        return result

    engine = object.__new__(DeltaDiffEngine)
    assert engine._two_stage_evolution_align(new, [None] * len(new), old) == ({}, expected)
    monkeypatch.setattr(csr_matrix, "__matmul__", reverse_csr_columns)
    assert engine._two_stage_evolution_align(new, [None] * len(new), old) == ({}, expected)


def _chinese_spec() -> str:
    rng = Random(20261206)
    topics = (
        "数据主权与跨境传输合规要求",
        "双时态知识库审计追溯机制",
        "多模态图表切片引用定位规范",
        "异步微批嵌入队列故障恢复策略",
        "向量索引高频删改隔离与重压缩流程",
        "企业多租户行级权限控制与密钥轮换",
    )
    return "".join(
        f"第{i}条（{topics[i % len(topics)]}）：系统在处理编号 CL-{i:04d} 的业务记录时，"
        f"必须在 {rng.randint(10, 999)} 毫秒内完成密码学哈希校验、版本快照登记以及热冷分区"
        "事务提交。任何未经授权的历史快照篡改均须触发审计告警并保留完整事务时间戳，"
        "确保现行检索零过期污染与零未来泄漏。"
        for i in range(1, 241)
    )


_AMENDMENT = (
    " [Amendment Notice 2026-12: Section compliance threshold updated to 99.95% "
    "with mandatory cryptographic verification audit trail.] "
)


def _reuse(previous: list[str], revision: list[str]) -> float:
    return sum((Counter(previous) & Counter(revision)).values()) / len(revision)


@pytest.mark.parametrize(
    ("position", "old_reuse"), [(0.05, 0.3492), (0.50, 0.4841), (0.90, 0.8714)]
)
def test_fastcdc_resynchronizes_chinese_spec_edits(position: float, old_reuse: float) -> None:
    text = _chinese_spec()
    offset = text.index("。", int(len(text) * position)) + 1
    revisions = (
        text[:offset] + _AMENDMENT + text[offset:],
        text[:offset] + text[offset + 120 :],
        text[:offset] + " (rev. 2026) " + text[offset + 5 :],
    )
    chunks = fastcdc_split_cjk_safe(text)
    assert 850 <= median(map(len, chunks)) <= 1050
    assert max(map(len, chunks)) <= 1600
    cdc_reuse = mean(_reuse(chunks, fastcdc_split_cjk_safe(revision)) for revision in revisions)

    def fixed_window(raw: str) -> list[str]:
        normalized = normalize_text(raw)
        return [normalized[i : i + 900].strip() for i in range(0, len(normalized), 900)]

    fixed_before = fixed_window(text)
    fixed_reuse = mean(_reuse(fixed_before, fixed_window(revision)) for revision in revisions)
    assert cdc_reuse >= 0.92
    assert cdc_reuse >= max(old_reuse, fixed_reuse) + 0.08


def test_fastcdc_preserves_english_chunks_byte_for_byte() -> None:
    text = " ".join(
        f"Clause {i}. Inspect the supply circuit and record the calibrated reading "
        f"for sample {i * 17 % 997}."
        for i in range(240)
    )
    anchor = int(len(text) * 0.05)
    offset = text.index(". ", anchor) + 1
    edited = text[:offset] + _AMENDMENT + text[offset:]
    fingerprints = [
        sha256("\0".join(fastcdc_split_cjk_safe(raw)).encode()).hexdigest()
        for raw in (text, edited)
    ]
    # Ordered chunk fingerprints captured with the legacy English masks.
    assert fingerprints == [
        "9c2aa363a985c64366fcc8e534f08bfa4e8f12721252da565179aeb5f214529b",
        "af4fac75e0054bd0d2e676d62605967bf85d9c8cfe148781550ed6fc93b2ec7a",
    ]
