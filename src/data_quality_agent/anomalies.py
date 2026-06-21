from __future__ import annotations

import hashlib
import json
from typing import Iterable

import numpy as np
import pandas as pd

from .models import AnomalyConfig, Dataset, QualityIssue


def _id(rule: str, row: int, column: str) -> str:
    return hashlib.sha256(f"{rule}|{row}|{column}".encode()).hexdigest()[:16]


def _issue(dataset: Dataset, rule: str, idx: int, column: str, observed: object, expected: str, evidence: dict, severity: str = "medium") -> QualityIssue:
    row = int(idx) + 2
    return QualityIssue(
        issue_id=_id(rule, row, column), rule_id=rule, dimension="validity",
        severity=severity, sheet=dataset.sheet, row_number=row, column=column,
        observed_value=None if pd.isna(observed) else observed, expected=expected,
        message=f"{column} 检测到统计异常", evidence=evidence, category="anomaly",
    )


def _numeric_columns(frame: pd.DataFrame, requested: list[str]) -> list[str]:
    if requested:
        return [c for c in requested if c in frame]
    return [str(c) for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])]


def detect_anomalies(dataset: Dataset, config: AnomalyConfig) -> list[QualityIssue]:
    frame = dataset.frame
    issues: list[QualityIssue] = []
    columns = _numeric_columns(frame, config.numeric_columns)
    for column in columns:
        values = pd.to_numeric(frame[column], errors="coerce")
        valid = values.dropna()
        if len(valid) < 4:
            continue
        if config.iqr_enabled:
            q1, q3 = valid.quantile([0.25, 0.75])
            iqr = q3 - q1
            if iqr > 0:
                low, high = q1 - config.iqr_multiplier * iqr, q3 + config.iqr_multiplier * iqr
                for idx in frame.index[values.notna() & ((values < low) | (values > high))]:
                    issues.append(_issue(dataset, f"anomaly_iqr_{column}", idx, column, values.at[idx], f"[{low:.4g}, {high:.4g}]", {"algorithm": "IQR", "q1": float(q1), "q3": float(q3), "multiplier": config.iqr_multiplier, "sample_size": len(valid), "score": float(abs(values.at[idx] - valid.median()) / iqr)}))
        if config.mad_enabled:
            median = valid.median()
            mad = np.median(np.abs(valid - median))
            if mad > 0:
                scores = 0.6745 * (values - median) / mad
                for idx in frame.index[scores.abs() > config.mad_threshold]:
                    issues.append(_issue(dataset, f"anomaly_mad_{column}", idx, column, values.at[idx], f"|Robust Z| <= {config.mad_threshold}", {"algorithm": "MAD", "median": float(median), "mad": float(mad), "threshold": config.mad_threshold, "sample_size": len(valid), "score": float(scores.at[idx])}))

    if config.change_enabled and config.date_column in frame.columns:
        sort_cols = config.group_columns + [config.date_column]
        ordered = frame.copy()
        ordered[config.date_column] = pd.to_datetime(ordered[config.date_column], errors="coerce", format="mixed")
        ordered = ordered.sort_values(sort_cols)
        for column in columns:
            numeric = pd.to_numeric(ordered[column], errors="coerce")
            changes = numeric.groupby([ordered[g] for g in config.group_columns]).pct_change(fill_method=None) if config.group_columns else numeric.pct_change(fill_method=None)
            for idx in ordered.index[changes.abs() > config.change_threshold]:
                raw_score = float(changes.at[idx])
                score = raw_score if np.isfinite(raw_score) else ("infinity" if raw_score > 0 else "-infinity")
                issues.append(_issue(dataset, f"anomaly_change_{column}", idx, column, frame.at[idx, column], f"绝对变化率 <= {config.change_threshold:.0%}", {"algorithm": "period_change", "threshold": config.change_threshold, "score": score, "sample_size": int(numeric.notna().sum())}, "high"))

        if config.frequency:
            groups: Iterable[tuple[object, pd.DataFrame]] = ordered.groupby(config.group_columns, dropna=False) if config.group_columns else [("all", ordered)]
            for group_key, group in groups:
                dates = group[config.date_column].dropna().drop_duplicates().sort_values()
                if len(dates) >= 2:
                    expected = pd.date_range(dates.min(), dates.max(), freq=config.frequency)
                    missing = expected.difference(pd.DatetimeIndex(dates))
                    for date in missing:
                        token = hashlib.sha256(f"missing_period|{group_key}|{date}".encode()).hexdigest()[:16]
                        issues.append(QualityIssue(issue_id=token, rule_id="anomaly_missing_period", dimension="timeliness", severity="high", sheet=dataset.sheet, column=config.date_column, observed_value=None, expected=str(date.date()), message="时间序列存在缺期", evidence={"algorithm": "date_range", "group": str(group_key), "frequency": config.frequency, "missing_date": str(date.date())}, category="anomaly"))

    for spec in config.reconciliation:
        total = spec.get("total_column")
        parts = spec.get("component_columns", [])
        tolerance = float(spec.get("tolerance", 0))
        if total not in frame or any(c not in frame for c in parts):
            continue
        lhs = pd.to_numeric(frame[total], errors="coerce")
        rhs = frame[parts].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=len(parts))
        diff = (lhs - rhs).abs()
        for idx in frame.index[lhs.notna() & rhs.notna() & (diff > tolerance)]:
            issues.append(_issue(dataset, f"reconcile_{total}", idx, total, lhs.at[idx], f"等于 {parts} 之和，容差 {tolerance}", {"algorithm": "reconciliation", "components_sum": float(rhs.at[idx]), "difference": float(diff.at[idx]), "tolerance": tolerance}, "high"))

    unique: dict[str, QualityIssue] = {issue.issue_id: issue for issue in issues}
    return list(unique.values())
