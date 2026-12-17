from __future__ import annotations

import hashlib
import io
import re

import blake3
import imagehash
from PIL import Image

_WS_RE = re.compile(r"[ \t]+")
_NL_RE = re.compile(r"\n{3,}")
_SENT_BOUNDARY_CHARS = frozenset("。！？；.!?\n")
_CJK_RUN_RE = re.compile(
    r"[\u3041-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff"
    r"\uac00-\ud7a3\uf900-\ufaff\U00020000-\U000323af]+"
)

# Deterministic 256-entry Gear lookup table for FastCDC rolling hash
_GEAR_TABLE: tuple[int, ...] = tuple(
    int.from_bytes(blake3.blake3(f"deltarag-gear-{i}".encode()).digest(length=8), "little")
    for i in range(256)
)
_UINT64_MASK = (1 << 64) - 1


def normalize_text(text: str) -> str:
    """Normalize line endings and redundant horizontal whitespace without erasing semantic edits."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text)
    text = _NL_RE.sub("\n\n", text)
    return text.strip()


def compute_text_exact_hash(text: str) -> str:
    """Cryptographic BLAKE3 content identity hash (256-bit hex) for text units.

    Any single digit/character change deterministically invalidates the hash.
    """
    norm = normalize_text(text)
    return blake3.blake3(norm.encode("utf-8")).hexdigest()


def compute_visual_exact_hash(image_bytes: bytes, associated_text: str = "") -> str:
    """Cryptographic BLAKE3 identity hash for a visual region (exact PNG bytes + caption/table text).

    CRITICAL: Never use perceptual hash (pHash) for skip/reuse decisions; pHash discards
    high-frequency DCT detail and will silently miss numeric edits like 999 -> 1299.
    """
    h = blake3.blake3()
    h.update(image_bytes)
    if associated_text:
        h.update(b"\x00")
        h.update(normalize_text(associated_text).encode("utf-8"))
    return h.hexdigest()


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_blake3_bytes(data: bytes) -> str:
    return blake3.blake3(data).hexdigest()


_TEXT_FILE_SUFFIXES = {".md", ".markdown", ".txt"}


def file_source_digest(data: bytes, suffix: str) -> str:
    """Identity of a synced file. Text ignores line endings and redundant whitespace."""
    if suffix.lower() in _TEXT_FILE_SUFFIXES:
        try:
            return compute_text_exact_hash(data.decode("utf-8"))
        except UnicodeDecodeError:
            return compute_blake3_bytes(data)
    return compute_blake3_bytes(data)


def compute_embed_cache_key(
    *,
    model_fingerprint: str,
    dimensions: int,
    modality: str,
    input_hash: str,
) -> str:
    """Deterministic content-addressed key for reusable embeddings (model + dim + exact input)."""
    raw = f"{model_fingerprint}|{dimensions}|{modality}|{input_hash}".encode()
    return blake3.blake3(raw).hexdigest()


def compute_phash(image_bytes: bytes) -> str:
    """64-bit perceptual hash used ONLY as a secondary feature for cross-version anchor alignment."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        return str(imagehash.phash(img.convert("RGB"), hash_size=8))


def phash_hamming_distance(hash_a: str | None, hash_b: str | None) -> int | None:
    if not hash_a or not hash_b:
        return None
    try:
        ia = imagehash.hex_to_hash(hash_a)
        ib = imagehash.hex_to_hash(hash_b)
        return int(ia - ib)
    except Exception:
        return None


def fastcdc_split_cjk_safe(
    text: str,
    *,
    min_chars: int = 400,
    avg_chars: int = 900,
    max_chars: int = 1600,
) -> list[str]:
    """Sentence-boundary constrained FastCDC (Gear Rolling Hash) for oversized unstructured blocks.

    Only invoked as a fallback when an AST paragraph exceeds `max_chars`.
    Evaluates Gear hash cut points ONLY at CJK/English sentence boundaries so:
    1. Local insertions self-synchronize within 1-2 chunks (avoiding cascade boundary shift), and
    2. Chunks never slice mid-sentence or crash on spaceless CJK text.
    """
    norm = normalize_text(text)
    if len(norm) <= max_chars:
        return [norm] if norm else []

    cjk_chars = sum(match.end() - match.start() for match in _CJK_RUN_RE.finditer(norm))
    cjk_dominant = cjk_chars * 4 >= len(norm)
    # Low Gear bits at repeated CJK punctuation mostly reflect the same suffix.
    # Sample higher bits for clause context and use denser masks at sparse sentence boundaries.
    mask_sent_small, mask_sent_large = (7, 1) if cjk_dominant else (15, 3)
    sentence_hash_shift = 40 if cjk_dominant else 0
    mask_char_small = (1 << 9) - 1  # ~512-char expected step for punctuationless CJK fallback
    mask_char_large = (1 << 7) - 1  # ~128-char expected step after avg_chars

    chunks: list[str] = []
    n = len(norm)
    start = 0

    while start < n:
        remaining = n - start
        if remaining <= max_chars:
            piece = norm[start:].strip()
            if piece:
                chunks.append(piece)
            break

        fp = 0
        cut = -1
        last_sent_boundary = -1
        first_char_resync = -1
        end_limit = min(n, start + max_chars)

        for pos in range(start, end_limit):
            ch = norm[pos]
            cp = ord(ch)
            # Mix both low and high bytes so CJK code points have full Gear entropy!
            fp = ((fp << 1) + _GEAR_TABLE[cp & 0xFF] + _GEAR_TABLE[(cp >> 8) & 0xFF]) & _UINT64_MASK
            offset = pos - start + 1

            if offset < min_chars:
                continue

            if ch in _SENT_BOUNDARY_CHARS:
                last_sent_boundary = pos + 1
                mask = mask_sent_small if offset < avg_chars else mask_sent_large
                if ((fp >> sentence_hash_shift) & mask) == 0:
                    cut = pos + 1
                    break
            elif first_char_resync == -1:
                cmask = mask_char_small if offset < avg_chars else mask_char_large
                if (fp & cmask) == 0:
                    first_char_resync = pos + 1

        if cut == -1:
            if last_sent_boundary != -1:
                cut = last_sent_boundary
            elif first_char_resync != -1:
                cut = first_char_resync
            else:
                cut = end_limit

        piece = norm[start:cut].strip()
        if piece:
            chunks.append(piece)
        start = cut

    return chunks
