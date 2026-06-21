from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_serializer


Severity = Literal["critical", "high", "medium", "low"]
Dimension = Literal["completeness", "uniqueness", "validity", "consistency", "timeliness"]
ReviewStatus = Literal["unreviewed", "confirmed", "false_positive", "pending"]


class Dataset(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    path: Path
    sheet: str | None = None
    backend: Literal["pandas", "duckdb"] = "pandas"
    frame: pd.DataFrame
    parquet_path: Path | None = None
    source_sha256: str
    warnings: list[str] = Field(default_factory=list)


class FieldProfile(BaseModel):
    name: str
    inferred_type: str
    missing_count: int
    missing_rate: float
    unique_count: int
    duplicate_rate: float
    statistics: dict[str, Any] = Field(default_factory=dict)
    top_values: list[dict[str, Any]] = Field(default_factory=list)


class DataProfile(BaseModel):
    row_count: int
    column_count: int
    duplicate_rows: int
    fields: list[FieldProfile]
    warnings: list[str] = Field(default_factory=list)


class Rule(BaseModel):
    id: str
    type: str
    column: str | None = None
    columns: list[str] = Field(default_factory=list)
    dimension: Dimension = "validity"
    severity: Severity = "medium"
    params: dict[str, Any] = Field(default_factory=dict)
    message: str | None = None


class RuleSet(BaseModel):
    version: str = "1.0"
    name: str = "default"
    rules: list[Rule]
    sha256: str = ""


class QualityIssue(BaseModel):
    issue_id: str
    rule_id: str
    dimension: Dimension
    severity: Severity
    sheet: str | None = None
    row_number: int | None = None
    column: str | None = None
    observed_value: Any = None
    expected: str = ""
    message: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    category: Literal["rule", "anomaly"] = "rule"
    review_status: ReviewStatus = "unreviewed"

    @field_serializer("observed_value", "evidence")
    def serialize_arbitrary(self, value: Any) -> Any:
        def clean(item: Any) -> Any:
            if isinstance(item, dict):
                return {str(k): clean(v) for k, v in item.items()}
            if isinstance(item, (list, tuple)):
                return [clean(v) for v in item]
            if isinstance(item, np.generic):
                return item.item()
            if isinstance(item, (pd.Timestamp, datetime)):
                return item.isoformat()
            if item is pd.NA:
                return None
            return item
        return clean(value)


class AnomalyConfig(BaseModel):
    iqr_enabled: bool = True
    iqr_multiplier: float = 1.5
    mad_enabled: bool = True
    mad_threshold: float = 3.5
    change_enabled: bool = True
    change_threshold: float = 1.0
    numeric_columns: list[str] = Field(default_factory=list)
    date_column: str | None = None
    group_columns: list[str] = Field(default_factory=list)
    frequency: str | None = None
    reconciliation: list[dict[str, Any]] = Field(default_factory=list)


class QualityScore(BaseModel):
    overall: float
    dimensions: dict[str, float]
    fields: dict[str, float]
    severity_counts: dict[str, int]
    deductions_by_rule: dict[str, float]


class AgentSummary(BaseModel):
    executive_summary: str
    priority_findings: list[str]
    recommended_actions: list[str]
    uncertainties: list[str]
    human_review_required: bool
    generated_by: Literal["llm", "template"] = "template"


class Fingerprints(BaseModel):
    source_sha256: str
    rules_sha256: str
    parameters_sha256: str
    html_sha256: str | None = None
    excel_sha256: str | None = None


class AuditRequest(BaseModel):
    data_path: Path
    rules_path: Path
    output_dir: Path = Path("outputs")
    sheet: str | None = None
    backend: Literal["auto", "pandas", "duckdb"] = "auto"
    anomaly_config: AnomalyConfig = Field(default_factory=AnomalyConfig)
    use_llm: bool = True
    interrupt_on_high_risk: bool = True
    run_id: str | None = None


class AuditResult(BaseModel):
    run_id: str
    source_metadata: dict[str, Any]
    fingerprints: Fingerprints
    profile: DataProfile
    executed_rules: list[dict[str, Any]]
    issues: list[QualityIssue]
    quality_score: QualityScore
    agent_summary: AgentSummary
    review_status: str
    artifacts: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
