import numpy as np
from sentence_transformers import SentenceTransformer, CrossEncoder
from src.modules.rag.onnx_models import OnnxEmbeddings, OnnxReranker

texts = ["Mệnh đề là gì?", "Định lí côsin trong tam giác", "Văn minh Đại Việt"]

old = SentenceTransformer("bkai-foundation-models/vietnamese-bi-encoder", device="cpu").encode(texts)
new = np.array(OnnxEmbeddings("models/bkai_onnx").embed_documents(texts))
print("Embedding, chênh lệch lớn nhất:", np.abs(old - new).max())

pairs = [[texts[0], "Mệnh đề là câu khẳng định đúng hoặc sai."], [texts[0], texts[2]]]
old = CrossEncoder("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", device="cpu").predict(pairs)
new = OnnxReranker("models/rerank_fast_onnx").predict(pairs)
print("Rerank torch:", old)
print("Rerank onnx :", new)