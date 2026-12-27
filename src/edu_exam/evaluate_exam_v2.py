import sys, os, re , json , builtins, io, contextlib, warnings ,  textwrap
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from pathlib import Path
from langchain_core.messages import AIMessage
from src.state_edu import ExamState

from src.clients.llm import LLMClient
from src.edu_qa.paths import TEST_EXAM_PROMPT_PATH
from typing import Dict, Any, List, Literal
TOOL_VERIFY_BATCH_SIZE = 5

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from typing import List
from pydantic import BaseModel, Field
warnings.filterwarnings("ignore", category=SyntaxWarning)

CODE_VERIFY_BATCH_SIZE = 4
MAX_FIX_RETRY = 2

_PRELUDE = "from sympy import *\nx, y, z, t, m, n, k = symbols('x y z t m n k')\n"
_BLOCKED_NAMES = {"open", "compile", "input", "help", "exit", "quit"}

MAX_MISMATCH_RETRY = 3

DIVERSIFY_HINTS = [
    "Hãy giải theo cách khác với lần trước: dùng phương pháp đại số trực tiếp (biến đổi tay), "
    "không gọi các hàm giải tự động như solve()/solveset().",
    "Hãy giải bằng cách thử trực tiếp: thay giá trị/tọa độ của TỪNG option vào điều kiện đề bài "
    "để kiểm tra option nào thỏa mãn, thay vì tự suy luận ra kết quả trước rồi mới so.",
    "Hãy giải lại từ đầu bằng một hướng tiếp cận khác, và kiểm tra chéo bằng ít nhất 2 cách tính "
    "khác nhau trong cùng đoạn code trước khi kết luận.",
]

import multiprocessing as mp
from src.configs import env_config
from src.state_edu import ToolSelectionBatch



REQUIRED_FIELDS = [
    "id", "chuong", "bai", "dang_bai", "type", "do_kho",
    "question", "options", "answer", "giai_thich", "y_tuong",
    "chapter_id", "validation_type",
]


# ── Nhiệm vụ 1: kiểm tra schema bằng code ─────────────────────────────────────

def _check_schema(q: dict) -> dict:
    missing = [f for f in REQUIRED_FIELDS if q.get(f) in (None, "", {}, [])]

    options = q.get("options", {})
    for key in ["A", "B", "C", "D"]:
        if not options.get(key):
            missing.append(f"options.{key}")

    if q.get("answer") not in ["A", "B", "C", "D"]:
        missing.append("answer_invalid")

    return {"schema_valid": len(missing) == 0, "missing": missing}


# ── Nhiệm vụ 2: kiểm tra đủ số câu theo yêu cầu/matrix/specs ─────────────────

def _check_counts(state: ExamState) -> dict:
    profile        = state.get("student_profile", {})
    generated_exam = state.get("generated_exam", [])
    question_specs = state.get("question_specs", [])

    expected_total = profile.get("so_cau_hoi", 0)
    actual_total   = len(generated_exam)

    expected_ids = {s["id"] for s in question_specs}
    actual_ids   = {q["id"] for q in generated_exam}
    missing_ids  = sorted(expected_ids - actual_ids)

    return {
        "expected_total": expected_total,
        "actual_total":   actual_total,
        "count_match":    actual_total == expected_total and not missing_ids,
        "missing_spec_ids": missing_ids,
    }



def _safe_import(name, *args, **kwargs):
    allowed_roots = {"sympy", "math", "itertools", "fractions", "decimal", "collections", "re"}
    if name.split(".")[0] not in allowed_roots:
        raise ImportError(f"Không được phép import '{name}' trong sandbox")
    return builtins.__import__(name, *args, **kwargs)


def run_sympy_code(code: str, timeout: int = 15):
    def _run():
        buf = io.StringIO()
        try:
            safe_builtins = {k: v for k, v in vars(builtins).items() if k not in _BLOCKED_NAMES}
            safe_builtins["__import__"] = _safe_import
            ns = {"__builtins__": safe_builtins}
            exec(_PRELUDE, ns)
            clean_code = textwrap.dedent(code).strip()
            with contextlib.redirect_stdout(buf):
                exec(clean_code, ns)
            return "ok", buf.getvalue()
        except Exception as e:
            return "err", f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=1) as ex:
        future = ex.submit(_run)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            return "timeout", ""


