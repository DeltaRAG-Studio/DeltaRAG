from __future__ import annotations

import io
import json
import math
import re
import tempfile
from pathlib import Path

import pymupdf as fitz
from PIL import Image

from deltarag.config import ParserConfig
from deltarag.engine.hasher import (
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
    fastcdc_split_cjk_safe,
    normalize_text,
)
from deltarag.models import BBox, ChunkRecord, CrossRefEdge, ParsedUnit, TocNode
from deltarag.parsers.base import BaseParser, ParseResult
from deltarag.parsers.docling_serve import (
    SIDECAR_FINGERPRINT_NAME,
    DoclingServeError,
    docling_serve_url,
    parse_with_docling_serve,
)
from deltarag.parsers.heading_infer import (
    EXPLICIT_STRUCTURE_CONFIDENCE,
    SYNTHETIC_STRUCTURE_CONFIDENCE,
    HeadingJudgement,
    TextBlockObs,
    body_font_size,
    body_indent,
    judge_heading,
    refine_numbering_continuity,
    weighted_median,
)
from deltarag.parsers.ocr import (
    OCRRegionRequest,
    OCRResultCache,
    RegionOCRProvider,
    resolve_ocr_provider,
)
from deltarag.parsers.page_skip import (
    compute_page_reuse_plan,
    compute_pdf_page_fingerprints,
    parse_page_manifest,
    triage_pdf_page,
)
from deltarag.parsers.pdf_form_layout import (
    add_form_locations,
    form_widgets,
    order_form_blocks,
    separate_form_cells,
)
from deltarag.parsers.pdf_heading_context import requires_full_parse
from deltarag.parsers.pdf_snapshot_order import order_reusable_chunks


def _norm_bbox(raw: tuple, page_width: float, page_height: float) -> BBox:
    x0, y0, x1, y1 = raw
    return BBox(
        l=round(float(x0) / page_width, 4),
        t=round(float(y0) / page_height, 4),
        r=round(float(x1) / page_width, 4),
        b=round(float(y1) / page_height, 4),
    )


_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
# level, title, section_path, page_num, structure_confidence
HeadingRec = tuple[int, str, str, int | None, float]

# Zero-LLM Cross-Reference & Explicit Amendment Patterns (CJK + English)
_INTERNAL_SEC_RE = re.compile(
    r"(?:参见|详见|见|依据|参照)\s*(第\s*[\d一二三四五六七八九十.]+\s*[章节条条款]|附录\s*[A-Za-z\d]+)"
    r"|(?:see|refer\s+to|pursuant\s+to)\s+((?:Section|Clause|Article|Appendix)\s+[\dA-Za-z.]+)",
    re.IGNORECASE,
)
_TABLE_FIG_RE = re.compile(
    r"(?:如|见|参见)\s*([图表]\s*[\d.-]+)"
    r"|(?:see|in)\s+((?:Table|Figure|Fig\.|Chart)\s*[\d.-]+)",
    re.IGNORECASE,
)
_AMENDMENT_RE = re.compile(
    r"(?:修订|废止|替代|取代|supersedes?|amends?|repeals?)\s*[《\"']?([^》\"'\n，。,.;]{2,40})[》\"']?",
    re.IGNORECASE,
)


def is_docling_installed() -> bool:
    try:
        import docling  # noqa: F401

        return True
    except Exception:
        return False


def extract_zero_llm_cross_refs(
    source_chunk_id: str,
    text: str,
    known_section_paths: list[str],
) -> list[CrossRefEdge]:
    """Deterministic zero-LLM extractor for internal section/table links and explicit amendments."""
    if not text:
        return []
    refs: list[CrossRefEdge] = []
    seen: set[tuple[str, str]] = set()

    def _resolve_section(ref_token: str) -> str:
        low = ref_token.lower().replace(" ", "")
        # Extract numeric/letter identifier (e.g. "3.2", "B")
        id_m = re.search(r"([\d]+(?:\.[\d]+)*|[a-z])$", low)
        needle = id_m.group(1) if id_m else low
        for sp in known_section_paths:
            sp_low = sp.lower()
            if ref_token.lower() in sp_low or (needle and needle in sp_low):
                return sp
        return ""

    for m in _INTERNAL_SEC_RE.finditer(text):
        target = (m.group(1) or m.group(2) or "").strip()
        if target and ("internal_section", target) not in seen:
            seen.add(("internal_section", target))
            refs.append(
                CrossRefEdge(
                    source_chunk_id=source_chunk_id,
                    target_ref_text=target,
                    target_section_path=_resolve_section(target),
                    ref_type="internal_section",
                )
            )

    for m in _TABLE_FIG_RE.finditer(text):
        target = (m.group(1) or m.group(2) or "").strip()
        if target and ("table_fig", target) not in seen:
            seen.add(("table_fig", target))
            refs.append(
                CrossRefEdge(
                    source_chunk_id=source_chunk_id,
                    target_ref_text=target,
                    target_section_path=_resolve_section(target),
                    ref_type="table_fig",
                )
            )

    for m in _AMENDMENT_RE.finditer(text):
        target = (m.group(1) or "").strip()
        if target and ("amendment", target) not in seen:
            seen.add(("amendment", target))
            refs.append(
                CrossRefEdge(
                    source_chunk_id=source_chunk_id,
                    target_ref_text=target,
                    target_section_path="",
                    ref_type="amendment",
                )
            )

    return refs


