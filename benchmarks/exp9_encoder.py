"""A real embedding backend for the Exp 9 arms.

Every earlier DeltaRAG report priced or timed *mock* vectors, which cannot answer a question
about retrieval quality. The Exp 9 arms therefore run a public open model — `BAAI/bge-m3` — on
the local device, so the experiment is reproducible without an API key and the cost discussion
stays separate from the quality discussion.

Two entry points:

* ``encode`` — CLS pooling plus L2 normalisation, the pooling the model card specifies.
* ``encode_with_spans`` — token-level output with character offsets, which late chunking needs
  to pool one section's token states separately per chunk.

Vectors are float32. Half precision is deliberately avoided: the ColQwen2 run showed float16 on
Metal can produce non-finite values, and a silent NaN here would corrupt every arm at once.
"""

from __future__ import annotations

import numpy as np

MODEL = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


def _torch():
    import torch

    return torch


def pick_device() -> str:
    torch = _torch()
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


class Encoder:
    """Deterministic, normalised text embeddings from one frozen model revision."""

    def __init__(self, device: str | None = None, max_length: int = 512) -> None:
        from huggingface_hub import snapshot_download
        from transformers import AutoModel, AutoTokenizer

        self.torch = _torch()
        self.device = device or pick_device()
        self.max_length = max_length
        path = snapshot_download(MODEL, revision=REVISION,
                                 allow_patterns=["*.json", "*.txt", "*.safetensors"])
        # Fast tokenizer: the slow sentencepiece one returns zero character offsets, which
        # silently collapses late chunking onto whole-section pooling.
        self.tokenizer = AutoTokenizer.from_pretrained(path, use_fast=True)
        self.model = AutoModel.from_pretrained(path).eval().to(self.device)
        for parameter in self.model.parameters():
            parameter.requires_grad_(False)

    def _move(self, batch: dict) -> dict:
        return {name: tensor.to(self.device) for name, tensor in batch.items()}

    def encode(self, texts: list[str], batch_size: int = 8) -> np.ndarray:
        torch = self.torch
        out = np.empty((len(texts), self.model.config.hidden_size), dtype=np.float32)
        with torch.inference_mode():
            for start in range(0, len(texts), batch_size):
                batch = self.tokenizer(texts[start:start + batch_size], padding=True,
                                       truncation=True, max_length=self.max_length,
                                       return_tensors="pt")
                hidden = self.model(**self._move(batch)).last_hidden_state[:, 0]
                hidden = torch.nn.functional.normalize(hidden.float(), dim=-1)
                if not torch.isfinite(hidden).all():
                    raise RuntimeError("non-finite embedding produced")
                out[start:start + len(hidden)] = hidden.cpu().numpy()
        return out

    def encode_mean(self, texts: list[str], batch_size: int = 8,
                    max_length: int = 512) -> np.ndarray:
        """Mean-pool token states, the pooling that late chunking's document side uses.

        Late chunking pools token states, so its queries must be pooled the same way; comparing a
        CLS query against mean-pooled documents mixes two spaces.
        """
        torch = self.torch
        out = np.zeros((len(texts), self.model.config.hidden_size), dtype=np.float32)
        with torch.inference_mode():
            for start in range(0, len(texts), batch_size):
                chunk = texts[start:start + batch_size]
                batch = self.tokenizer(chunk, padding=True, truncation=True,
                                       max_length=max_length, return_tensors="pt")
                mask = batch["attention_mask"].to(self.device).unsqueeze(-1).float()
                hidden = self.model(**self._move(batch)).last_hidden_state.float()
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1e-6)
                pooled = torch.nn.functional.normalize(pooled, dim=-1)
                out[start:start + len(pooled)] = pooled.cpu().numpy()
        return out

    def would_truncate(self, text: str, max_length: int = 2048) -> bool:
        """Whether a section is longer than the window late chunking can pool over."""
        return len(self.tokenizer(text, truncation=False)["input_ids"]) > max_length

    def encode_with_spans(self, text: str, spans: list[tuple[int, int]],
                          max_length: int = 2048) -> np.ndarray:
        """Pool one section's token states into one vector per character span.

        Late chunking needs the surrounding tokens but a per-chunk vector, which is exactly what
        this returns: mean of the token states whose offsets fall inside each span, normalised.
        """
        torch = self.torch
        batch = self.tokenizer(text, truncation=True, max_length=max_length,
                               return_offsets_mapping=True, return_tensors="pt")
        offsets = batch.pop("offset_mapping")[0].tolist()
        if not any(stop > 0 for _, stop in offsets):
            raise RuntimeError("tokenizer returned no character offsets; late chunking needs a "
                               "fast tokenizer")
        with torch.inference_mode():
            hidden = self.model(**self._move(batch)).last_hidden_state[0].float()
        out = np.zeros((len(spans), hidden.shape[-1]), dtype=np.float32)
        for index, (begin, end) in enumerate(spans):
            tokens = [position for position, (start, stop) in enumerate(offsets)
                      if stop > begin and start < end]
            pooled = hidden[tokens].mean(dim=0) if tokens else hidden.mean(dim=0)
            out[index] = (pooled / pooled.norm().clamp_min(1e-12)).cpu().numpy()
        return out


def load_encoder(device: str | None = None) -> Encoder:
    return Encoder(device=device)