class CodeSolution(BaseModel):
    id: int = Field(description="id câu hỏi, khớp id đã cho")
    reasoning: str = Field(description="Lời giải độc lập ngắn gọn, tính từ dữ kiện đề và nêu kết quả cùng phương án trước khi viết code")
    reasoned_answer: Literal["A", "B", "C", "D", "NONE"] = Field(description="Phương án suy ra từ lời giải độc lập; NONE nếu không phương án nào đúng")
    code: str = Field(description="Code Python dùng sympy, PHẢI print() giá trị trung gian trước khi kết luận, cuối cùng in đúng 1 dòng ANSWER: A|B|C|D, hoặc ANSWER: NONE nếu không giải được bằng code")

class CodeSolutionBatch(BaseModel):
    solutions: List[CodeSolution]

CODE_PROMPT_TEMPLATE = """Bạn kiểm tra độc lập câu hỏi trắc nghiệm Toán 10 bằng suy luận và code sympy.

Với MỖI câu:
1. Trước hết, tự giải bằng suy luận toán học độc lập, nêu các bước cốt lõi và điền reasoned_answer.
2. Sau đó mới viết code Python để kiểm tra lại kết quả từ chính dữ kiện đề bài; không gán thẳng answer đã chọn.
3. BẮT BUỘC print() từng giá trị trung gian trước khi kết luận.
4. So sánh bằng GIÁ TRỊ SỐ/TOÁN HỌC, không so chuỗi text nguyên văn của option:
   - Nếu option chứa số/tọa độ/biểu thức: tách số ra từ chuỗi option rồi so bằng == hoặc sympy.simplify(a-b)==0.
   - Nếu option là tọa độ/cặp giá trị (x, y): so từng thành phần riêng, KHÔNG trừ trực tiếp 2 tuple,
     KHÔNG so chuỗi text có bọc chữ như "I(...)" hay "Đỉnh...".
   - Nếu option là tập hợp: parse thành set/FiniteSet rồi so bằng ==, không so chuỗi.
   - Nếu option là khoảng nghiệm: dựng lại Interval/Union từ option rồi so == hoặc .equals().
   - Khi so 2 giá trị số, LUÔN ép về float trước khi so: abs(float(a) - float(b)) < 1e-6,
     KHÔNG dùng == trực tiếp giữa Rational và Float.
5. Gán is_A, is_B, is_C, is_D từ kết quả so sánh giá trị ở bước 4.
6. Ngay trước khi kết luận, in ra: print("KET_QUA:", <giá trị cuối cùng đã tính được, dạng dễ đọc
   như số, tập hợp, tọa độ — đây là giá trị THẬT, không phải chữ cái A/B/C/D>).
7. Dòng cuối: ans = "A" if is_A else "B" if is_B else "C" if is_C else "D" if is_D else "NONE"
   print("ANSWER:", ans)
   Chỉ NONE khi đã so sánh giá trị thật mà không khớp option nào.
8. reasoned_answer và ANSWER do code chạy ra PHẢI thống nhất. Nếu khác nhau, tự giải lại bằng hướng khác, kiểm tra điều kiện và phép biến đổi; không đoán hoặc ép chọn.
9. Với bài toán đơn giản, ưu tiên tự suy luận đại số trực tiếp thay vì gọi hàm giải bất phương trình phức tạp.
10. Khai báo đầy đủ MỌI biến trước khi dùng.
11. Nếu option có NHIỀU điều kiện gộp lại (số + kết luận định tính như "vuông góc", "cùng phương"...),
   phải kiểm tra ĐỦ TẤT CẢ các phần đều đúng thì is_X mới True.

Đã có sẵn: from sympy import *, biến x,y,z,t,m,n,k. Không import thêm ngoài re nếu cần.
Với tập hợp dùng set/FiniteSet. Câu nhiều ý thì mọi ý phải khớp trong cùng 1 option.

{questions_block}
"""