def _split_paragraph_v02(text: str, max_chars: int) -> list[str]:
    """v0.2 Anti-Boundary-Shift Chunker:
    1. Keep intact AST paragraphs untouched whenever <= max_chars (never greedily glue unrelated paragraphs!).
    2. Only fall back to CJK/sentence-boundary FastCDC (Gear rolling hash) for oversized blocks (> max_chars).
    """
    norm = normalize_text(text)
    if not norm:
        return []
    if len(norm) <= max_chars:
        return [norm]
    return fastcdc_split_cjk_safe(
        norm,
        min_chars=max(250, max_chars // 4),
        avg_chars=max(500, int(max_chars * 0.65)),
        max_chars=max_chars,
    )


def stitch_cross_page_tables(units: list[ParsedUnit]) -> list[ParsedUnit]:
    """Multi-Page Table Stitcher:
    Detects continuation Markdown tables spanning consecutive pages (p -> p+1 -> p+2 ...)
    with matching column count and missing header separator, merging them into one logical table
    while recording all contributing `stitched_from_pages`.
    """
    if len(units) < 2:
        return units

    def _is_md_table(t: str) -> bool:
        lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
        return len(lines) >= 2 and all(ln.startswith("|") for ln in lines[:2])

    def _has_header_sep(t: str) -> bool:
        lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
        return len(lines) >= 2 and bool(re.match(r"^\|[\s:|-]+\|$", lines[1]))

    def _col_count(t: str) -> int:
        first = next((ln.strip() for ln in t.splitlines() if ln.strip().startswith("|")), "")
        return max(0, first.count("|") - 1)

    stitched: list[ParsedUnit] = []
    i = 0
    while i < len(units):
        cur = units[i]
        if (
            cur.modality == "text"
            and cur.page_num is not None
            and _is_md_table(cur.text_content)
            and _has_header_sep(cur.text_content)
        ):
            cols = _col_count(cur.text_content)
            merged_parts = [cur.text_content]
            pages_chain = list(cur.stitched_from_pages) if cur.stitched_from_pages else [cur.page_num]
            last_page = pages_chain[-1]
            j = i + 1
            while j < len(units):
                nxt = units[j]
                if (
                    nxt.modality == "text"
                    and nxt.page_num == last_page + 1
                    and _is_md_table(nxt.text_content)
                    and not _has_header_sep(nxt.text_content)
                    and _col_count(nxt.text_content) == cols
                ):
                    merged_parts.append(nxt.text_content)
                    pages_chain.append(nxt.page_num)
                    last_page = nxt.page_num
                    j += 1
                else:
                    break
            if len(merged_parts) > 1:
                merged_txt = normalize_text("\n".join(merged_parts))
                stitched.append(
                    ParsedUnit(
                        modality="text",
                        section_path=cur.section_path,
                        text_content=merged_txt,
                        page_num=cur.page_num,
                        bbox=cur.bbox,
                        reading_order=cur.reading_order,
                        exact_hash=compute_text_exact_hash(merged_txt),
                        stitched_from_pages=pages_chain,
                    )
                )
                i = j
                continue
        stitched.append(cur)
        i += 1
    return stitched


def _unpack_heading(item: tuple) -> HeadingRec:
    """Accept legacy 4-tuples from older call sites. Missing confidence stays explicit (1.0)."""
    if len(item) >= 5:
        level, title, section_path, page_num, confidence = item[:5]
    else:
        level, title, section_path, page_num = item[:4]
        confidence = EXPLICIT_STRUCTURE_CONFIDENCE
    page = int(page_num) if page_num is not None else None
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        conf = EXPLICIT_STRUCTURE_CONFIDENCE
    if math.isnan(conf):
        conf = EXPLICIT_STRUCTURE_CONFIDENCE
    return int(level), str(title), str(section_path), page, max(0.0, min(1.0, conf))


def _build_toc_tree_from_headings(
    headings: list[tuple],
    units: list[ParsedUnit],
) -> list[TocNode]:
    """Assemble nested TocNode tree with Merkle subtree hashes (content-decoupled from page_num)."""
    by_section_hashes: dict[str, list[str]] = {}
    by_section_counts: dict[str, tuple[int, int]] = {}
    for u in units:
        sec = u.section_path or "Root"
        by_section_hashes.setdefault(sec, []).append(u.exact_hash)
        tc, vc = by_section_counts.get(sec, (0, 0))
        if u.modality == "visual_region":
            by_section_counts[sec] = (tc, vc + 1)
        else:
            by_section_counts[sec] = (tc + 1, vc)

    if not headings:
        hashes = "|".join(sorted(u.exact_hash for u in units))
        tc = sum(1 for u in units if u.modality == "text")
        vc = sum(1 for u in units if u.modality == "visual_region")
        return [
            TocNode(
                node_id="root",
                title="Document",
                level=1,
                section_path="Document",
                page_num=1 if units else None,
                node_hash=compute_text_exact_hash(hashes or "empty"),
                chunk_count=tc,
                visual_count=vc,
                structure_confidence=SYNTHETIC_STRUCTURE_CONFIDENCE,
                children=[],
            )
        ]

    roots: list[TocNode] = []
    stack: list[TocNode] = []
    seen_paths: set[str] = set()

    for idx, raw in enumerate(headings):
        level, title, section_path, page_num, confidence = _unpack_heading(raw)
        if section_path in seen_paths:
            continue
        seen_paths.add(section_path)
        sec_hashes = by_section_hashes.get(section_path, [])
        tc, vc = by_section_counts.get(section_path, (0, 0))
        # Merkle node hash depends ONLY on child content hashes (decoupled from title/path for rename detection!)
        content_sig = "|".join(sec_hashes) if sec_hashes else section_path
        node = TocNode(
            node_id=f"sec-{idx + 1}",
            title=title,
            level=level,
            section_path=section_path,
            page_num=page_num,
            node_hash=compute_text_exact_hash(content_sig),
            chunk_count=tc,
            visual_count=vc,
            structure_confidence=confidence,
            children=[],
        )
        while stack and stack[-1].level >= level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)

    def _rollup(n: TocNode) -> str:
        child_hashes = [_rollup(ch) for ch in n.children]
        if child_hashes:
            n.node_hash = compute_text_exact_hash(f"{n.node_hash}|{'|'.join(child_hashes)}")
        return n.node_hash

    for r in roots:
        _rollup(r)
    return roots


def _line_style(line: dict) -> dict | None:
    samples: list[tuple[float, int]] = []
    bold_weight = 0
    total_weight = 0
    parts: list[str] = []
    for span in line.get("spans") or []:
        text = span.get("text") or ""
        if not text:
            continue
        parts.append(text)
        weight = len(text.replace(" ", "")) or 1
        size = float(span.get("size") or 0.0)
        samples.append((size, weight))
        total_weight += weight
        if int(span.get("flags") or 0) & 16:
            bold_weight += weight
    raw = "".join(parts)
    if not raw.strip():
        return None
    return {
        "text": raw,
        "bbox": tuple(line.get("bbox") or (0.0, 0.0, 0.0, 0.0)),
        "font_size": weighted_median(samples) if samples else 0.0,
        "bold_ratio": (bold_weight / total_weight) if total_weight else 0.0,
        "weight": total_weight or len(raw.strip()),
    }


