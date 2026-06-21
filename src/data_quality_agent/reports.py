from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .io import sha256_file
from .models import AuditResult


def _issues_frame(result: AuditResult) -> pd.DataFrame:
    rows = []
    for issue in result.issues:
        row = issue.model_dump(mode="json")
        row["evidence"] = json.dumps(row["evidence"], ensure_ascii=False)
        rows.append(row)
    return pd.DataFrame(rows)


def generate_html_report(result: AuditResult, output_path: str | Path) -> Path:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    issues = _issues_frame(result)
    severity = pd.DataFrame([{"severity": k, "count": v} for k, v in result.quality_score.severity_counts.items()])
    fields = issues["column"].fillna("汇总").value_counts().head(10).rename_axis("field").reset_index(name="count") if not issues.empty else pd.DataFrame({"field": [], "count": []})
    severity_chart = px.bar(severity, x="severity", y="count", color="severity", color_discrete_map={"critical": "#b91c1c", "high": "#ea580c", "medium": "#d97706", "low": "#2563eb"}).to_html(full_html=False, include_plotlyjs="inline")
    field_chart = px.bar(fields, x="count", y="field", orientation="h").to_html(full_html=False, include_plotlyjs=False)
    template_dir = Path(__file__).resolve().parents[2] / "templates"
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html"]))
    html = env.get_template("report.html.j2").render(
        result=result,
        issues=result.issues[:100],
        severity_chart=severity_chart,
        field_chart=field_chart,
    )
    target.write_text(html, encoding="utf-8")
    return target


def generate_excel_report(result: AuditResult, output_path: str | Path) -> Path:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    issues = _issues_frame(result)
    overview = pd.DataFrame([
        {"指标": "运行ID", "值": result.run_id},
        {"指标": "质量总分", "值": result.quality_score.overall},
        {"指标": "问题总数", "值": len(result.issues)},
        *[{"指标": f"{k}问题数", "值": v} for k, v in result.quality_score.severity_counts.items()],
        {"指标": "审核状态", "值": result.review_status},
    ])
    fields = pd.DataFrame([p.model_dump(mode="json") for p in result.profile.fields])
    if not fields.empty:
        fields["statistics"] = fields["statistics"].map(lambda x: json.dumps(x, ensure_ascii=False))
        fields["top_values"] = fields["top_values"].map(lambda x: json.dumps(x, ensure_ascii=False))
    rules = pd.DataFrame(result.executed_rules)
    anomalies = issues[issues["category"] == "anomaly"] if not issues.empty else issues
    metadata = pd.DataFrame([{"键": k, "值": json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v} for k, v in {**result.source_metadata, **result.fingerprints.model_dump(), "created_at": result.created_at, "warnings": result.warnings}.items()])
    with pd.ExcelWriter(target, engine="xlsxwriter") as writer:
        overview.to_excel(writer, sheet_name="审核概览", index=False)
        issues.to_excel(writer, sheet_name="问题明细", index=False)
        fields.to_excel(writer, sheet_name="字段画像", index=False)
        rules.to_excel(writer, sheet_name="规则执行结果", index=False)
        anomalies.to_excel(writer, sheet_name="统计异常", index=False)
        metadata.to_excel(writer, sheet_name="运行元数据", index=False)
        for sheet, frame in (("审核概览", overview), ("问题明细", issues), ("字段画像", fields), ("规则执行结果", rules), ("统计异常", anomalies), ("运行元数据", metadata)):
            ws = writer.sheets[sheet]
            ws.freeze_panes(1, 0)
            ws.autofilter(0, 0, max(len(frame), 1), max(len(frame.columns) - 1, 0))
            for idx, column in enumerate(frame.columns):
                width = min(60, max(12, len(str(column)) + 2))
                ws.set_column(idx, idx, width)
    return target


def generate_reports(result: AuditResult, output_dir: str | Path) -> AuditResult:
    folder = Path(output_dir) / result.run_id
    html = generate_html_report(result, folder / "audit_report.html")
    excel = generate_excel_report(result, folder / "audit_details.xlsx")
    result.artifacts.update({"html": str(html), "excel": str(excel)})
    result.fingerprints.html_sha256 = sha256_file(html)
    result.fingerprints.excel_sha256 = sha256_file(excel)
    result_json = folder / "audit_result.json"
    result_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    result.artifacts["result_json"] = str(result_json)
    result_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result