FIX_PROMPT_TEMPLATE = """Bạn tự kiểm tra lại lời giải và sửa code Python/sympy cho các câu bài tập Toán 10.

Với MỖI câu bên dưới, lời giải suy luận và code trước đó có thể sai hoặc mâu thuẫn. Hãy đọc dữ kiện, giải lại độc lập theo hướng khác, xác định phương án theo suy luận, rồi sửa code để kiểm chứng:
- reasoned_answer phải được suy ra từ lời giải toán học, không sao chép answer cũ.
- BẮT BUỘC print() từng giá trị trung gian trước khi kết luận.
- So sánh bằng GIÁ TRỊ SỐ/TOÁN HỌC, không so chuỗi text nguyên văn của option.
- Nếu option là tọa độ/cặp giá trị: so từng thành phần riêng, KHÔNG trừ trực tiếp 2 tuple.
- Nếu option là tập hợp: parse thành set/FiniteSet rồi so bằng ==.
- Nếu option là khoảng nghiệm: dựng lại Interval/Union rồi so == hoặc .equals().
- Dòng cuối: ans = "A" if is_A else "B" if is_B else "C" if is_C else "D" if is_D else "NONE"
  print("ANSWER:", ans)
- reasoned_answer phải khớp ANSWER sau khi code được chạy; nếu không, kiểm tra lại cả hai cách giải.
- Khai báo đầy đủ mọi biến trước khi dùng.

Đã có sẵn: from sympy import *, biến x,y,z,t,m,n,k. Không import thêm ngoài re nếu cần.

{questions_block}
"""


def _format_code_block(batch: list) -> str:
    blocks = []
    for q in batch:
        opts = "\n".join(f"  {k}. {v}" for k, v in q.get("options", {}).items())
        blocks.append(f"Câu hỏi {q['id']}: {q['question']}\n{opts}")
    return "\n\n".join(blocks)


def _format_fix_block(batch: list, previous: dict) -> str:
    blocks = []
    for q in batch:
        opts = "\n".join(f"  {k}. {v}" for k, v in q.get("options", {}).items())
        prev = previous.get(q["id"], {})
        blocks.append(
            f"Câu hỏi {q['id']}: {q['question']}\n{opts}\n\n"
            f"Đáp án hiện có trong đề (có thể sai, phải tự kiểm tra): {q.get('answer', '')}\n"
            f"Lời giải suy luận trước: {prev.get('reasoning', '')}\n"
            f"Phương án suy luận trước: {prev.get('reasoned_answer', '')}\n"
            f"Code đã viết trước đó:\n{prev.get('code', '')}\n\n"
            f"Phương án code sau khi chạy: {prev.get('code_answer', '')}\n"
            f"Kết quả chạy/lỗi: {prev.get('error', '')}"
        )
    return "\n\n".join(blocks)


def _run_code_once(batch: list, prompt: str, llm_client: LLMClient) -> dict:
    result = llm_client.invoke_structured(CodeSolutionBatch, [{"role": "user", "content": prompt}],
                                           max_tokens=min(1200 * len(batch), 8000))
    by_id = {s.id: s for s in result.solutions} if result else {}

    out = {}
    for q in batch:
        sol = by_id.get(q["id"])
        if not sol:
            out[q["id"]] = {"code": "", "status": "no_response", "answer": None, "raw_value": "",
                             "reasoning": "", "reasoned_answer": "", "code_answer": "",
                             "error": "LLM không trả lời giải/code cho câu này"}
            continue

        status, raw = run_sympy_code(sol.code)
        m_ans = re.findall(r"ANSWER:\s*([ABCD]|NONE)", raw or "")
        m_val = re.findall(r"KET_QUA:\s*(.+)", raw or "")
        answer_letter = m_ans[-1] if m_ans else None
        raw_value = m_val[-1].strip() if m_val else ""
        evidence = {
            "code": sol.code,
            "reasoning": sol.reasoning,
            "reasoned_answer": sol.reasoned_answer,
            "code_answer": answer_letter or "",
            "raw_value": raw_value,
        }

        if status != "ok":
            out[q["id"]] = {
                **evidence, "status": status, "answer": None, "raw_value": "",
                "error": raw or status,
            }
        elif not answer_letter or answer_letter == "NONE":
            out[q["id"]] = {
                **evidence, "status": "no_answer", "answer": None,
                "error": f"Không kết luận được phương án bằng code (output: {raw.strip()[:300]})",
            }
        elif sol.reasoned_answer != answer_letter:
            out[q["id"]] = {
                **evidence, "status": "reasoning_code_mismatch", "answer": None,
                "error": (
                    f"Lời giải chọn {sol.reasoned_answer} nhưng code chọn {answer_letter}; "
                    f"output: {raw.strip()[:300]}"
                ),
            }
        else:
            out[q["id"]] = {
                **evidence, "status": "ok", "answer": answer_letter, "error": "",
            }
    return out


def _majority_vote(letters: list) -> tuple:
    from collections import Counter
    counts = Counter(letters)
    if not counts:
        return None, {}
    top_letter, _ = counts.most_common(1)[0]
    return top_letter, dict(counts)