def _group_styled_lines(block: dict, *, form_cells: bool = False) -> list[list[dict]]:
    """Split a text block when font size or bold changes, so a title is not glued to its body."""
    groups: list[list[dict]] = []
    for line in block.get("lines") or []:
        style = _line_style(line)
        if style is None:
            continue
        if groups:
            prev = groups[-1][-1]
            same_size = abs(prev["font_size"] - style["font_size"]) < 0.6
            same_bold = abs(prev["bold_ratio"] - style["bold_ratio"]) < 0.25
            separate_cells = form_cells and separate_form_cells(prev, style)
            if same_size and same_bold and not separate_cells:
                groups[-1].append(style)
                continue
        groups.append([style])
    return groups


def _obs_from_line_group(
    group: list[dict],
    *,
    page_num: int,
    reading_index: int,
    page_width: float,
    page_height: float,
    prev_bottom: float | None,
) -> TextBlockObs:
    text = normalize_text("\n".join(str(line["text"]) for line in group))
    weight = sum(int(line["weight"]) for line in group) or max(1, len(text))
    font_size = weighted_median([(float(line["font_size"]), int(line["weight"])) for line in group])
    bold_ratio = sum(float(line["bold_ratio"]) * int(line["weight"]) for line in group) / weight
    x0 = min(float(line["bbox"][0]) for line in group)
    y0 = min(float(line["bbox"][1]) for line in group)
    gap = (y0 - prev_bottom) if prev_bottom is not None else y0
    return TextBlockObs(
        page_num=page_num,
        reading_index=reading_index,
        text=text,
        font_size=font_size,
        bold_ratio=bold_ratio,
        indent_norm=x0 / page_width,
        gap_before=max(0.0, gap),
        y_norm=y0 / page_height,
        line_count=len(group),
        char_count=len(text),
    )


