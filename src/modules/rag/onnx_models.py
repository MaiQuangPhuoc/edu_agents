import numpy as np
import onnxruntime as ort
from langchain_core.embeddings import Embeddings
from transformers import AutoTokenizer


class _OnnxModel:
    def __init__(self, model_dir: str, max_length: int):
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir)
        self.session = ort.InferenceSession(f"{model_dir}/model.onnx", providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        self.max_length = max_length

    def _run(self, *texts):
        enc = self.tokenizer(*texts, padding=True, truncation=True,
                             max_length=self.max_length, return_tensors="np")
        feed = {k: v.astype(np.int64) for k, v in enc.items() if k in self.input_names}
        return self.session.run(None, feed)[0], enc["attention_mask"]


class OnnxEmbeddings(_OnnxModel, Embeddings):
    def __init__(self, model_dir: str, batch_size: int = 32):
        super().__init__(model_dir, max_length=256)
        self.batch_size = batch_size

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out = []
        for i in range(0, len(texts), self.batch_size):
            batch = [t.replace("\n", " ") for t in texts[i:i + self.batch_size]]
            hidden, mask = self._run(batch)
            mask = mask[..., None].astype(np.float32)
            out.extend(((hidden * mask).sum(1) / np.clip(mask.sum(1), 1e-9, None)).tolist())
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class OnnxReranker(_OnnxModel):
    def __init__(self, model_dir: str):
        super().__init__(model_dir, max_length=512)

    def predict(self, pairs: list, batch_size: int = 32):
        scores = []
        for i in range(0, len(pairs), batch_size):
            batch = pairs[i:i + batch_size]
            logits, _ = self._run([p[0] for p in batch], [p[1] for p in batch])
            scores.extend(1 / (1 + np.exp(-logits[:, 0])))
        return np.array(scores)