def _verify_bai_tap_with_code(generated_exam: list, llm_client: LLMClient) -> None:
    bai_tap_questions = [q for q in generated_exam if q.get("type") == "bai_tap"]
    if not bai_tap_questions:
        return

    for i in range(0, len(bai_tap_questions), CODE_VERIFY_BATCH_SIZE):
        batch = bai_tap_questions[i:i + CODE_VERIFY_BATCH_SIZE]

        prompt = CODE_PROMPT_TEMPLATE.replace("{questions_block}", _format_code_block(batch))
        state = _run_code_once(batch, prompt, llm_client)

        for attempt in range(MAX_FIX_RETRY):
            need_fix = [q for q in batch if state[q["id"]]["answer"] is None]
            if not need_fix:
                break
            print(f"  [fix {attempt + 1}/{MAX_FIX_RETRY}] {len(need_fix)} câu chưa ra kết quả: {[q['id'] for q in need_fix]}")
            previous = {q["id"]: state[q["id"]] for q in need_fix}
            fix_prompt = FIX_PROMPT_TEMPLATE.replace(
                "{questions_block}", _format_fix_block(need_fix, previous)
            )
            state.update(_run_code_once(need_fix, fix_prompt, llm_client))

        votes = {q["id"]: [] for q in batch}
        raws  = {q["id"]: [] for q in batch}
        reasonings = {q["id"]: [] for q in batch}
        for q in batch:
            s = state[q["id"]]
            if s["answer"] is not None:
                votes[q["id"]].append(s["answer"])
                raws[q["id"]].append(s.get("raw_value", ""))
                reasonings[q["id"]].append(s.get("reasoning", ""))

        latest_attempts = dict(state)
        for round_idx in range(MAX_MISMATCH_RETRY):
            mismatched = [q for q in batch
                          if votes[q["id"]] and q.get("answer") and votes[q["id"]][-1] != q["answer"]]
            if not mismatched:
                break
            hint = DIVERSIFY_HINTS[round_idx % len(DIVERSIFY_HINTS)]
            print(f"  [diversify {round_idx + 1}/{MAX_MISMATCH_RETRY}] {len(mismatched)} câu lệch đề: {[q['id'] for q in mismatched]}")
            previous = {q["id"]: latest_attempts[q["id"]] for q in mismatched}
            div_prompt = FIX_PROMPT_TEMPLATE.replace(
                "{questions_block}", _format_fix_block(mismatched, previous)
            ) + f"\n\nYêu cầu giải lại theo hướng khác: {hint}"
            div_state = _run_code_once(mismatched, div_prompt, llm_client)
            latest_attempts.update(div_state)
            for q in mismatched:
                s = div_state[q["id"]]
                if s["answer"] is not None:
                    votes[q["id"]].append(s["answer"])
                    raws[q["id"]].append(s.get("raw_value", ""))
                    reasonings[q["id"]].append(s.get("reasoning", ""))

        for q in batch:
            letters = votes[q["id"]]
            q["tool_used"] = "code"

            if not letters:
                q["answer_code"], q["check"] = "", "N/A"
                continue

            top_letter, counts = _majority_vote(letters)
            raw_val = raws[q["id"]][-1] if raws[q["id"]] else ""
            total = sum(counts.values())

            q["answer_code"] = raw_val

            if not q.get("answer"):
                q["check"] = "?"
            elif top_letter == q["answer"]:
                q["check"] = "✅"
            elif counts.get(top_letter, 0) >= 2 and counts.get(top_letter, 0) > total / 2:
                q["answer"] = top_letter
                chosen_reasoning = next(
                    (
                        reasoning
                        for answer, reasoning in zip(votes[q["id"]], reasonings[q["id"]])
                        if answer == top_letter and reasoning
                    ),
                    "",
                )
                if chosen_reasoning:
                    q["giai_thich"] = chosen_reasoning
                q["answer_corrected"] = True
                q["check"] = "✅ đã rà soát và cập nhật đáp án"
            else:
                q["check"] = "N/A (không đồng thuận)"