class DoclingParser(BaseParser):
    """Primary DeltaRAG v0.2 parser: IBM Docling (MIT) + Tier-0 Tall-Box XY-Cut Page Skip.

    - AST & paragraph-first chunking (zero boundary shift cascade!), CJK FastCDC fallback for >1600 char blocks.
    - Cross-page table stitching + 150 DPI index / optional high-res visual crop.
    """

    name = "docling"

    def __init__(self, cfg: ParserConfig) -> None:
        self.cfg = cfg
        self._converter = None
        self._ocr_provider: RegionOCRProvider | None = None
        self.last_ocr_notice: str = ""

    def _resolve_ocr_provider(self) -> RegionOCRProvider:
        if self._ocr_provider is None:
            self._ocr_provider = resolve_ocr_provider(self.cfg.ocr_provider)
        return self._ocr_provider

    def _ocr_cache(self) -> OCRResultCache:
        raw = (self.cfg.ocr_cache_dir or "").strip()
        directory = Path(raw) if raw else Path(tempfile.gettempdir()) / "deltarag-ocr-cache"
        return OCRResultCache(directory)

    def _page_fingerprint(self, page_fingerprints: dict[str, str] | None, page_num: int) -> str:
        if not page_fingerprints:
            return f"page:{page_num}"
        manifest = parse_page_manifest(page_fingerprints.get(str(page_num), ""))
        return str(manifest.get("page_hash") or f"page:{page_num}")

    def _page_needs_region_ocr(self, page: fitz.Page) -> bool:
        """OCR only for a scanned / unreadable page, and only when the option is on."""
        if self.cfg.ocr_fallback != "scanned_only":
            return False
        if triage_pdf_page(page) != "scanned":
            return False
        provider = self._resolve_ocr_provider()
        if not provider.available:
            self.last_ocr_notice = provider.unavailable_reason
            return False
        return True

    def _region_ocr_units(
        self,
        page: fitz.Page,
        *,
        page_num: int,
        section_path: str,
        page_fingerprint: str,
    ) -> list[ParsedUnit]:
        """Partition OCR for one unreadable page. The rendered PNG is always kept."""
        provider = self._resolve_ocr_provider()
        pw, ph = max(1.0, page.rect.width), max(1.0, page.rect.height)
        zoom = self.cfg.render_dpi / 72.0
        matrix = fitz.Matrix(zoom, zoom)
        regions: list[tuple[BBox, fitz.Rect, bytes]] = []
        for block in page.get_text("dict").get("blocks", []):
            if int(block.get("type", 0)) != 1:
                continue
            raw = tuple(block.get("bbox") or (0.0, 0.0, pw, ph))
            clip = fitz.Rect(*raw)
            if clip.width < 24 or clip.height < 24:
                continue
            png = page.get_pixmap(matrix=matrix, clip=clip).tobytes("png")
            regions.append((_norm_bbox(raw, pw, ph), clip, png))
        if not regions:
            png = page.get_pixmap(matrix=matrix).tobytes("png")
            regions.append((BBox(l=0.0, t=0.0, r=1.0, b=1.0), page.rect, png))

        page_png = regions[0][2] if len(regions) == 1 else page.get_pixmap(matrix=matrix).tobytes("png")
        requests = [OCRRegionRequest(bbox=bbox, image_bytes=png) for bbox, _clip, png in regions]
        cached = self._ocr_cache().get(page_fingerprint, provider.model_signature)
        if cached is None:
            recognized = provider.recognize_regions(page_png, requests)
            self._ocr_cache().put(page_fingerprint, provider.model_signature, recognized)
        else:
            recognized = cached

        units: list[ParsedUnit] = []
        threshold = self.cfg.ocr_confidence_threshold
        for index, (bbox, _clip, png) in enumerate(regions):
            result = recognized[index] if index < len(recognized) else None
            text = result.text if result is not None else ""
            confidence = None if result is None else result.confidence
            conf = None if confidence is None else max(0.0, min(1.0, float(confidence)))
            caption = text.strip() or f"Figure ({section_path})"
            units.append(
                ParsedUnit(
                    modality="visual_region",
                    section_path=section_path,
                    text_content=caption,
                    page_num=page_num,
                    reading_order=index,
                    bbox=result.bbox if result is not None else bbox,
                    image_bytes=png,
                    exact_hash=compute_visual_exact_hash(png, caption),
                    perceptual_hash=compute_phash(png),
                    ocr_model=provider.model_signature,
                    ocr_confidence=conf,
                    needs_visual_verification=conf is None or conf < threshold,
                )
            )
        return units

    def _get_docling_converter(self):
        if self._converter is not None:
            return self._converter
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pdf_opts = PdfPipelineOptions()
        self._configure_pdf_pipeline(pdf_opts)

        self._converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_opts),
            }
        )
        return self._converter

    def _configure_pdf_pipeline(self, pdf_opts: object) -> None:
        """Map ParserConfig onto Docling PdfPipelineOptions.

        Picture and table crops stay on so visual regions remain first-class.
        Region OCR runs separately, after checking the native PDF text layer.
        """
        pdf_opts.generate_picture_images = self.cfg.docling_generate_picture_images  # type: ignore[attr-defined]
        pdf_opts.generate_table_images = self.cfg.docling_generate_table_images  # type: ignore[attr-defined]
        pdf_opts.images_scale = max(1.0, self.cfg.render_dpi / 72.0)  # type: ignore[attr-defined]
        if hasattr(pdf_opts, "do_ocr"):
            pdf_opts.do_ocr = False  # type: ignore[attr-defined]
        if self.cfg.docling_do_table_structure is not None and hasattr(pdf_opts, "do_table_structure"):
            pdf_opts.do_table_structure = self.cfg.docling_do_table_structure  # type: ignore[attr-defined]

    def parse_text(self, text: str, *, title: str = "", source_format: str = "md") -> ParseResult:
        """v0.2 AST-section + paragraph-atomic Markdown parser (prevents boundary shift cascade)."""
        lines = text.replace("\r\n", "\n").split("\n")
        heading_stack: list[tuple[int, str]] = []
        headings: list[HeadingRec] = []
        units: list[ParsedUnit] = []

        current_section = title or "Document"
        buf_lines: list[str] = []

        def _flush_buffer() -> None:
            raw = "\n".join(buf_lines).strip()
            buf_lines.clear()
            if not raw:
                return
            # Paragraph-atomic emission: each logical paragraph/table is its own unit unless tiny (<60 chars)
            paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
            pending_tiny = ""
            for p in paras:
                is_table = p.startswith("|") and "\n|" in p
                if is_table:
                    if pending_tiny:
                        norm_p = normalize_text(pending_tiny)
                        units.append(
                            ParsedUnit(
                                modality="text",
                                section_path=current_section,
                                text_content=norm_p,
                                page_num=1,
                                exact_hash=compute_text_exact_hash(norm_p),
                            )
                        )
                        pending_tiny = ""
                    norm_t = normalize_text(p)
                    units.append(
                        ParsedUnit(
                            modality="text",
                            section_path=current_section,
                            text_content=norm_t,
                            page_num=1,
                            exact_hash=compute_text_exact_hash(norm_t),
                        )
                    )
                    continue

                if pending_tiny:
                    p = f"{pending_tiny}\n\n{p}"
                    pending_tiny = ""

                if len(p) < self.cfg.min_text_chunk_chars:
                    pending_tiny = p
                    continue

                for piece in _split_paragraph_v02(p, self.cfg.max_text_chunk_chars):
                    units.append(
                        ParsedUnit(
                            modality="text",
                            section_path=current_section,
                            text_content=piece,
                            page_num=1,
                            exact_hash=compute_text_exact_hash(piece),
                        )
                    )

            if pending_tiny:
                norm_p = normalize_text(pending_tiny)
                units.append(
                    ParsedUnit(
                        modality="text",
                        section_path=current_section,
                        text_content=norm_p,
                        page_num=1,
                        exact_hash=compute_text_exact_hash(norm_p),
                    )
                )

        for line in lines:
            m = _MD_HEADING_RE.match(line)
            if m:
                _flush_buffer()
                level = len(m.group(1))
                htitle = m.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, htitle))
                current_section = " > ".join(h[1] for h in heading_stack)
                headings.append(
                    (level, htitle, current_section, 1, EXPLICIT_STRUCTURE_CONFIDENCE)
                )
            else:
                buf_lines.append(line)

        _flush_buffer()
        for index, unit in enumerate(units):
            unit.reading_order = index
        toc_tree = _build_toc_tree_from_headings(headings, units)
        return ParseResult(
            units=units,
            toc_tree=toc_tree,
            page_fingerprints={},
            pages_total=1,
            pages_skipped=0,
            source_format=source_format,
            parser_used="markdown-ast-v02",
        )

    def _units_from_prev_chunks(
        self,
        prev_active_chunks: list[ChunkRecord] | None,
        reused_new_to_old: dict[int, int],
        invalidated_old_pages: set[int] | None = None,
    ) -> list[ParsedUnit]:
        """Carry forward cached chunks for skipped pages, remapping page_num across page shifts."""
        if not prev_active_chunks or not reused_new_to_old:
            return []
        invalidated = invalidated_old_pages or set()
        old_to_new_pages: dict[int, list[int]] = {}
        for new_p, old_p in reused_new_to_old.items():
            if old_p not in invalidated:
                old_to_new_pages.setdefault(old_p, []).append(new_p)

        out: list[ParsedUnit] = []
        order_on_page: dict[int, int] = {}
        for ch in prev_active_chunks:
            if ch.page_num is None or ch.page_num not in old_to_new_pages:
                continue
            for new_p in old_to_new_pages[ch.page_num]:
                reading_order = order_on_page.get(new_p, 0)
                order_on_page[new_p] = reading_order + 1
                out.append(
                    ParsedUnit(
                        modality=ch.modality,
                        section_path=ch.section_path,
                        text_content=ch.text_content,
                        page_num=new_p,
                        bbox=ch.bbox,
                        reading_order=reading_order,
                        exact_hash=ch.exact_hash,
                        perceptual_hash=ch.perceptual_hash,
                        blob_uri=ch.blob_uri,
                        hi_res_blob_uri=ch.hi_res_blob_uri,
                        ocr_model=ch.ocr_model,
                        ocr_confidence=ch.ocr_confidence,
                        needs_visual_verification=(
                            ch.needs_visual_verification
                            if not ch.ocr_model
                            else ch.ocr_confidence is None
                            or ch.ocr_confidence < self.cfg.ocr_confidence_threshold
                        ),
                    )
                )
        return out

    def _parse_with_docling_sdk(
        self,
        file_path: Path,
        page_ranges: list[tuple[int, int]] | None,
        *,
        root_section: str | None = None,
    ) -> tuple[list[ParsedUnit], list[tuple[int, str, str, int | None]]]:
        converter = self._get_docling_converter()
        units: list[ParsedUnit] = []
        headings: list[HeadingRec] = []
        heading_stack: list[tuple[int, str]] = []
        current_section = root_section or file_path.stem
        page_orders: dict[int, int] = {}

        def _next_order(page_no: int) -> int:
            nxt = page_orders.get(page_no, 0)
            page_orders[page_no] = nxt + 1
            return nxt

        ranges_to_run = page_ranges if page_ranges is not None else [None]
        for rng in ranges_to_run:
            kwargs = {"page_range": rng} if rng is not None else {}
            conv = converter.convert(str(file_path), **kwargs)
            doc = conv.document

            for item, _level in doc.iterate_items():
                label = str(getattr(item, "label", "")).lower()
                prov_list = getattr(item, "prov", None) or []
                page_no = int(prov_list[0].page_no) if prov_list else 1
                bbox_obj: BBox | None = None
                if prov_list and getattr(prov_list[0], "bbox", None) is not None:
                    b = prov_list[0].bbox
                    bbox_obj = BBox(
                        l=float(getattr(b, "l", 0.0)),
                        t=float(getattr(b, "t", 0.0)),
                        r=float(getattr(b, "r", 1.0)),
                        b=float(getattr(b, "b", 1.0)),
                    )

                if "section_header" in label or "title" in label:
                    htitle = normalize_text(getattr(item, "text", "") or "")
                    if not htitle:
                        continue
                    hlevel = int(getattr(item, "level", 1) or 1)
                    while heading_stack and heading_stack[-1][0] >= hlevel:
                        heading_stack.pop()
                    heading_stack.append((hlevel, htitle))
                    current_section = " > ".join(h[1] for h in heading_stack)
                    headings.append(
                        (hlevel, htitle, current_section, page_no, EXPLICIT_STRUCTURE_CONFIDENCE)
                    )
                    _next_order(page_no)
                    continue

                if "picture" in label or "table" in label:
                    pil_img = None
                    try:
                        pil_img = item.get_image(doc)
                    except Exception:
                        pil_img = None
                    assoc_text = ""
                    if "table" in label:
                        try:
                            assoc_text = normalize_text(item.export_to_markdown(doc))
                        except Exception:
                            assoc_text = normalize_text(getattr(item, "text", "") or "")
                    else:
                        try:
                            assoc_text = normalize_text(item.caption_text(doc))
                        except Exception:
                            assoc_text = normalize_text(getattr(item, "text", "") or "")

                    if pil_img is not None:
                        buf = io.BytesIO()
                        pil_img.convert("RGB").save(buf, format="PNG")
                        png_bytes = buf.getvalue()
                        units.append(
                            ParsedUnit(
                                modality="visual_region",
                                section_path=current_section,
                                text_content=assoc_text or f"[{label} on page {page_no}]",
                                page_num=page_no,
                                reading_order=_next_order(page_no),
                                bbox=bbox_obj,
                                image_bytes=png_bytes,
                                exact_hash=compute_visual_exact_hash(png_bytes, assoc_text),
                                perceptual_hash=compute_phash(png_bytes),
                            )
                        )
                        continue

                    if assoc_text:
                        units.append(
                            ParsedUnit(
                                modality="text",
                                section_path=current_section,
                                text_content=assoc_text,
                                page_num=page_no,
                                reading_order=_next_order(page_no),
                                bbox=bbox_obj,
                                exact_hash=compute_text_exact_hash(assoc_text),
                            )
                        )
                    continue

                text_val = normalize_text(getattr(item, "text", "") or "")
                if text_val:
                    for piece in _split_paragraph_v02(text_val, self.cfg.max_text_chunk_chars):
                        units.append(
                            ParsedUnit(
                                modality="text",
                                section_path=current_section,
                                text_content=piece,
                                page_num=page_no,
                                reading_order=_next_order(page_no),
                                bbox=bbox_obj,
                                exact_hash=compute_text_exact_hash(piece),
                            )
                        )

        return stitch_cross_page_tables(units), headings

    def _supplement_scanned_ocr(
        self,
        file_path: Path,
        units: list[ParsedUnit],
        page_fingerprints: dict[str, str],
        dirty_ranges: list[tuple[int, int]] | None,
        *,
        root_section: str,
    ) -> list[ParsedUnit]:
        """Docling path: OCR a dirty scanned page that still has no readable text."""
        if self.cfg.ocr_fallback != "scanned_only" or file_path.suffix.lower() != ".pdf":
            return units
        dirty: set[int] | None = None
        if dirty_ranges is not None:
            dirty = set()
            for start, end in dirty_ranges:
                dirty.update(range(start, end + 1))
        kept: list[ParsedUnit] = []
        replaced_pages: set[int] = set()
        with fitz.open(str(file_path)) as doc:
            for unit in units:
                page_num = unit.page_num or 0
                if dirty is not None and page_num not in dirty:
                    kept.append(unit)
                    continue
                if page_num < 1 or page_num > len(doc):
                    kept.append(unit)
                    continue
                page = doc[page_num - 1]
                if not self._page_needs_region_ocr(page):
                    kept.append(unit)
                    continue
                if page_num not in replaced_pages:
                    kept.extend(
                        self._region_ocr_units(
                            page,
                            page_num=page_num,
                            section_path=unit.section_path or root_section,
                            page_fingerprint=self._page_fingerprint(page_fingerprints, page_num),
                        )
                    )
                    replaced_pages.add(page_num)
            for page_num in range(1, len(doc) + 1):
                if dirty is not None and page_num not in dirty:
                    continue
                if page_num in replaced_pages or any(unit.page_num == page_num for unit in units):
                    continue
                page = doc[page_num - 1]
                if not self._page_needs_region_ocr(page):
                    continue
                kept.extend(
                    self._region_ocr_units(
                        page,
                        page_num=page_num,
                        section_path=root_section,
                        page_fingerprint=self._page_fingerprint(page_fingerprints, page_num),
                    )
                )
        return kept

    def _parse_pdf_pymupdf_fallback(
        self,
        pdf_path: Path,
        page_ranges: list[tuple[int, int]] | None,
        *,
        root_section: str | None = None,
        page_fingerprints: dict[str, str] | None = None,
    ) -> tuple[list[ParsedUnit], list[HeadingRec]]:
        """PyMuPDF fallback: XY-Cut order, then font/number heading recovery. No generative LLM."""
        units: list[ParsedUnit] = []
        headings: list[HeadingRec] = []
        root = root_section or pdf_path.stem
        current_section = root
        heading_stack: list[tuple[int, str]] = []

        with fitz.open(str(pdf_path)) as doc:
            pages_to_scan: list[int] = []
            if page_ranges is None:
                pages_to_scan = list(range(1, len(doc) + 1))
            else:
                for start, end in page_ranges:
                    pages_to_scan.extend(range(start, min(end, len(doc)) + 1))

            zoom_idx = self.cfg.render_dpi / 72.0
            mat_idx = fitz.Matrix(zoom_idx, zoom_idx)
            prepared: list[tuple[int, object, float, float, list[dict]]] = []
            page_widgets: dict[int, list[fitz.Widget]] = {}
            all_obs: list[TextBlockObs] = []
            ocr_units_by_page: dict[int, list[ParsedUnit]] = {}

            for pno in pages_to_scan:
                page = doc[pno - 1]
                pw, ph = max(1.0, page.rect.width), max(1.0, page.rect.height)
                if self._page_needs_region_ocr(page):
                    ocr_units_by_page[pno] = self._region_ocr_units(
                        page,
                        page_num=pno,
                        section_path=current_section,
                        page_fingerprint=self._page_fingerprint(page_fingerprints, pno),
                    )
                    prepared.append((pno, page, pw, ph, []))
                    continue
                widgets = form_widgets(page)
                if widgets:
                    page_widgets[pno] = widgets
                ordered_blocks = order_form_blocks(
                    page.get_text("dict").get("blocks", []), widgets, pw, ph
                )
                segments: list[dict] = []
                prev_bottom: float | None = None
                reading_index = 0
                for blk in ordered_blocks:
                    btype = int(blk.get("type", 0))
                    if btype == 0:
                        for group in _group_styled_lines(blk, form_cells=bool(widgets)):
                            obs = _obs_from_line_group(
                                group,
                                page_num=pno,
                                reading_index=reading_index,
                                page_width=pw,
                                page_height=ph,
                                prev_bottom=prev_bottom,
                            )
                            bbox = (
                                min(float(line["bbox"][0]) for line in group),
                                min(float(line["bbox"][1]) for line in group),
                                max(float(line["bbox"][2]) for line in group),
                                max(float(line["bbox"][3]) for line in group),
                            )
                            segments.append({"kind": "text", "obs": obs, "bbox": bbox})
                            all_obs.append(obs)
                            prev_bottom = bbox[3]
                            reading_index += 1
                    else:
                        raw_bbox = tuple(blk.get("bbox") or (0.0, 0.0, pw, ph))
                        segments.append({"kind": "image", "block": blk, "bbox": raw_bbox})
                        prev_bottom = float(raw_bbox[3])
                        reading_index += 1
                prepared.append((pno, page, pw, ph, segments))

            doc_body = body_font_size(all_obs)
            doc_indent = body_indent(all_obs)
            by_page: dict[int, list[TextBlockObs]] = {}
            for obs in all_obs:
                by_page.setdefault(obs.page_num, []).append(obs)
            judgements: dict[tuple[int, int], HeadingJudgement] = {}
            for pno, obs_list in by_page.items():
                page_chars = sum(obs.char_count for obs in obs_list)
                page_body = body_font_size(obs_list) if page_chars >= 40 else doc_body
                raw = [
                    judge_heading(
                        obs,
                        body_size=doc_body,
                        page_body_size=page_body,
                        body_indent_norm=doc_indent,
                    )
                    for obs in obs_list
                ]
                judged = refine_numbering_continuity(obs_list, raw)
                for obs, judgement in zip(obs_list, judged, strict=True):
                    judgements[(pno, obs.reading_index)] = judgement

            for pno, page, pw, ph, segments in prepared:
                if pno in ocr_units_by_page:
                    units.extend(ocr_units_by_page[pno])
                    continue
                first_unit = len(units)
                emit_order = 0
                for seg in segments:
                    if seg["kind"] == "text":
                        obs = seg["obs"]
                        bx0, by0, bx1, by1 = seg["bbox"]
                        norm_bbox = BBox(
                            l=round(bx0 / pw, 4),
                            t=round(by0 / ph, 4),
                            r=round(bx1 / pw, 4),
                            b=round(by1 / ph, 4),
                        )
                        judgement = judgements.get((pno, obs.reading_index))
                        if judgement is not None and judgement.is_heading:
                            while heading_stack and heading_stack[-1][0] >= judgement.level:
                                heading_stack.pop()
                            heading_stack.append((judgement.level, obs.text))
                            current_section = " > ".join(item[1] for item in heading_stack) or root
                            headings.append(
                                (
                                    judgement.level,
                                    obs.text,
                                    current_section,
                                    pno,
                                    judgement.confidence,
                                )
                            )
                            emit_order += 1
                            continue
                        for piece in _split_paragraph_v02(obs.text, self.cfg.max_text_chunk_chars):
                            units.append(
                                ParsedUnit(
                                    modality="text",
                                    section_path=current_section,
                                    text_content=piece,
                                    page_num=pno,
                                    reading_order=emit_order,
                                    bbox=norm_bbox,
                                    exact_hash=compute_text_exact_hash(piece),
                                )
                            )
                            emit_order += 1
                    else:
                        bx0, by0, bx1, by1 = seg["bbox"]
                        clip = fitz.Rect(bx0, by0, bx1, by1)
                        if clip.width < 24 or clip.height < 24:
                            emit_order += 1
                            continue
                        pix = page.get_pixmap(matrix=mat_idx, clip=clip)
                        png_bytes = pix.tobytes("png")
                        # Caption omits page number so a shifted figure keeps the same exact_hash.
                        caption = f"Figure ({current_section})"
                        units.append(
                            ParsedUnit(
                                modality="visual_region",
                                section_path=current_section,
                                text_content=caption,
                                page_num=pno,
                                reading_order=emit_order,
                                bbox=BBox(
                                    l=round(bx0 / pw, 4),
                                    t=round(by0 / ph, 4),
                                    r=round(bx1 / pw, 4),
                                    b=round(by1 / ph, 4),
                                ),
                                image_bytes=png_bytes,
                                exact_hash=compute_visual_exact_hash(png_bytes, caption),
                                perceptual_hash=compute_phash(png_bytes),
                            )
                        )
                        emit_order += 1

                if (
                    not any(unit.page_num == pno and unit.modality == "visual_region" for unit in units)
                    and len(page.get_drawings()) >= 6
                ):
                    pix = page.get_pixmap(matrix=mat_idx)
                    png_bytes = pix.tobytes("png")
                    caption = normalize_text(page.get_text("text"))[:240] or f"Diagram ({current_section})"
                    units.append(
                        ParsedUnit(
                            modality="visual_region",
                            section_path=current_section,
                            text_content=caption,
                            page_num=pno,
                            reading_order=emit_order,
                            bbox=BBox(l=0.0, t=0.0, r=1.0, b=1.0),
                            image_bytes=png_bytes,
                            exact_hash=compute_visual_exact_hash(png_bytes, caption),
                            perceptual_hash=compute_phash(png_bytes),
                        )
                    )

                if pno in page_widgets:
                    add_form_locations(units[first_unit:], page_widgets[pno], page)

        return units, headings

    def parse_file(
        self,
        file_path: Path,
        *,
        title: str | None = None,
        prev_page_fingerprints: dict[str, str] | None = None,
        prev_active_chunks: list[ChunkRecord] | None = None,
    ) -> ParseResult:
        ext = file_path.suffix.lstrip(".").lower() or "txt"
        root_section = (title or "").strip() or file_path.stem

        if ext in {"md", "markdown", "txt"}:
            return self.parse_text(
                file_path.read_text(encoding="utf-8", errors="ignore"),
                title=root_section,
                source_format=ext,
            )

        if ext in {"png", "jpg", "jpeg", "webp", "bmp"}:
            with Image.open(file_path) as img:
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="PNG")
                png_bytes = buf.getvalue()
            caption = root_section
            unit = ParsedUnit(
                modality="visual_region",
                section_path=caption,
                text_content=caption,
                page_num=1,
                bbox=BBox(l=0.0, t=0.0, r=1.0, b=1.0),
                image_bytes=png_bytes,
                exact_hash=compute_visual_exact_hash(png_bytes, caption),
                perceptual_hash=compute_phash(png_bytes),
            )
            toc = _build_toc_tree_from_headings([(1, caption, caption, 1)], [unit])
            return ParseResult(
                units=[unit],
                toc_tree=toc,
                page_fingerprints={"1": unit.exact_hash},
                pages_total=1,
                pages_skipped=0,
                source_format=ext,
                parser_used="image-direct",
            )

        page_fps: dict[str, str] = {}
        if ext == "pdf":
            # Installed Docling and the PyMuPDF fallback keep the historical
            # `docling:{dpi}` signature. The sidecar hash is separate so a
            # fallback page is not reused as a sidecar page.
            fingerprint_name = self.name
            if not is_docling_installed() and docling_serve_url():
                fingerprint_name = SIDECAR_FINGERPRINT_NAME
            page_fps = self._pdf_fingerprints(file_path, fingerprint_name)
        return self._parse_fingerprinted_document(
            file_path, ext, root_section, page_fps, prev_page_fingerprints, prev_active_chunks
        )

    def _pdf_fingerprints(self, file_path: Path, parser_name: str) -> dict[str, str]:
        ocr_signature = ""
        if self.cfg.ocr_fallback == "scanned_only":
            provider = self._resolve_ocr_provider()
            if provider.available:
                ocr_signature = f"{self.cfg.ocr_provider}:{provider.model_signature}"
        return compute_pdf_page_fingerprints(
            file_path,
            parser_signature=f"{parser_name}:{self.cfg.render_dpi}",
            scanned_ocr_signature=ocr_signature,
        )

    def _parse_fingerprinted_document(
        self,
        file_path: Path,
        ext: str,
        root_section: str,
        page_fps: dict[str, str],
        prev_page_fingerprints: dict[str, str] | None = None,
        prev_active_chunks: list[ChunkRecord] | None = None,
        allow_sidecar: bool = True,
    ) -> ParseResult:
        pages_total = len(page_fps) if ext == "pdf" else 1
        dirty_ranges: list[tuple[int, int]] | None = None
        reused_map: dict[int, int] = {}
        if ext == "pdf" and self.cfg.enable_page_skip and prev_page_fingerprints:
            dirty_ranges, reused_map, _preserved = compute_page_reuse_plan(
                page_fps, prev_page_fingerprints
            )

        # Invalidate any skipped page whose previous manifest belonged to a broken cross-page table
        invalidated_old_pages: set[int] = set()
        if prev_page_fingerprints and reused_map:
            old_to_new = {old_p: new_p for new_p, old_p in reused_map.items()}
            extra_dirty: set[int] = set()
            for new_p, old_p in list(reused_map.items()):
                pm = parse_page_manifest(prev_page_fingerprints.get(str(old_p), ""))
                stitched_group = pm.get("stitched_pages") or []
                if len(stitched_group) > 1:
                    # Group is intact ONLY if all pages in stitched_group are reused consecutively
                    mapped_group = [old_to_new.get(p) for p in stitched_group]
                    if any(mp is None for mp in mapped_group) or any(
                        mapped_group[i + 1] != mapped_group[i] + 1  # type: ignore[operator]
                        for i in range(len(mapped_group) - 1)
                    ):
                        invalidated_old_pages.add(old_p)
                        extra_dirty.add(new_p)
            if extra_dirty:
                for p in extra_dirty:
                    reused_map.pop(p, None)
                all_dirty: set[int] = set(extra_dirty)
                for s, e in dirty_ranges or []:
                    all_dirty.update(range(s, e + 1))
                sorted_d = sorted(all_dirty)
                dirty_ranges = []
                if sorted_d:
                    rs = rp = sorted_d[0]
                    for dp in sorted_d[1:]:
                        if dp == rp + 1:
                            rp = dp
                        else:
                            dirty_ranges.append((rs, rp))
                            rs = rp = dp
                    dirty_ranges.append((rs, rp))

        from deltarag.parsers.page_cost import cost_policy, page_decision

        page_plan = {}
        if (
            ext == "pdf"
            and self.cfg.enable_page_skip
            and prev_page_fingerprints
            and (costs := cost_policy.get())
        ):
            page_plan = page_decision(pages_total, reused_map, costs)
            if page_plan["strategy"] == "full_parse":
                reused_map = {}
                dirty_ranges = None
                prev_page_fingerprints = None
                invalidated_old_pages.clear()

        carried_units = self._units_from_prev_chunks(
            order_reusable_chunks(prev_active_chunks, reused_map, prev_page_fingerprints),
            reused_map,
            invalidated_old_pages,
        )
        use_docling = is_docling_installed()
        serve_url = "" if use_docling else docling_serve_url()

        new_units: list[ParsedUnit] = []
        dirty_headings: list[HeadingRec] = []

        if dirty_ranges == [] and reused_map:
            parser_used = "tier0-full-skip"
        elif use_docling:
            new_units, dirty_headings = self._parse_with_docling_sdk(
                file_path, dirty_ranges, root_section=root_section
            )
            if ext == "pdf":
                new_units = self._supplement_scanned_ocr(
                    file_path,
                    new_units,
                    page_fps,
                    dirty_ranges,
                    root_section=root_section,
                )
            parser_used = "docling"
        elif serve_url and allow_sidecar:
            try:
                new_units, dirty_headings = parse_with_docling_serve(
                    file_path, dirty_ranges, root_section=root_section, cfg=self.cfg
                )
            except DoclingServeError as exc:
                if ext != "pdf":
                    raise RuntimeError(
                        f"Parsing '.{ext}' requires Docling. Install with: uv sync --extra docling. "
                        f"Sidecar request failed: {exc}"
                    ) from exc
                # Drop the sidecar reuse plan. Replanning with `docling:{dpi}`
                # keeps fallback pages from being cached or mixed as sidecar pages.
                return self._parse_fingerprinted_document(
                    file_path,
                    ext,
                    root_section,
                    self._pdf_fingerprints(file_path, self.name),
                    prev_page_fingerprints,
                    prev_active_chunks,
                    allow_sidecar=False,
                )
            else:
                if ext == "pdf":
                    new_units = self._supplement_scanned_ocr(
                        file_path,
                        new_units,
                        page_fps,
                        dirty_ranges,
                        root_section=root_section,
                    )
                parser_used = "docling-serve"
        elif ext == "pdf":
            new_units, dirty_headings = self._parse_pdf_pymupdf_fallback(
                file_path,
                dirty_ranges,
                root_section=root_section,
                page_fingerprints=page_fps,
            )
            parser_used = "pymupdf-xycut-fallback"
        else:
            raise RuntimeError(
                f"Parsing '.{ext}' requires `docling`. Install with: uv sync --extra docling"
            )

        # Replay per-page headings in page order 1..N so skipped pages preserve TOC & propagate heading stack!
        headings_by_new_page: dict[int, list[tuple[int, str, float]]] = {}
        for raw in dirty_headings:
            level, title, _section, page_num, confidence = _unpack_heading(raw)
            headings_by_new_page.setdefault(page_num or 1, []).append((level, title, confidence))

        if prev_page_fingerprints and reused_map:
            for new_p, old_p in reused_map.items():
                pm = parse_page_manifest(prev_page_fingerprints.get(str(old_p), ""))
                cached_h = pm.get("headings") or []
                if not cached_h:
                    continue
                restored: list[tuple[int, str, float]] = []
                for item in cached_h:
                    if not isinstance(item, (list, tuple)) or len(item) < 2:
                        continue
                    confidence = EXPLICIT_STRUCTURE_CONFIDENCE
                    if len(item) >= 3:
                        try:
                            confidence = max(0.0, min(1.0, float(item[2])))
                        except (TypeError, ValueError):
                            confidence = EXPLICIT_STRUCTURE_CONFIDENCE
                    restored.append((int(item[0]), str(item[1]), confidence))
                if restored:
                    headings_by_new_page[new_p] = restored

        if (
            prev_page_fingerprints
            and reused_map
            and requires_full_parse(
                prev_page_fingerprints,
                reused_map,
                headings_by_new_page,
                pages_total,
                carried_units,
                new_units,
                root_section,
            )
        ):
            # Only the parse plan was invalidated. The current PDF's fingerprints are unchanged.
            return self._parse_fingerprinted_document(
                file_path, ext, root_section, page_fps, allow_sidecar=allow_sidecar
            )

        # Reconstruct authoritative heading stack across all pages & update units' section_path cleanly
        heading_stack: list[tuple[int, str]] = []
        all_headings: list[HeadingRec] = []
        page_entry_section: dict[int, str] = {}
        cur_sec = root_section

        for pno in range(1, pages_total + 1):
            page_entry_section[pno] = cur_sec
            for lvl, htitle, confidence in headings_by_new_page.get(pno, []):
                while heading_stack and heading_stack[-1][0] >= lvl:
                    heading_stack.pop()
                heading_stack.append((lvl, htitle))
                cur_sec = " > ".join(h[1] for h in heading_stack)
                all_headings.append((lvl, htitle, cur_sec, pno, confidence))

        # Propagate upstream heading changes to skipped/dirty pages that have no local heading of their own
        all_units = carried_units + new_units
        for u in all_units:
            pno = u.page_num or 1
            # Root-scoped units on a page with headings precede its first local heading.
            # Inherit the entry section, never the last heading on the page.
            if pno not in headings_by_new_page or not u.section_path or u.section_path == root_section:
                u.section_path = page_entry_section.get(pno, root_section)

        all_units.sort(key=lambda u: (u.page_num or 0, u.reading_order))
        all_units = stitch_cross_page_tables(all_units)

        # Persist headings + stitched page groups into page_fingerprints for future incremental runs
        stitched_by_page: dict[int, list[int]] = {}
        # Carry forward intact stitched_pages provenance from skipped pages (remapped to new page nums)
        if prev_page_fingerprints and reused_map:
            old_to_new_final = {old_p: new_p for new_p, old_p in reused_map.items()}
            for new_p, old_p in reused_map.items():
                pm = parse_page_manifest(prev_page_fingerprints.get(str(old_p), ""))
                prev_group = pm.get("stitched_pages") or []
                if len(prev_group) > 1:
                    remapped = [old_to_new_final.get(p) for p in prev_group]
                    if all(mp is not None for mp in remapped):
                        stitched_by_page[new_p] = [int(mp) for mp in remapped if mp is not None]
        for u in all_units:
            if len(u.stitched_from_pages) > 1:
                for sp_num in u.stitched_from_pages:
                    stitched_by_page[sp_num] = list(u.stitched_from_pages)

        for pno in range(1, pages_total + 1):
            pstr = str(pno)
            if pstr in page_fps:
                manifest = parse_page_manifest(page_fps[pstr])
                manifest["headings"] = [
                    [lvl, ht, round(conf, 4)] for lvl, ht, conf in headings_by_new_page.get(pno, [])
                ]
                manifest["stitched_pages"] = stitched_by_page.get(pno, [])
                page_fps[pstr] = json.dumps(manifest, ensure_ascii=False)

        if not all_headings and all_units:
            seen: set[str] = set()
            for u in all_units:
                if u.section_path and u.section_path not in seen:
                    seen.add(u.section_path)
                    all_headings.append(
                        (
                            1,
                            u.section_path.split(" > ")[-1],
                            u.section_path,
                            u.page_num,
                            SYNTHETIC_STRUCTURE_CONFIDENCE,
                        )
                    )

        toc_tree = _build_toc_tree_from_headings(all_headings, all_units)
        return ParseResult(
            units=all_units,
            toc_tree=toc_tree,
            page_fingerprints=page_fps,
            pages_total=pages_total,
            pages_skipped=len(reused_map),
            page_plan=page_plan,
            source_format=ext,
            parser_used=parser_used,
        )
