import os
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler

LOG_DIR = Path(os.getenv("EDU_API_LOG_DIR", str(Path(__file__).resolve().parents[2] / "logs" / "api_usage")))
HEADER = ("| NO | Gửi | Provider | Model | Input | Cached | Output | Nhận | Tổng (s) | Server (s) | Mạng ≈ (s) | Lỗi |\n"
          "|---:|---|---|---|---:|---:|---:|---|---:|---:|---:|---|\n")
S0, S1 = "<!-- SUMMARY -->", "<!-- /SUMMARY -->"
_lock = threading.Lock()
# Giá USD / 1 triệu token: (input chưa cache, input từ cache, output). Groq không tính tiền.
# DeepSeek prices are from OpenRouter's public model catalog.
PRICES = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "deepseek/deepseek-v4.1-flash-1214": (0.013, 0.003, 0.21),
}
USD_TO_VND = float(os.getenv("USD_TO_VND", "26000"))

def _write_row(sent: datetime, cells: list):
    day = f"{sent:%Y-%m-%d}"
    path = LOG_DIR / f"{day}.md"
    with _lock:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        no = 1 if new else 1 + sum(1 for l in path.read_text(encoding="utf-8").splitlines()
                                   if l.startswith("| ") and l[2:3].isdigit())
        with path.open("a", encoding="utf-8") as f:
            if new:
                f.write(f"# Nhật ký gọi API {day}\n\n{S0}\n{S1}\n\n{HEADER}")
            f.write("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in [no] + cells) + " |\n")
        _refresh_summary(path, day)


def _summary_md(s: dict) -> str:
    lines = [
        f"## Thống kê ngày {s['day']}",
        "",
        f"Tỷ giá tham khảo: 1 USD = {USD_TO_VND:,.0f} VND.",
        "",
        "| Model | Số lần | Input | Cached | Input chưa cache | Output "
        "| Phí input (USD) | Phí output (USD) "
        "| Chi phí tổng (USD) | Tổng tiền (VND) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: "
        "| ---: | ---: | ---: | ---: |",
    ]

    for model, r in {**s["models"], "TỔNG": s["all"]}.items():
        if model == "TỔNG" or _price(model) is not None:
            fees = (
                f"{r['input_cost']:.7f}",
                f"{r['output_cost']:.7f}",
                f"{r['cost']:.7f}",
                f"{r['cost_vnd']:,.2f}",
            )
        else:
            fees = ("-", "-", "-", "-")

        lines.append(
            f"| {model} | {r['calls']} | {r['input']} "
            f"| {r['cached']} | {r['fresh']} | {r['output']} "
            f"| {' | '.join(fees)} |"
        )

    lines.extend([
        "",
        "Phí input gồm input chưa cache và input đọc từ cache. "
        "Tổng tiền chỉ cộng các model có cấu hình trong PRICES; "
        "chưa gồm phụ phí ghi cache, phí nạp tiền và chuyển đổi ngoại tệ.",
    ])
    return "\n".join(lines)


def _refresh_summary(path: Path, day: str):
    text = path.read_text(encoding="utf-8")
    a, b = text.find(S0), text.find(S1)
    if a == -1 or b == -1:                    # file cũ chưa có khối thống kê
        return
    block = f"{S0}\n{_summary_md(usage_summary(day))}\n{S1}"
    path.write_text(text[:a] + block + text[b + len(S1):], encoding="utf-8")

class ApiLogHandler(BaseCallbackHandler):
    """Ghi mỗi lần gọi LLM thành một dòng bảng trong logs/api_usage/YYYY-MM-DD.md."""

    def __init__(self, provider: str, model: str):
        self.provider, self.model = provider, model
        self._start = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._start[run_id] = (time.perf_counter(), datetime.now())

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self._start[run_id] = (time.perf_counter(), datetime.now())

    def on_llm_end(self, response, *, run_id, **kwargs):
        t0, sent = self._start.pop(run_id, (None, None))
        if t0 is None:
            return
        total = time.perf_counter() - t0
        msg = None
        if response.generations and response.generations[0]:
            msg = getattr(response.generations[0][0], "message", None)
        usage = (getattr(msg, "usage_metadata", None) or {})
        meta = (getattr(msg, "response_metadata", None) or {})
        tu = meta.get("token_usage") or {}
        cached = (usage.get("input_token_details") or {}).get("cache_read")
        if cached is None:
            cached = (tu.get("prompt_tokens_details") or {}).get("cached_tokens")
        server = tu.get("total_time")            # chỉ Groq trả về
        net = f"{max(total - server, 0):.2f}" if server is not None else "-"
        _write_row(sent, [f"{sent:%Y-%m-%d %H:%M:%S}", self.provider, meta.get("model_name") or self.model,
                          usage.get("input_tokens", tu.get("prompt_tokens", "-")),
                          cached if cached is not None else "-",
                          usage.get("output_tokens", tu.get("completion_tokens", "-")),
                          f"{datetime.now():%H:%M:%S}", f"{total:.2f}",
                          f"{server:.2f}" if server is not None else "-", net, ""])

    def on_llm_error(self, error, *, run_id, **kwargs):
        t0, sent = self._start.pop(run_id, (None, None))
        if t0 is None:
            return
        _write_row(sent, [f"{sent:%Y-%m-%d %H:%M:%S}", self.provider, self.model, "-", "-", "-",
                          f"{datetime.now():%H:%M:%S}", f"{time.perf_counter() - t0:.2f}", "-", "-",
                          f"{type(error).__name__}: {str(error)[:120]}"])


def _num(s: str) -> int:
    s = s.strip()
    return int(s) if s.isdigit() else 0


def _price(model: str):
    return next((p for k, p in PRICES.items() if k in model), None)


def usage_summary(day: str | None = None) -> dict:
    """Thống kê theo model và cả ngày. day dạng 'YYYY-MM-DD', mặc định hôm nay."""
    day = day or f"{datetime.now():%Y-%m-%d}"
    path = LOG_DIR / f"{day}.md"
    keys = (
        "calls", "input", "cached", "fresh", "output",
        "input_cost", "output_cost", "cost", "cost_vnd",
    )
    per = defaultdict(lambda: dict.fromkeys(keys, 0))
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            off = 1 if c and c[0].isdigit() else 0             # file cũ chưa có cột NO
            if not line.startswith("| ") or len(c) < 6 + off or not c[off].startswith("20"):
                continue
            i, ca, o = _num(c[off + 3]), _num(c[off + 4]), _num(c[off + 5])
            r = per[c[off + 2]]
            r["calls"] += 1
            r["input"] += i
            r["cached"] += ca
            r["fresh"] += max(i - ca, 0)                         # input không từ cache
            r["output"] += o
            p = _price(c[off + 2])
            if p:
                input_cost = (
                    max(i - ca, 0) * p[0] + ca * p[1]
                ) / 1_000_000
                output_cost = o * p[2] / 1_000_000
                cost = input_cost + output_cost

                r["input_cost"] += input_cost
                r["output_cost"] += output_cost
                r["cost"] += cost
                r["cost_vnd"] += cost * USD_TO_VND
    total = {k: sum(r[k] for r in per.values()) for k in keys}
    return {"day": day, "models": dict(per), "all": total}


def print_usage_summary(day: str | None = None):
    print(_summary_md(usage_summary(day)))


if __name__ == "__main__":
    day = sys.argv[1] if len(sys.argv) > 1 else f"{datetime.now():%Y-%m-%d}"
    path = LOG_DIR / f"{day}.md"

    if path.exists():
        with _lock:
            _refresh_summary(path, day)

    print_usage_summary(day)