# thêm 2 trường answer-tools và check vào json đề kiểm tra 
def _update_exam_json_with_tool_check(generated_exam: list, exam_id: str = "") -> None:
    """Persist the verified answer/explanation alongside evaluation diagnostics."""
    if exam_id:
        path = TEST_EXAM_PROMPT_PATH / f"{Path(exam_id).name}.json"
        if path.parent != TEST_EXAM_PROMPT_PATH or not path.is_file():
            raise FileNotFoundError(f"Không tìm thấy file đề cần cập nhật: {Path(exam_id).name}.json")
    else:
        files = sorted(TEST_EXAM_PROMPT_PATH.glob("exam_*.json"))
        if not files:
            print("  ⚠ không tìm thấy file exam_*.json để cập nhật")
            return
        path = files[-1]

    by_id = {q["id"]: q for q in generated_exam}

    exam_on_disk = json.loads(path.read_text(encoding="utf-8"))
    updated = 0
    for q in exam_on_disk:
        src = by_id.get(q.get("id"))
        if src is None:
            continue
        q["answer"] = src.get("answer", q.get("answer"))
        q["giai_thich"] = src.get("giai_thich", q.get("giai_thich", ""))
        q["answer_code"] = src.get("answer_code", "")
        q["check"]       = src.get("check", "")
        updated += 1

    path.write_text(json.dumps(exam_on_disk, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f">>> đã cập nhật {updated}/{len(exam_on_disk)} câu vào {path.name}")

# ── Node chính ─────────────────────────────────────────────────────────────────
MAX_RETRY = 2   # tối đa 2 lần quay lại sinh bù, tránh loop vô hạn nếu LLM cứ lỗi mãi


def evaluate_exam(state: ExamState, llm_client: LLMClient) -> dict:
    print(" ======= ✅ start file evaluate_exam  ======= \n"*2)



    if state.get("evaluate_done", False):
        return {}

    generated_exam = state.get("generated_exam", [])
    retry_count    = state.get("evaluate_retry_count", 0)

    # print("\n----------\n xem các câu bài tập và kết quả tool tính lại:")
    # for q in generated_exam:
    #     if q.get("type") == "bai_tap":
    #         print(f"id={q['id']} | answer_code={q.get('answer_code')} | "
    #               f"answer_LLM={q.get('answer')}={q['options'].get(q.get('answer'))} | check={q.get('check')}")

    # 1. Schema check
    for q in generated_exam:
        result = _check_schema(q)
        q["schema_check"]    = result
        q["need_regenerate"] = not result["schema_valid"]

    # 2. Count check
    count_result = _check_counts(state)

    invalid_ids    = {q["id"] for q in generated_exam if q["need_regenerate"]}
    missing_ids    = set(count_result["missing_spec_ids"])
    regenerate_ids = invalid_ids | missing_ids

    # ── Còn câu cần sinh lại và chưa hết lượt retry → quay lại generate_questions ──
    if regenerate_ids and retry_count < MAX_RETRY:
        print(f">>> evaluate_exam: {len(regenerate_ids)} câu cần sinh lại (retry {retry_count + 1}/{MAX_RETRY}): {sorted(regenerate_ids)}")
        cleaned_exam = [q for q in generated_exam if q["id"] not in regenerate_ids]   # loại câu lỗi, giữ lại câu tốt

        return {
            "generated_exam":       cleaned_exam,
            "regenerate_ids":       sorted(regenerate_ids),
            "evaluate_retry_count": retry_count + 1,
            "generate_done":        False,   # ← cho graph quay lại generate_questions
            "evaluate_done":        False,
            "current_step":         "evaluate_exam",
        }

    # ── Không còn gì cần sinh lại (hoặc hết lượt retry) → tool verify + kết thúc ──
    if regenerate_ids:
        print(f">>> evaluate_exam: hết {MAX_RETRY} lượt retry, còn {len(regenerate_ids)} câu lỗi, vẫn tiếp tục với đề hiện có")

    _verify_bai_tap_with_code(generated_exam, llm_client)
    _update_exam_json_with_tool_check(generated_exam, state.get("exam_id", ""))

    n_bai_tap    = sum(1 for q in generated_exam if q.get("type") == "bai_tap")
    n_corrected = sum(1 for q in generated_exam if q.get("answer_corrected"))

    summary = (
        f"✅ Đề học tập đã được tạo và rà soát xong.\n"
        f"- Số câu: {count_result['actual_total']}/{count_result['expected_total']}\n"
        f"- Đã kiểm tra lại lời giải cho {n_bai_tap} câu bài tập.\n"
        f"- Số đáp án đã điều chỉnh sau khi đối chiếu: {n_corrected}."
    )
    print(summary)
    print("✅ done eval ✅")

    return {
        "messages":       [AIMessage(content=summary)],
        "generated_exam": generated_exam,
        "count_check":    count_result,
        "evaluate_done":  True,
        "current_step":   "evaluate_exam",
    }
