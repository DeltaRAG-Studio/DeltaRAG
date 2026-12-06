"""Adapt real MinerU pipeline output to DeltaRAG's shared PDF replay for evaluation."""

from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from deltarag.engine.hasher import (
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
    normalize_text,
)
from deltarag.models import BBox, ParsedUnit
from deltarag.parsers.docling_parser import DoclingParser, HeadingRec, _split_paragraph_v02
from deltarag.parsers.heading_infer import EXPLICIT_STRUCTURE_CONFIDENCE


class MinerUEvaluationParser(DoclingParser):
    """Use native MinerU page ranges and content_list, with no Docling inference."""

    name = "mineru-pipeline-evaluation"

    def _parse_with_docling_sdk(
        self,
        file_path: Path,
        page_ranges: list[tuple[int, int]] | None,
        *,
        root_section: str | None = None,
    ) -> tuple[list[ParsedUnit], list[HeadingRec]]:
        from mineru.cli.common import do_parse

        units = []
        headings = []
        stack: list[tuple[int, str]] = []
        section = root_section or file_path.stem
        data = file_path.read_bytes()
        for first, last in page_ranges or [(1, None)]:
            with TemporaryDirectory(prefix="deltarag-mineru-") as output:
                do_parse(
                    output,
                    ["document"],
                    [data],
                    ["en"],
                    backend="pipeline",
                    parse_method="txt",
                    start_page_id=first - 1,
                    end_page_id=None if last is None else last - 1,
                    f_draw_layout_bbox=False,
                    f_draw_span_bbox=False,
                    f_dump_md=False,
                    f_dump_model_output=False,
                    f_dump_orig_pdf=False,
                )
                root = Path(output) / "document" / "txt"
                content = json.loads((root / "document_content_list.json").read_text())
                middle = json.loads((root / "document_middle.json").read_text())
                if last is not None and len(middle["pdf_info"]) != last - first + 1:
                    raise RuntimeError(
                        f"MinerU returned the wrong number of pages for {first}-{last}"
                    )
                for index, block in enumerate(content):
                    kind = block["type"]
                    if kind == "discarded":
                        continue
                    page = int(block["page_idx"]) + first
                    if last is not None and not first <= page <= last:
                        raise RuntimeError(f"Out-of-range MinerU locator: {page}")
                    text = normalize_text(block.get("text") or "")
                    level = block.get("text_level")
                    if level and text:
                        while stack and stack[-1][0] >= level:
                            stack.pop()
                        stack.append((level, text))
                        section = " > ".join(title for _, title in stack)
                        headings.append((level, text, section, page, EXPLICIT_STRUCTURE_CONFIDENCE))
                        continue
                    box = (
                        BBox(
                            **dict(
                                zip(
                                    ("l", "t", "r", "b"),
                                    (coordinate / 1000 for coordinate in block["bbox"]),
                                    strict=True,
                                )
                            )
                        )
                        if block.get("bbox")
                        else None
                    )
                    if kind in {"image", "table"}:
                        text = normalize_text(
                            "\n".join(
                                [
                                    *block.get(f"{kind}_caption", []),
                                    block.get("table_body", ""),
                                    *block.get(f"{kind}_footnote", []),
                                ]
                            )
                        )
                    asset = root / (block.get("img_path") or "")
                    if asset.is_file():
                        with Image.open(asset) as image:
                            encoded = io.BytesIO()
                            image.convert("RGB").save(encoded, format="PNG")
                        png = encoded.getvalue()
                        units.append(
                            ParsedUnit(
                                modality="visual_region",
                                section_path=section,
                                page_num=page,
                                reading_order=index,
                                bbox=box,
                                text_content=text or f"[{kind}]",
                                image_bytes=png,
                                exact_hash=compute_visual_exact_hash(png, text),
                                perceptual_hash=compute_phash(png),
                            )
                        )
                    elif text:
                        for piece in _split_paragraph_v02(text, self.cfg.max_text_chunk_chars):
                            units.append(
                                ParsedUnit(
                                    modality="text",
                                    section_path=section,
                                    page_num=page,
                                    reading_order=index,
                                    bbox=box,
                                    text_content=piece,
                                    exact_hash=compute_text_exact_hash(piece),
                                )
                            )
        return units, headings
