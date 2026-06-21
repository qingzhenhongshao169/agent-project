from __future__ import annotations

import uuid
from pathlib import Path
from typing import Mapping

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .models import AuditRequest, AuditResult
from .workflow import build_graph, state_to_result


def _db_path(output_dir: Path) -> Path:
    path = output_dir.resolve() / ".data_quality" / "checkpoints.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def run_audit(request: AuditRequest) -> AuditResult:
    request.output_dir = request.output_dir.resolve()
    request.run_id = request.run_id or uuid.uuid4().hex[:12]
    initial = {"request": request.model_dump(mode="json"), "run_id": request.run_id}
    config = {"configurable": {"thread_id": request.run_id}}
    with SqliteSaver.from_conn_string(str(_db_path(request.output_dir))) as saver:
        graph = build_graph(saver)
        output = graph.invoke(initial, config=config)
        if output.get("result"):
            return AuditResult.model_validate(output["result"])
        snapshot = graph.get_state(config)
        return state_to_result(snapshot.values, "awaiting_review")


def resume_audit(run_id: str, reviews: Mapping[str, str], output_dir: str | Path = "outputs") -> AuditResult:
    folder = Path(output_dir).resolve()
    config = {"configurable": {"thread_id": run_id}}
    with SqliteSaver.from_conn_string(str(_db_path(folder))) as saver:
        graph = build_graph(saver)
        before = graph.get_state(config)
        if not before.values:
            raise ValueError(f"找不到运行记录: {run_id}")
        output = graph.invoke(Command(resume=dict(reviews)), config=config)
        if output.get("result"):
            return AuditResult.model_validate(output["result"])
        snapshot = graph.get_state(config)
        return state_to_result(snapshot.values, snapshot.values.get("review_status", "pending"))
