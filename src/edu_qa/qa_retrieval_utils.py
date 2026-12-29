import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from langchain_core.documents import Document

from src.edu_qa.state import RetrievedChunk
from src.edu_qa.tools.web_search_tool import web_search_edu

RETRIEVAL_PROFILES = {
    "fast": {"candidate_k": 20, "top_k": 5, "score_threshold": 0.5},
    "deep": {"candidate_k": 15, "top_k": 3, "score_threshold": 0.5},
}
WEB_TOPK = 3

# filter chunk not duplicate by chunk_id, then sort by score descending, then take top-k
def dedupe_by_chunk_id(docs: list[Document]) -> list[Document]:
    seen = set()
    unique = []
    for doc in docs:
        cid = doc.metadata.get("chunk_id")
        if cid is not None and cid in seen:
            continue
        if cid is not None:
            seen.add(cid)
        unique.append(doc)
    return unique


# Retrieve, rerank, and filter documents based on a score threshold
def _profile(mode: str) -> dict:
    try:
        return RETRIEVAL_PROFILES[mode]
    except KeyError as error:
        raise ValueError(f"Chế độ retrieval không hợp lệ: {mode}") from error


def retrieve_rerank_filter(
    retriever, query: str, subject: str, mode: str = "fast"
) -> list[Document]:
    profile = _profile(mode)
    docs = retriever.hybrid_search_qa(
        query, k=profile["candidate_k"], subject=subject
    )
    reranked = retriever.rerank(query, docs, top_k=profile["top_k"], mode=mode)
    filtered = [
        d for d in reranked
        if d.metadata.get("rerank_score", 0) >= profile["score_threshold"]
    ]
    return dedupe_by_chunk_id(filtered)


def run_cascade_retrieve(
    retriever, query: str, subject: str, mode: str = "fast"
) -> list[Document]:
    return retrieve_rerank_filter(retriever, query, subject, mode)


def run_cascade_retrieve_batch(
    retriever, queries: list[str], subject: str, mode: str = "fast"
) -> list[list[Document]]:
    """Retrieve each query once, then rerank every query/document pair in one predict call."""
    profile = _profile(mode)
    docs_list = [
        retriever.hybrid_search_qa(
            query, k=profile["candidate_k"], subject=subject
        )
        for query in queries
    ]
    ranked_list = retriever.rerank_batch(
        queries, docs_list, top_k=profile["top_k"], mode=mode
    )
    return [
        dedupe_by_chunk_id([
            d for d in ranked
            if d.metadata.get("rerank_score", 0) >= profile["score_threshold"]
        ])
        for ranked in ranked_list
    ]


def web_fallback(
    retriever, query: str, subject: str, mode: str = "fast"
) -> list[Document]:
    profile = _profile(mode)
    web_results = web_search_edu.invoke({"query": query, "subject": subject, "max_results": WEB_TOPK})
    if not web_results:
        return []

    web_docs = [
        Document(
            page_content=r["content"],
            metadata={"source": r.get("url", ""), "chunk_id": None, "is_web": True},
        )
        for r in web_results
    ]
    reranked = retriever.rerank(
        query, web_docs, top_k=profile["top_k"], mode=mode
    )
    return [
        d for d in reranked
        if d.metadata.get("rerank_score", 0) >= profile["score_threshold"]
    ]


def docs_to_chunks(docs: list[Document]) -> list[RetrievedChunk]:
    chunks = []
    for d in docs:
        content = d.page_content
        if d.metadata.get("is_web"):
            content = f"[Nguồn: Internet - {d.metadata.get('source', '')}]\n{content}"
        chunks.append(RetrievedChunk(
            content=content,
            source=d.metadata.get("lesson") or d.metadata.get("chapter_name", "unknown"),
            chapter=d.metadata.get("chapter_name"),
            score=d.metadata.get("rerank_score", 0.0),
            chunk_id=d.metadata.get("chunk_id"),
        ))
    return chunks


def retrieve_tools(
    retriever, query: str, top_k: int = 3, mode: str = "fast"
) -> list[Document]:
    """Rerank top-k tool phù hợp nhất từ collection tools, dựa trên query (sub_query.text + context)."""
    profile = _profile(mode)
    docs = retriever.hybrid_search_tools(query, k=profile["candidate_k"])
    reranked = retriever.rerank(query, docs, top_k=top_k, mode=mode)
    return reranked

print(" qa_retrieval_utils.py loaded successfully")