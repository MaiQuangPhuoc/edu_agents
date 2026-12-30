# src/modules/rag/retrievers.py
import sys
import logging
import time
import threading

import numpy as np
from fastembed import LateInteractionTextEmbedding
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_qdrant import QdrantVectorStore, RetrievalMode, FastEmbedSparse
from qdrant_client import QdrantClient
from qdrant_client.models import Filter, FieldCondition, MatchValue, MatchAny

# from src.modules.rag.onnx_models import OnnxReranker

print("Python retrieval đang chạy:", sys.executable)
logger = logging.getLogger(__name__)
use_rerank = False
RERANKER_MODELS = {
    "fast": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
    "deep": "BAAI/bge-reranker-v2-m3",
}

# # cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 đã export sang ONNX
# FAST_RERANKER_DIR = "models/rerank_fast_onnx"
# RERANKER_MODELS = {
#     "fast": FAST_RERANKER_DIR,
#     "deep": FAST_RERANKER_DIR,  # giữ key "deep" để code gọi cũ không lỗi
# }


class VectorStoreRetriever:
    def __init__(
        self,
        url: str,
        api_key: str,
        embeddings: Embeddings,
        collection_name: str = "tools",
        tools_collection_name: str | None = None,
        top_k: int = 10,
        use_rerank: bool = use_rerank,
        # reranker_model: str = RERANKER_MODELS["fast"],
        reranker_model: str | None = None,  # không dùng, giữ để code gọi cũ không lỗi
        enable_colbert_prefilter: bool = False,
        colbert_model: str = "colbert-ir/colbertv2.0",
    ):

        self._client = QdrantClient(
            url=url,
            api_key=api_key,
            check_compatibility=False,
        )

        # Semantic search (dense only)
        self._dense_store = QdrantVectorStore(
            client=self._client,
            collection_name=collection_name,
            embedding=embeddings,
            vector_name="dense",
            retrieval_mode=RetrievalMode.DENSE,
        )

        # Text search (sparse only)
        self._sparse_store = QdrantVectorStore(
            client=self._client,
            collection_name=collection_name,
            embedding=embeddings,
            vector_name="dense",
            sparse_vector_name="sparse",
            retrieval_mode=RetrievalMode.SPARSE,
            sparse_embedding=FastEmbedSparse(model_name="Qdrant/bm25"),
        )

        # Hybrid search
        self._hybrid_store = QdrantVectorStore(
            client=self._client,
            collection_name=collection_name,
            embedding=embeddings,
            vector_name="dense",
            sparse_vector_name="sparse",
            retrieval_mode=RetrievalMode.HYBRID,
            sparse_embedding=FastEmbedSparse(model_name="Qdrant/bm25"),
        )

        # Tools store (collection riêng, dùng chung client + reranker)
        self._tools_store = None
        if tools_collection_name:
            self._tools_store = QdrantVectorStore(
                client=self._client,
                collection_name=tools_collection_name,
                embedding=embeddings,
                vector_name="dense",
                sparse_vector_name="sparse",
                retrieval_mode=RetrievalMode.HYBRID,
                sparse_embedding=FastEmbedSparse(model_name="Qdrant/bm25"),
            )

        self.top_k = top_k
        self._collection = collection_name
        self.use_rerank = use_rerank

        self.enable_colbert_prefilter = enable_colbert_prefilter
        self._colbert = LateInteractionTextEmbedding(colbert_model) if enable_colbert_prefilter else None
        self._reranker_name = reranker_model or RERANKER_MODELS["fast"]
        self._rerankers = {}
        self._reranker_lock = threading.Lock()
        self._reranker = None

    #     # Nạp reranker mặc định ngay; model khác (nếu có) nạp khi cần
    #     self._reranker_name = reranker_model
    #     self._rerankers = {}
    #     self._reranker_lock = threading.Lock()
    #     self._reranker = self._load_reranker(reranker_model)
    #     self._rerankers[reranker_model] = self._reranker

    # # ── Reranker ──────────────────────────────────────────────────────────

    # @staticmethod
    # def _load_reranker(model_dir: str) -> OnnxReranker:
    #     reranker = OnnxReranker(model_dir)
    #     print(f"Using ONNX reranker {model_dir} on cpu")
    #     return reranker

    # def _get_reranker(self, mode: str | None = None):
    #     model_name = self._reranker_name if mode is None else RERANKER_MODELS.get(mode)
    #     if model_name is None:
    #         raise ValueError(f"Chế độ rerank không hợp lệ: {mode}")
    #     reranker = self._rerankers.get(model_name)
    #     if reranker is not None:
    #         return reranker, model_name
    #     with self._reranker_lock:
    #         reranker = self._rerankers.get(model_name)
    #         if reranker is None:
    #             reranker = self._load_reranker(model_name)
    #             self._rerankers[model_name] = reranker
    #     return reranker, model_name

    # ── Tìm kiếm ──────────────────────────────────────────────────────────

    @staticmethod
    def _load_reranker(model_name: str):
        import torch
        from sentence_transformers import CrossEncoder
        device = "cuda" if torch.cuda.is_available() else "cpu"
        try:
            reranker = CrossEncoder(model_name, device=device)
            if device == "cuda":
                reranker.model.half()
        except Exception as error:
            print(f"[reranker] {device} lỗi ({type(error).__name__}: {str(error)[:100]}) -> dùng CPU")
            if device == "cuda":
                torch.cuda.empty_cache()
            reranker = CrossEncoder(model_name, device="cpu")
            device = "cpu"
        print(f"Using reranker {model_name} on {device}")
        return reranker

    def _get_reranker(self, mode: str | None = None):
        model_name = self._reranker_name if mode is None else RERANKER_MODELS.get(mode)
        if model_name is None:
            raise ValueError(f"Chế độ rerank không hợp lệ: {mode}")
        reranker = self._rerankers.get(model_name)
        if reranker is not None:
            return reranker, model_name
        with self._reranker_lock:
            reranker = self._rerankers.get(model_name)
            if reranker is None:
                reranker = self._load_reranker(model_name)
                self._rerankers[model_name] = reranker
        return reranker, model_name

    def filter_by_subject(self, docs: list, subject: str) -> list:
        """Chỉ giữ chunk có metadata['subject'] == subject."""
        return [d for d in docs if d.metadata.get("subject") == subject]

    def semantic_search(self, query: str, subject: str | None = None, use_filter: bool = True) -> list[Document]:
        fetch_k = self.top_k * 5 if (use_filter and subject) else self.top_k
        results = self._dense_store.similarity_search(query, k=fetch_k)
        if use_filter and subject:
            results = self.filter_by_subject(results, subject)[: self.top_k]
        print(f" ========== semantic search : {len(results)} ========== ")
        return results

    def text_search(self, query: str, subject: str | None = None, use_filter: bool = True) -> list[Document]:
        fetch_k = self.top_k * 5 if (use_filter and subject) else self.top_k
        results = self._sparse_store.similarity_search(query, k=fetch_k)
        if use_filter and subject:
            results = self.filter_by_subject(results, subject)[: self.top_k]
        print(f" ========== Text search : {len(results)} ========== ")
        return results

    def hybrid_search(self, query: str, subject: str | None = None, use_filter: bool = True) -> list[Document]:
        fetch_k = self.top_k * 5 if (use_filter and subject) else self.top_k
        results = self._hybrid_store.similarity_search(query, k=fetch_k)
        if use_filter and subject:
            results = self.filter_by_subject(results, subject)[: self.top_k]
        print(f" ========== hibird search : {len(results)} ========== ")
        return results

    def hybrid_search_qa(
        self, query: str, k: int | None = None, subject: str | None = None, use_filter: bool = True
    ) -> list[Document]:
        base_k = k or self.top_k
        fetch_k = base_k * 5 if (use_filter and subject) else base_k
        results = self._hybrid_store.similarity_search(query, k=fetch_k)
        if use_filter and subject:
            results = self.filter_by_subject(results, subject)[:base_k]
        print(f" ========== hibird search : {len(results)} ========== ")
        return results

    def hybrid_search_tools(self, query: str, k: int | None = None) -> list[Document]:
        """Tìm kiếm trong collection tools (hybrid semantic + BM25)."""
        if self._tools_store is None:
            raise ValueError("tools_collection_name chưa được cấu hình khi khởi tạo retriever")
        results = self._tools_store.similarity_search(query, k=k or self.top_k)
        print(f" ========== tools search : {len(results)} ========== ")
        return results

    def search_sgk(self, query: str, subject: str, chapter_id: str | None = None, k: int | None = None,
                   sub_type: str | None = None) -> list[Document]:
        """Tìm lai trong SGK; lọc subject/chapter_id ngay trên Qdrant, loại chunk giáo án."""
        must = [FieldCondition(key="metadata.subject", match=MatchValue(value=subject))]
        if chapter_id:
            must.append(FieldCondition(key="metadata.chapter_id", match=MatchValue(value=chapter_id)))
        if sub_type:
            must.append(FieldCondition(key="metadata.sub_type", match=MatchValue(value=sub_type)))
        flt = Filter(must=must, must_not=[
            FieldCondition(key="metadata.document_type", match=MatchValue(value="lesson_plan"))])
        try:    # lấy kèm điểm của bước truy xuất (hybrid) để xem
            pairs = self._hybrid_store.similarity_search_with_score(query, k=k or self.top_k, filter=flt)
            results = []
            for doc, score in pairs:
                doc.metadata["retrieve_score"] = float(score)
                results.append(doc)
        except Exception as e:
            print(f"[search_sgk] không lấy được điểm retrieve ({type(e).__name__}), dùng similarity_search")
            results = self._hybrid_store.similarity_search(query, k=k or self.top_k, filter=flt)
        print(f" ========== search_sgk ({subject}, chương {chapter_id}, sub_type={sub_type}) : {len(results)} ========== ")
        return results

    def lesson_plan_search(self, subject: str, chapter_id: str | None = None, limit: int = 2,
                           section_types: tuple = ("key_knowledge", "time_plan")) -> list[Document]:
        """Lấy chunk giáo án theo metadata (không embedding): mặc định 2 chunk key_knowledge + time_plan của chương."""
        must = [
            FieldCondition(key="metadata.document_type", match=MatchValue(value="lesson_plan")),
            FieldCondition(key="metadata.section_types", match=MatchAny(any=list(section_types))),
            FieldCondition(key="metadata.subject", match=MatchValue(value=subject)),
        ]
        if chapter_id:
            must.append(FieldCondition(key="metadata.chapter_id", match=MatchValue(value=chapter_id)))
        points, _ = self._client.scroll(
            collection_name=self._collection, scroll_filter=Filter(must=must),
            limit=limit, with_payload=True, with_vectors=False,
        )
        docs = [Document(page_content=p.payload.get("page_content", ""), metadata=p.payload.get("metadata", {}))
                for p in points]
        return sorted(docs, key=lambda d: d.metadata.get("chunk_index", 0))

    def lesson_plan_lessons(self, subject: str, chapter_id: str, limit: int = 80) -> dict:
        """Chunk giáo án chi tiết của từng bài trong chương: {lesson_title: [Document, ...]} (không embedding)."""
        docs = self.lesson_plan_search(subject, chapter_id, limit=limit, section_types=(
            "lesson_info", "objectives", "must_know", "must_understand", "activity", "assessment"))
        out = {}
        for d in docs:
            title = d.metadata.get("lesson_title")
            if title:
                out.setdefault(title, []).append(d)
        return out

    # ── Rerank ────────────────────────────────────────────────────────────

    def colbert_prefilter(self, query: str, docs: list[Document], keep_top: int = 10) -> list[Document]:
        """[THỬ NGHIỆM] Lọc bớt docs bằng ColBERT (fastembed, ONNX) trước khi rerank."""
        if not self._colbert or not docs:
            return docs
        query_emb = list(self._colbert.query_embed(query))[0]
        doc_embs = list(self._colbert.embed([d.page_content for d in docs]))
        scores = [float(np.sum(np.max(np.matmul(query_emb, de.T), axis=1))) for de in doc_embs]
        ranked = sorted(zip(scores, docs), key=lambda x: x[0], reverse=True)
        return [d for _, d in ranked[:keep_top]]

    # def rerank(
    #     self,
    #     query: str,
    #     docs: list,
    #     top_k: int = 3,
    #     batch_size: int = 32,
    #     mode: str | None = None,
    # ) -> list[Document]:
    #     if not docs:
    #         return []
    #######
    #     if self.enable_colbert_prefilter:
    #         before_count = len(docs)
    #         start = time.perf_counter()
    #         docs = self.colbert_prefilter(query, docs, keep_top=max(top_k * 3, 10))
    #         elapsed = time.perf_counter() - start
    #         print(f" ========== ColBERT prefilter: {before_count} -> {len(docs)} docs -> {elapsed:.0f}s ========== ")

    #     start = time.perf_counter()
    #     pairs = [[query, doc.page_content] for doc in docs]
    #     reranker, model_name = self._get_reranker(mode)
    #     scores = reranker.predict(pairs, batch_size=batch_size)
    #     elapsed = time.perf_counter() - start

    #     ranked = sorted(zip(scores, docs), key=lambda x: x[0], reverse=True)

    #     print(
    #         f" ========== Rerank mode={mode or 'default'} model={model_name} "
    #         f"-> {elapsed:.1f}s: {[round(float(s), 4) for s, _ in ranked]} ========== "
    #     )

    #     top_docs = []
    #     for score, doc in ranked[:top_k]:
    #         doc.metadata["rerank_score"] = float(score)
    #         top_docs.append(doc)
    #     return top_docs

    # def rerank_batch(
    #     self,
    #     queries: list[str],
    #     docs_list: list[list[Document]],
    #     top_k: int = 3,
    #     batch_size: int = 32,
    #     mode: str | None = None,
    # ) -> list[list[Document]]:
    #     """Rerank nhiều query trong 1 lần gọi predict().

    #     queries: list query text.
    #     docs_list: song song với queries, mỗi phần tử là list docs ứng viên của query đó.
    #     Trả về: list song song, mỗi phần tử là top_k docs đã rerank.
    #     """
    #     all_pairs = []
    #     pair_owner = []  # (query_index, doc) song song với all_pairs

    #     for qi, (query, docs) in enumerate(zip(queries, docs_list)):
    #         for doc in docs:
    #             all_pairs.append([query, doc.page_content])
    #             pair_owner.append((qi, doc))

    #     if not all_pairs:
    #         return [[] for _ in queries]

    #     start = time.perf_counter()
    #     reranker, model_name = self._get_reranker(mode)
    #     scores = reranker.predict(all_pairs, batch_size=batch_size)
    #     elapsed = time.perf_counter() - start
    #     print(
    #         f" ========== Rerank batch mode={mode or 'default'} model={model_name}: "
    #         f"{len(all_pairs)} pairs ({len(queries)} query) -> {elapsed:.1f}s ========== "
    #     )

    #     scored_by_query: list[list[tuple[float, Document]]] = [[] for _ in queries]
    #     for score, (qi, doc) in zip(scores, pair_owner):
    #         scored_by_query[qi].append((score, doc))

    #     results = []
    #     for scored in scored_by_query:
    #         ranked = sorted(scored, key=lambda x: x[0], reverse=True)
    #         top_docs = []
    #         for score, doc in ranked[:top_k]:
    #             doc.metadata["rerank_score"] = float(score)
    #             top_docs.append(doc)
    #         results.append(top_docs)
    #     return results

    def rerank(self, query: str, docs: list, top_k: int = 3, batch_size: int = 32,
               mode: str | None = None) -> list[Document]:
        if not self.use_rerank:
            top_docs = docs[:5]
            for doc in top_docs:
                doc.metadata["rerank_score"] = 1.0
            return top_docs
        if not docs:
            return []
        pairs = [[query, doc.page_content] for doc in docs]
        reranker, model_name = self._get_reranker(mode)
        try:
            scores = reranker.predict(pairs, batch_size=batch_size)
        except RuntimeError as error:
            if "out of memory" not in str(error).lower():
                raise
            import torch
            from sentence_transformers import CrossEncoder
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            reranker = CrossEncoder(model_name, device="cpu")
            with self._reranker_lock:
                self._rerankers[model_name] = reranker
            scores = reranker.predict(pairs, batch_size=8)
        ranked = sorted(zip(scores, docs), key=lambda item: item[0], reverse=True)
        top_docs = []
        for score, doc in ranked[:top_k]:
            doc.metadata["rerank_score"] = float(score)
            top_docs.append(doc)
        return top_docs

    def rerank_batch(self, queries: list[str], docs_list: list[list[Document]], top_k: int = 3,
                     batch_size: int = 32, mode: str | None = None) -> list[list[Document]]:
        if not self.use_rerank:
            results = []
            for docs in docs_list:
                top_docs = docs[:5]
                for doc in top_docs:
                    doc.metadata["rerank_score"] = 1.0
                results.append(top_docs)
            return results
        all_pairs = []
        pair_owner = []
        for query_index, (query, docs) in enumerate(zip(queries, docs_list)):
            for doc in docs:
                all_pairs.append([query, doc.page_content])
                pair_owner.append((query_index, doc))
        if not all_pairs:
            return [[] for _ in queries]
        reranker, _ = self._get_reranker(mode)
        scores = reranker.predict(all_pairs, batch_size=batch_size)
        scored_by_query = [[] for _ in queries]
        for score, (query_index, doc) in zip(scores, pair_owner):
            scored_by_query[query_index].append((score, doc))
        results = []
        for scored in scored_by_query:
            ranked = sorted(scored, key=lambda item: item[0], reverse=True)
            top_docs = []
            for score, doc in ranked[:top_k]:
                doc.metadata["rerank_score"] = float(score)
                top_docs.append(doc)
            results.append(top_docs)
        return results