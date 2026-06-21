from pathlib import Path

import pandas as pd
import pytest

from data_quality_agent.anomalies import detect_anomalies
from data_quality_agent.io import load_dataset, sha256_file
from data_quality_agent.models import AnomalyConfig
from data_quality_agent.profiling import profile_dataset
from data_quality_agent.rules import load_rules, run_quality_rules, validate_expression
from data_quality_agent.scoring import calculate_score


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "sample_business.csv"
RULES = ROOT / "config" / "sample_rules.yaml"


def test_load_profile_and_source_is_read_only():
    before = sha256_file(DATA)
    dataset = load_dataset(DATA)
    profile = profile_dataset(dataset)
    assert profile.row_count == 16
    assert profile.column_count == 8
    assert profile.duplicate_rows == 0
    assert sha256_file(DATA) == before


def test_pandas_and_duckdb_core_shape_match():
    pandas_data = load_dataset(DATA, backend="pandas")
    duck_data = load_dataset(DATA, backend="duckdb")
    assert pandas_data.frame.shape == duck_data.frame.shape
    assert list(pandas_data.frame.columns) == list(duck_data.frame.columns)


def test_auto_backend_threshold(monkeypatch):
    monkeypatch.setenv("DQ_DUCKDB_THRESHOLD_MB", "0")
    assert load_dataset(DATA, backend="auto").backend == "duckdb"


def test_empty_and_unsupported_files_fail_cleanly(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="为空"):
        load_dataset(empty)
    unsupported = tmp_path / "data.txt"
    unsupported.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="仅支持"):
        load_dataset(unsupported)


def test_xlsx_sheet_and_corrupt_file(tmp_path):
    workbook = tmp_path / "sample.xlsx"
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        pd.DataFrame({"id": [1, 2], "value": [10, 20]}).to_excel(writer, sheet_name="数据", index=False)
    dataset = load_dataset(workbook, sheet="数据")
    assert dataset.sheet == "数据"
    assert dataset.frame.shape == (2, 2)
    corrupt = tmp_path / "corrupt.xlsx"
    corrupt.write_text("not an xlsx", encoding="utf-8")
    with pytest.raises(ValueError, match="无法读取"):
        load_dataset(corrupt)


def test_rules_find_seeded_issues_and_rows():
    dataset = load_dataset(DATA)
    issues = run_quality_rules(dataset, load_rules(RULES))
    ids = {i.rule_id for i in issues}
    assert {"report_id_required", "report_id_unique", "region_required", "revenue_numeric", "report_date_valid", "status_enum", "cost_not_above_revenue", "store_month_unique", "positive_orders_when_open"} <= ids
    assert any(i.rule_id == "region_required" and i.row_number == 10 for i in issues)


def test_expression_rejects_code_execution():
    with pytest.raises(ValueError, match="禁止语法"):
        validate_expression("__import__('os').system('echo bad')", ["x"])


def test_anomaly_evidence_and_switches():
    dataset = load_dataset(DATA)
    config = AnomalyConfig(numeric_columns=["revenue", "cost", "orders"], date_column="report_date", group_columns=["store_id"], frequency="MS")
    issues = detect_anomalies(dataset, config)
    assert any(i.evidence.get("algorithm") == "IQR" for i in issues)
    assert any(i.evidence.get("algorithm") == "period_change" for i in issues)
    assert any(i.rule_id == "anomaly_missing_period" for i in issues)
    disabled = detect_anomalies(dataset, AnomalyConfig(iqr_enabled=False, mad_enabled=False, change_enabled=False))
    assert disabled == []


def test_score_is_bounded_and_has_no_accuracy_dimension():
    dataset = load_dataset(DATA)
    profile = profile_dataset(dataset)
    issues = run_quality_rules(dataset, load_rules(RULES))
    score = calculate_score(profile, issues)
    assert 0 <= score.overall <= 100
    assert "accuracy" not in score.dimensions
    assert all(value <= 25 for value in score.deductions_by_rule.values())
