from functools import partial, update_wrapper
from inspect import signature
from pathlib import Path
from threading import Lock
from time import perf_counter
from datetime import datetime
from uuid import uuid4


TIMING_LOG_PATH = Path(__file__).resolve().parent / "logs" / "agent_timing.md"
_LOG_LOCK = Lock()


def _write_timing(run_id: str, agent: str, started: datetime, elapsed: float, status: str) -> None:
    ended = datetime.now().astimezone()
    TIMING_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOG_LOCK:
        if not TIMING_LOG_PATH.exists():
            TIMING_LOG_PATH.write_text(
                "# EDU exam agent timings\n\n"
                "| Run | Agent | Started | Ended | Duration (s) | Status |\n"
                "|---|---|---|---|---:|---|\n",
                encoding="utf-8",
            )
        with TIMING_LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(
                f"| {run_id} | {agent} | {started.isoformat(timespec='milliseconds')} "
                f"| {ended.isoformat(timespec='milliseconds')} | {elapsed:.3f} | {status} |\n"
            )


def timed_agent(name: str, node):
    def wrapped(state, *args, **kwargs):
        run_id = state.get("timing_run_id") or uuid4().hex
        state["timing_run_id"] = run_id
        started = datetime.now().astimezone()
        timer = perf_counter()
        try:
            result = node(state, *args, **kwargs)
            if result is None:
                result = {}
            if not isinstance(result, dict):
                raise TypeError(
                    f"Agent {name} must return a dict, received {type(result).__name__}"
                )
        except Exception:
            _write_timing(run_id, name, started, perf_counter() - timer, "failed")
            raise

        _write_timing(run_id, name, started, perf_counter() - timer, "completed")
        return {**result, "timing_run_id": run_id}

    update_wrapper(wrapped, node.func if isinstance(node, partial) else node)
    wrapped.__signature__ = signature(node)
    return wrapped
