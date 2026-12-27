import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from src.state_edu import ExamState
from src.clients.llm import LLMClient
from src.edu_exam.curriculum import map_scope
from src.edu_qa.qa_retrieval_utils import RETRIEVAL_PROFILES


def _retrieve_chapter(
    retriever, query: str, ch_id: str, subject: str, seen_ids: set, mode: str
):
    """Retrieve once, then apply the selected QA reranking profile."""
    try:
        profile = RETRIEVAL_PROFILES[mode]
    except KeyError as error:
        raise ValueError(f"Chế độ retrieval không hợp lệ: {mode}") from error

    docs = retriever.hybrid_search_qa(
        query, k=profile["candidate_k"], subject=subject
    )
    docs = [d for d in docs if d.metadata.get("chapter_id") == ch_id]
    docs = [d for d in docs if d.metadata.get("chunk_id") not in seen_ids]
    if not docs:
        return []

    ranked = retriever.rerank(
        query, docs, top_k=profile["top_k"], mode=mode
    )
    return [
        doc for doc in ranked
        if doc.metadata.get("rerank_score", 0) >= profile["score_threshold"]
    ]


def retrieve_docs(state: ExamState, llm_client: LLMClient, retriever) -> dict:
    print(" ---------------------- ✅ start retrieve_docs.py ---------------------- \n"*2)

    if state.get("retrieve_complete", False):
        return {"current_step": "retrieve_docs"}

    print("=========================== run retrieve_docs ==========================="*2)
    profile = state.get("student_profile", {})
    subject = profile.get("mon_hoc", "")
    retrieval_mode = state.get("retrieval_mode", "fast")

    # scope_data = map_scope(profile)
    # scope_chapters = scope_data["scope_chapters"]
    # scope_lessons  = scope_data["scope_lessons"]

    if state.get("scope_chapters"):                 # agent khác đã chốt phạm vi (vd. đúng 1 bài của buổi học)
        scope_chapters, scope_lessons = state["scope_chapters"], state.get("scope_lessons", {})
    else:
        scope_data = map_scope(profile)
        scope_chapters = scope_data["scope_chapters"]
        scope_lessons  = scope_data["scope_lessons"]

    if not scope_chapters:
        print(">>> retrieve_docs: không map được phạm vi kiểm tra")
        return {"retrieved_chunks": [], "current_step": "retrieve_docs"}

    seen_ids = set()
    all_docs = []

    for ch_id, ch_name in scope_chapters.items():
        lessons = scope_lessons.get(ch_id, [])
        lesson_text = ", ".join(lessons)
        query = f"kiến thức nội dung {ch_name}" + (f": {lesson_text}" if lesson_text else "")

        docs = _retrieve_chapter(
            retriever, query, ch_id, subject, seen_ids, retrieval_mode
        )

        for d in docs:
            seen_ids.add(d.metadata.get("chunk_id"))
        all_docs.extend(docs)

    chunks = [{"content": d.page_content, "metadata": d.metadata} for d in all_docs]

    print(f">>> retrieve_docs: {len(chunks)} chunks ({retrieval_mode} reranking)")

    print("✅ done retriverdoc 2 ")

    return {
        "retrieved_chunks":  chunks,
        "scope_chapters":    scope_chapters,
        "scope_lessons":     scope_lessons,
        "current_step":      "retrieve_docs",
        "retrieve_complete": len(chunks) > 0,
    }