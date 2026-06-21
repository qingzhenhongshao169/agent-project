from pathlib import Path

import pandas as pd

from data_quality_agent.models import AnomalyConfig, AuditRequest
from data_quality_agent.service import resume_audit, run_audit


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "sample_business.csv"
RULES = ROOT / "config" / "sample_rules.yaml"


def request_for(output: Path, interrupt: bool) -> AuditRequest:
    return AuditRequest(
        data_path=DATA,
        rules_path=RULES,
        output_dir=output,
        use_llm=False,
        interrupt_on_high_risk=interrupt,
        anomaly_config=AnomalyConfig(numeric_columns=["revenue", "cost", "orders"], date_column="report_date", group_columns=["store_id"], frequency="MS"),
    )


def test_end_to_end_reports_match(tmp_path):
    result = run_audit(request_for(tmp_path, False))
    assert result.review_status == "not_required"
    assert result.agent_summary.generated_by == "template"
    html = Path(result.artifacts["html"])
    excel = Path(result.artifacts["excel"])
    assert html.exists() and excel.exists()
    overview = pd.read_excel(excel, sheet_name="审核概览")
    problem_count = int(overview.loc[overview["指标"] == "问题总数", "值"].iloc[0])
    assert problem_count == len(result.issues)
    assert str(len(result.issues)) in html.read_text(encoding="utf-8")
    assert result.fingerprints.html_sha256 and result.fingerprints.excel_sha256
    assert not any("准确性已验证" in text for text in [result.agent_summary.executive_summary, *result.agent_summary.uncertainties])


def test_interrupt_review_and_resume(tmp_path):
    pending = run_audit(request_for(tmp_path, True))
    assert pending.review_status == "awaiting_review"
    high = [i for i in pending.issues if i.severity in {"critical", "high"}]
    reviews = {i.issue_id: "confirmed" for i in high}
    complete = resume_audit(pending.run_id, reviews, tmp_path)
    assert complete.review_status == "reviewed"
    assert complete.artifacts["html"]
    assert all(i.review_status == "confirmed" for i in complete.issues if i.severity in {"critical", "high"})
