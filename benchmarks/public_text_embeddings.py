"""Use a local sentence-transformer ONNX export in public retrieval benchmarks."""

from pathlib import Path

import numpy as np

from deltarag.providers.base import BaseEmbedder, ModalInput


class MiniLMEmbedder(BaseEmbedder):
    provider_name = "local-onnx"
    model_name = "all-MiniLM-L6-v2"
    dimensions = 384
    supports_vision = False

    def __init__(self, model_path: Path, tokenizer_path: Path) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.enable_truncation(256)
        self.tokenizer.enable_padding()
        self.input_names = {item.name for item in self.session.get_inputs()}

    def encode(self, texts: list[str]) -> np.ndarray:
        encoded = self.tokenizer.encode_batch(texts)
        inputs = {
            name: np.array([getattr(item, attr) for item in encoded], dtype=np.int64)
            for name, attr in (
                ("input_ids", "ids"),
                ("token_type_ids", "type_ids"),
                ("attention_mask", "attention_mask"),
            )
            if name in self.input_names
        }
        tokens = self.session.run(None, inputs)[0]
        mask = inputs["attention_mask"][..., None]
        mean = (tokens * mask).sum(1) / mask.sum(1)
        return np.asarray(
            mean / np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12), dtype=np.float32
        )

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        return self.encode([item.text for item in items]).tolist() if items else []
