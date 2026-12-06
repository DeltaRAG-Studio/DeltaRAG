"""Local ONNX cross-encoder for offline text retrieval comparisons."""

import numpy as np

from deltarag.providers.base import BaseReranker, ModalInput, RankedItem


class MiniLMCrossEncoder(BaseReranker):
    provider_name = "local-onnx"
    model_name = "ms-marco-MiniLM-L6-v2"
    supports_vision = False

    def __init__(self, model_path, tokenizer_path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.enable_truncation(512)
        self.tokenizer.enable_padding()
        self.input_names = {value.name for value in self.session.get_inputs()}

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        encoded = self.tokenizer.encode_batch(
            [(query.text, document.text) for document in documents]
        )
        inputs = {
            name: np.array([getattr(item, attribute) for item in encoded], dtype=np.int64)
            for name, attribute in (
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
            if name in self.input_names
        }
        logits = self.session.run(None, inputs)[0].reshape(-1)
        scores = 1 / (1 + np.exp(-np.clip(logits, -80, 80)))
        order = np.argsort(-scores, kind="stable")[:top_n]
        return [RankedItem(index=int(index), score=float(scores[index])) for index in order]
