import json
import os
import sys

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from langchain_core.messages import HumanMessage

from src.clients.llm import LLMClient
from src.edu_qa.state import QAState, SolveResult, LLMFallbackAnswer
from src.edu_qa.paths import SOLVE_TOOL_SELECT_PROMPT_PATH, SOLVE_LLM_FALLBACK_PROMPT_PATH
from src.edu_qa.tools.math_tools_v2 import TOOL_MAP_V2
from src.edu_qa.qa_memory import build_history_text

TOOLS_TOP_K = 3


def _select_candidate_tools(retriever, query: str, retrieval_mode: str = "fast") -> list:
    """Rerank candidate tools with the same mode/model used for QA chunks."""
    candidate_count = 20 if retrieval_mode == "fast" else 15
    docs = retriever.hybrid_search_tools(query, k=candidate_count)
    reranked = retriever.rerank(
        query, docs, top_k=TOOLS_TOP_K, mode=retrieval_mode
    )
    tool_names = [d.metadata.get("tool_name") for d in reranked]
    tools = [TOOL_MAP_V2[name] for name in tool_names if name in TOOL_MAP_V2]
    return tools


async def _select_and_call_tool(
    question: str, retriever, llm_client: LLMClient, retrieval_mode: str = "fast"
):
    """Rerank một lần, chọn và thực thi tối đa một tool."""
    candidate_tools = _select_candidate_tools(retriever, question, retrieval_mode)

    if not candidate_tools:
        return None, None, None, False

    template = SOLVE_TOOL_SELECT_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_text = template.format(question=question)
    messages = [HumanMessage(content=prompt_text)]

    llm_with_tools = llm_client._llm.bind_tools(candidate_tools)
    response = await llm_with_tools.ainvoke(messages)
    print(f"LLM tool selection response: {response}")

    if not response.tool_calls:
        return None, None, None, False

    tool_call = response.tool_calls[0]
    tool_name = tool_call["name"]
    tool_args = tool_call["args"]

    tool_fn = TOOL_MAP_V2.get(tool_name)
    if not tool_fn:
        return tool_name, tool_args, None, False

    tool_output = tool_fn.invoke(tool_args)
    print(f"Tool output: {tool_output}")

    if isinstance(tool_output, str) and tool_output.startswith("LOI:"):
        return tool_name, tool_args, tool_output, False

    return tool_name, tool_args, tool_output, True


async def _solve_with_deepseek(
    *,
    state: QAState,
    llm_client: LLMClient,
    question: str,
    chat_history_text: str,
    tool_name: str | None,
    tool_args: dict | None,
    tool_output,
) -> LLMFallbackAnswer:
    if tool_name and tool_args is not None:
        tool_context = (
            f"Tool được chọn: {tool_name}\n"
            f"Tham số: {json.dumps(tool_args, ensure_ascii=False, default=str)}\n"
            f"Kết quả thô: {tool_output}"
        )
    else:
        tool_context = (
            "Không tìm thấy tool phù hợp hoặc tool không chạy thành công. "
            "Hãy tự giải bằng suy luận toán học."
        )

    template = SOLVE_LLM_FALLBACK_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_text = template.format(
        user_query=state.user_query,
        question=question,
        chat_history_text=chat_history_text,
        context="Không có tài liệu retrieval riêng cho bài tập này.",
        tool_context=tool_context,
    )
    return await llm_client.ainvoke_with_retries(
        prompt=[HumanMessage(content=prompt_text)],
        output_model=LLMFallbackAnswer,
        temperature=0.1,
        num_retries=2,
    )


async def run_qa_solve_agent(state: QAState, retriever, llm_client: LLMClient) -> QAState:
    print("================== qa_solve_agent.py ================== ")
    router_output = state.router_output
    assert router_output.subject == "Toán 10" and router_output.query_type == "bai_tap", (
        f"qa_solve_agent chỉ xử lý subject='Toán 10' và query_type='bai_tap', "
        f"nhận được subject='{router_output.subject}', query_type='{router_output.query_type}'"
    )

    chat_history_text = build_history_text(state)
    solve_results = []

    for sq in router_output.sub_queries:
        tool_name, tool_args, output, co_tool = await _select_and_call_tool(
            sq.text, retriever, llm_client, state.retrieval_mode
        )
        answer = await _solve_with_deepseek(
            state=state,
            llm_client=llm_client,
            question=sq.text,
            chat_history_text=chat_history_text,
            tool_name=tool_name,
            tool_args=tool_args,
            tool_output=output,
        )
        solve_results.append(SolveResult(
            sub_query_id=sq.id,
            tool_used=tool_name if co_tool else (tool_name or "none"),
            tool_input=tool_args,
            result=answer.ket_qua,
            steps=answer.quy_trinh,
            context_source="none",
            verify_method="tool" if co_tool else "llm_fallback",
        ))

    state.solve_results = solve_results

    print("============================ QA Solve Agent Output ============================")
    for res in solve_results:
        print(f"sub_query_id: {res.sub_query_id}, tool_used: {res.tool_used}, verify_method: {res.verify_method}, result: {res.result}\n----------\n")
    print("============================ QA Solve Agent Output ============================\n\n")

    return state

print("qa_solve_agent.py loaded successfully")