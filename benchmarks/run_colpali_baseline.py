"""Evaluate ColQwen2 locally with exact ragged FP16 MaxSim page retrieval."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import platform
from collections import defaultdict
from pathlib import Path
from statistics import mean
from time import perf_counter

if __package__:
    from . import colpali_baseline_data as data
    from .research_closeout_evidence import digest, manifest, write_json
else:
    import colpali_baseline_data as data
    from research_closeout_evidence import digest, manifest, write_json

MODEL = "vidore/colqwen2-v1.0"
REVISION = "2b6ac8fb37f46a49e4841e599583d00ae8a20117"
BASE = "vidore/colqwen2-v1.0-merged"
BASE_REVISION = "8076c402380ee60b54663fbfdea2f6a9feb8ee03"
OUT = data.ROOT / "benchmarks/evidence/exp-baselines-colpali-2026-12-09"


def _torch_status() -> dict:
    if importlib.util.find_spec("torch") is None:
        return {"installed": False, "mps": False, "cuda": False}
    import torch

    return {"installed": True, "version": torch.__version__,
            "mps": torch.backends.mps.is_available(), "cuda": torch.cuda.is_available()}


def plan(model: str) -> dict:
    device = _torch_status()
    payload = {"protocol": "colqwen2-page-maxsim", "model": model, "revision": REVISION,
               "base": BASE, "base_revision": BASE_REVISION, "bbox": False, "torch": device,
               "python": platform.python_version(), "machine": platform.machine(),
               "can_execute_here": bool(device["mps"] or device["cuda"]), "executed": False,
               "account_invoice_verified": False}
    for name, path, load in (("exp3", data.EXP3, data.exp3), ("tatdqa", data.TATDQA, data.tatdqa)):
        try:
            pages, queries, hashes = load()
            data.validate(pages, queries)
            payload[name] = {"present": True, "pages": len(pages), "queries": len(queries),
                             "documents": len({image.path for image in pages.values()}),
                             "fixture_sha256": digest(path),
                             "inputs": {str(k.relative_to(data.ROOT)): v for k, v in hashes.items()}}
            if name == "tatdqa":
                payload[name].update(pages_in_multimodal_report=277, is_the_reported_full_set=True)
        except FileNotFoundError as exc:
            payload[name] = {"present": False, "error": str(exc)}
    return payload


def metrics(ranked: list[str], relevant: frozenset[str]) -> dict[str, float]:
    return {"page_recall_at_4": len(set(ranked[:4]) & relevant) / len(relevant),
            "ndcg_at_5": sum(1 / math.log2(rank + 2) for rank, page in enumerate(ranked[:5])
                             if page in relevant)
            / sum(1 / math.log2(rank + 2) for rank in range(min(5, len(relevant))))}


class Encoder:
    def __init__(self, device: str) -> None:
        import torch
        from colpali_engine.models import ColQwen2, ColQwen2Processor
        from huggingface_hub import snapshot_download

        self.torch = torch
        self.device = device
        options = {"allow_patterns": ["*.json", "*.safetensors", "*.txt"],
                   "ignore_patterns": ["1_Dense/*", "2_Normalize/*", "3_MultiVectorMask/*"]}
        base = snapshot_download(BASE, revision=BASE_REVISION, **options)
        self.processor = ColQwen2Processor.from_pretrained(base)
        self.processor.query_prefix = "Query: "
        # Eager attention overflows to all-NaN embeddings in float16 on MPS; sdpa matches the
        # float32 reference to three decimals there and is the library default.
        model, loading = ColQwen2.from_pretrained(
            base, dtype=torch.float16, attn_implementation="sdpa", output_loading_info=True,
        )
        if any("custom_text_proj" in key for key in loading["missing_keys"]):
            raise RuntimeError("The merged ColQwen2 checkpoint did not load its trained projection")
        self.model = model.eval().to(device)

    def synchronize(self) -> None:
        if self.device == "mps":
            self.torch.mps.synchronize()
        else:
            self.torch.cuda.synchronize()

    def encode(self, items: list, text: bool = False) -> list:
        process = self.processor.process_queries if text else self.processor.process_images
        batch = process(items).to(self.device)
        with self.torch.inference_mode():
            result = self.model(**batch)
        rows = [row[mask.bool()].detach().to("cpu", dtype=self.torch.float16).contiguous()
                for row, mask in zip(result, batch["attention_mask"], strict=True)]
        if not all(bool(self.torch.isfinite(row).all()) for row in rows):
            raise RuntimeError(
                f"The {self.device} encoder returned non-finite vectors; check dtype and attention backend"
            )
        return rows


def scores(query, blocks: list, torch) -> list[float]:
    result = []
    for vectors, lengths in blocks:
        products = vectors @ query.T
        positions = torch.arange(vectors.shape[1], device=vectors.device)
        products.masked_fill_(positions[None, :, None] >= lengths[:, None, None], -torch.inf)
        result.extend(products.amax(dim=1).sum(dim=1, dtype=torch.float32).tolist())
    return result


def evaluate(encoder: Encoder, pages: dict, queries: list, batch_size: int) -> dict:
    torch, device = encoder.torch, encoder.device
    ids = list(pages)
    blocks, sizes, update = [], {}, []
    started = perf_counter()
    for offset in range(0, len(ids), batch_size):
        batch = ids[offset:offset + batch_size]
        vectors = encoder.encode([pages[page].load() for page in batch])
        for page, vector in zip(batch, vectors, strict=True):
            sizes[page] = {"vectors": vector.shape[0], "dimensions": vector.shape[1],
                           "bytes": vector.numel() * vector.element_size()}
        blocks.append((torch.nn.utils.rnn.pad_sequence(vectors, batch_first=True).to(device),
                       torch.tensor([len(row) for row in vectors], device=device)))
        if offset % (batch_size * 10) == 0:
            print(f"Encoded {offset + len(batch)}/{len(ids)} pages", flush=True)
    encoder.synchronize()
    index_s = perf_counter() - started
    for index in sorted({0, len(ids) // 2, len(ids) - 1}):
        started = perf_counter()
        vector, = encoder.encode([pages[ids[index]].load()])
        encoder.synchronize()
        update.append({"page": ids[index], "wall_s": perf_counter() - started,
                       "bytes": vector.numel() * vector.element_size()})
    rows, groups, image_scores = [], defaultdict(list), {}
    for i, query in enumerate(queries):
        started = perf_counter()
        text = (scores(encoder.encode([query.text], text=True)[0].to(device), blocks, torch)
                if query.text else None)
        visual = None
        if query.image:
            if query.image not in image_scores:
                vectors, = encoder.encode([query.image.load()])
                image_scores[query.image] = scores(vectors.to(device), blocks, torch)
            visual = image_scores[query.image]
        if text is not None and visual is not None:
            fused: dict[int, float] = defaultdict(float)
            for values in (text, visual):
                order = sorted(range(len(ids)), key=lambda j: (-values[j], ids[j]))
                for rank, j in enumerate(order, 1):
                    fused[j] += 1 / (60 + rank)
            values = [fused[j] for j in range(len(ids))]
        else:
            values = text if text is not None else visual
        if values is None or not all(math.isfinite(value) for value in values):
            raise RuntimeError(f"Invalid scores for {query.id}")
        order = sorted(range(len(ids)), key=lambda j: (-values[j], ids[j]))[:5]
        ranked = [ids[j] for j in order]
        measured = metrics(ranked, query.relevant)
        rows.append({"id": query.id, "mode": query.mode, "relevant": sorted(query.relevant),
                     "ranked": ranked, "scores": [values[j] for j in order],
                     "wall_s": perf_counter() - started, **measured})
        groups[query.mode].append(measured)
        if (i + 1) % 100 == 0:
            print(f"Scored {i + 1}/{len(queries)} queries", flush=True)
    return {"query_count": len(rows), "page_count": len(ids), "index_wall_s": index_s,
            "metrics": {k: mean(row[k] for row in rows) for k in rows[0] if k in ("page_recall_at_4", "ndcg_at_5")},
            "by_mode": {mode: {k: mean(row[k] for row in subset) for k in subset[0]}
                        for mode, subset in groups.items()},
            "payload_dtype": "float16", "physical_storage": "ragged vector payload, excluding metadata",
            "kb_per_page": mean(row["bytes"] for row in sizes.values()) / 1000,
            "kib_per_page": mean(row["bytes"] for row in sizes.values()) / 1024,
            "page_storage": sizes, "single_page_reencode": update, "queries": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--execute", action="store_true")
    parser.add_argument("--model", choices=[MODEL], default=MODEL)
    parser.add_argument("--dataset", choices=["exp3", "tatdqa"], default="exp3")
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    payload = plan(args.model)
    filename = "dry-run.json" if not args.execute else f"{args.dataset}.json"
    try:
        if args.execute:
            if not payload["can_execute_here"] or not payload[args.dataset]["present"]:
                raise RuntimeError("Accelerator or frozen dataset unavailable")
            from importlib.metadata import version

            payload["packages"] = {name: version(name) for name in
                                   ("colpali-engine", "transformers", "pymupdf")}
            payload["device"] = "mps" if payload["torch"]["mps"] else "cuda"
            pages, queries, _ = getattr(data, args.dataset)()
            payload["result"] = evaluate(Encoder(payload["device"]), pages, queries, args.batch_size)
            payload["executed"] = True
    except Exception as exc:
        payload.update(error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        write_json(args.output / filename, payload)
        manifest(args.output, [Path(__file__).resolve(), Path(data.__file__), data.EXP3])
        print(json.dumps({k: v for k, v in payload.items() if k not in {"result", "exp3", "tatdqa"}},
                         ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
