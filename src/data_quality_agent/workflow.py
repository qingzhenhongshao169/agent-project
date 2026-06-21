from __future__ import annotations

import importlib.metadata
import json
import platform
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .anomalies import detect_anomalies
from .io import load_dataset, sha256_text, write_parquet_snapshot
from .models import AgentSummary, AnomalyConfig, AuditRequest, AuditResult, DataProfile, Fingerprints, QualityIssue, QualityScore
from .profiling import profile_dataset
from .reports import generate_reports
from .rules import load_rules, run_quality_rules
from .scoring import calculate_score
from .summary import generate_summary


class AuditState(TypedDict, total=False):
    request: dict[str, Any]
    run_id: str
    source_metadata: dict[str, Any]
    fingerprints: dict[str, Any]
    profile: dict[str, Any]
    executed_rules: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    quality_score: dict[str, Any]
    agent_summary: dict[str, Any]
    review_status: str
    artifacts: dict[str, str]
    warnings: list[str]
    result: dict[str, Any]


def _request(state: AuditState) -> AuditRequest:
    return AuditRequest.model_validate(state["request"])


def load_node(state: AuditState) -> AuditState:
    request = _request(state)
    dataset = load_dataset(request.data_path, request.sheet, request.backend)
    rules = load_rules(request.rules_path)
    snapshot_dir = request.output_dir / ".data_quality" / "snapshots"
    snapshot = write_parquet_snapshot(dataset, snapshot_dir)
    params = {
        "sheet": request.sheet,
        "backend": request.backend,
        "anomaly_config": request.anomaly_config.model_dump(mode="json"),
        "interrupt_on_high_risk": request.interrupt_on_high_risk,
    }
    versions = {}
    for name in ("pandas", "duckdb", "langgraph", "pydantic"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    return {
        "source_metadata": {
            "path": str(dataset.path), "sheet": dataset.sheet, "backend": dataset.backend,
            "rows": len(dataset.frame), "columns": len(dataset.frame.columns),
            "parquet_snapshot": str(snapshot), "python": platform.python_version(), "packages": versions,
        },
        "fingerprints": Fingerprints(
            source_sha256=dataset.source_sha256,
            rules_sha256=rules.sha256,
            parameters_sha256=sha256_text(json.dumps(params, ensure_ascii=False, sort_keys=True)),
        ).model_dump(),
        "warnings": list(dataset.warnings),
        "review_status": "not_required",
    }


def profile_node(state: AuditState) -> AuditState:
    request = _request(state)
    dataset = load_dataset(request.data_path, request.sheet, request.backend)
    return {"profile": profile_dataset(dataset).model_dump(mode="json")}


def rules_node(state: AuditState) -> AuditState:
    request = _request(state)
    dataset = load_dataset(request.data_path, request.sheet, request.backend)
    rules = load_rules(request.rules_path)
    issues = run_quality_rules(dataset, rules)
    executed = [{**rule.model_dump(mode="json"), "issue_count": sum(i.rule_id == rule.id for i in issues)} for rule in rules.rules]
    return {"issues": [i.model_dump(mode="json") for i in issues], "executed_rules": executed}


def anomalies_node(state: AuditState) -> AuditState:
    request = _request(state)
    dataset = load_dataset(request.data_path, request.sheet, request.backend)
    anomalies = detect_anomalies(dataset, request.anomaly_config)
    return {"issues": [*state.get("issues", []), *[i.model_dump(mode="json") for i in anomalies]]}


def score_node(state: AuditState) -> AuditState:
    profile = DataProfile.model_validate(state["profile"])
    issues = [QualityIssue.model_validate(i) for i in state.get("issues", [])]
    return {"quality_score": calculate_score(profile, issues).model_dump(mode="json")}


def summarize_node(state: AuditState) -> AuditState:
    request = _request(state)
    score = QualityScore.model_validate(state["quality_score"])
    issues = [QualityIssue.model_validate(i) for i in state.get("issues", [])]
    summary, warning = generate_summary(score, issues, request.use_llm)
    warnings = list(state.get("warnings", []))
    if warning:
        warnings.append(f"LLM_SUMMARY_FALLBACK: {warning}")
    return {"agent_summary": summary.model_dump(mode="json"), "warnings": warnings}


def review_gate_node(state: AuditState) -> AuditState:
    request = _request(state)
    issues = [QualityIssue.model_validate(i) for i in state.get("issues", [])]
    high_risk = [i for i in issues if i.severity in {"critical", "high"}]
    if not request.interrupt_on_high_risk or not high_risk:
        return {"review_status": "not_required"}
    payload = {
        "run_id": state["run_id"],
        "message": "发现高风险问题，需要人工确认后生成最终报告。",
        "issues": [i.model_dump(mode="json") for i in high_risk],
    }
    reviews = interrupt(payload)
    if not isinstance(reviews, dict):
        reviews = {}
    for issue in issues:
        status = reviews.get(issue.issue_id)
        if status in {"confirmed", "false_positive", "pending"}:
            issue.review_status = status
    remaining = any(i.severity in {"critical", "high"} and i.review_status in {"unreviewed", "pending"} for i in issues)
    return {
        "issues": [i.model_dump(mode="json") for i in issues],
        "review_status": "pending" if remaining else "reviewed",
    }


def state_to_result(state: AuditState, status_override: str | None = None) -> AuditResult:
    return AuditResult(
        run_id=state["run_id"],
        source_metadata=state.get("source_metadata", {}),
        fingerprints=Fingerprints.model_validate(state["fingerprints"]),
        profile=DataProfile.model_validate(state["profile"]),
        executed_rules=state.get("executed_rules", []),
        issues=[QualityIssue.model_validate(i) for i in state.get("issues", [])],
        quality_score=QualityScore.model_validate(state["quality_score"]),
        agent_summary=AgentSummary.model_validate(state["agent_summary"]),
        review_status=status_override or state.get("review_status", "pending"),
        artifacts=state.get("artifacts", {}),
        warnings=state.get("warnings", []),
    )


def report_node(state: AuditState) -> AuditState:
    request = _request(state)
    result = generate_reports(state_to_result(state), request.output_dir)
    return {"result": result.model_dump(mode="json"), "artifacts": result.artifacts, "fingerprints": result.fingerprints.model_dump()}


def build_graph(checkpointer=None):
    graph = StateGraph(AuditState)
    graph.add_node("load_step", load_node)
    graph.add_node("profile_step", profile_node)
    graph.add_node("rules_step", rules_node)
    graph.add_node("anomalies_step", anomalies_node)
    graph.add_node("score_step", score_node)
    graph.add_node("summarize_step", summarize_node)
    graph.add_node("review_gate_step", review_gate_node)
    graph.add_node("report_step", report_node)
    graph.add_edge(START, "load_step")
    graph.add_edge("load_step", "profile_step")
    graph.add_edge("profile_step", "rules_step")
    graph.add_edge("rules_step", "anomalies_step")
    graph.add_edge("anomalies_step", "score_step")
    graph.add_edge("score_step", "summarize_step")
    graph.add_edge("summarize_step", "review_gate_step")
    graph.add_edge("review_gate_step", "report_step")
    graph.add_edge("report_step", END)
    return graph.compile(checkpointer=checkpointer)
