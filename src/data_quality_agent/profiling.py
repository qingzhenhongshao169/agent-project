from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .models import DataProfile, Dataset, FieldProfile


def _json_value(value: Any) -> Any:
    if value is None or value is pd.NA or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    return value if isinstance(value, (str, int, float, bool)) else str(value)


def _infer_type(series: pd.Series) -> str:
    non_null = series.dropna()
    if non_null.empty:
        return "unknown"
    if pd.api.types.is_bool_dtype(series.dtype):
        return "boolean"
    if pd.api.types.is_integer_dtype(series.dtype):
        return "integer"
    if pd.api.types.is_numeric_dtype(series.dtype):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "datetime"
    text = non_null.astype(str).str.strip()
    numeric_rate = pd.to_numeric(text, errors="coerce").notna().mean()
    date_rate = pd.to_datetime(text, errors="coerce", format="mixed").notna().mean()
    if numeric_rate >= 0.9:
        return "numeric_text"
    if date_rate >= 0.9:
        return "date_text"
    return "string"


def profile_dataset(dataset: Dataset) -> DataProfile:
    frame = dataset.frame
    row_count = len(frame)
    fields: list[FieldProfile] = []
    warnings = list(dataset.warnings)

    for name in frame.columns:
        series = frame[name]
        inferred = _infer_type(series)
        missing_count = int(series.isna().sum() + (series.astype("string").str.strip() == "").sum())
        missing_count = min(missing_count, row_count)
        unique_count = int(series.nunique(dropna=True))
        duplicate_rate = 0.0 if row_count == 0 else round(float(series.duplicated(keep=False).sum() / row_count), 6)
        stats: dict[str, Any] = {}

        numeric = pd.to_numeric(series, errors="coerce")
        if inferred in {"integer", "number", "numeric_text"} and numeric.notna().any():
            desc = numeric.describe(percentiles=[0.25, 0.5, 0.75])
            for key in ("mean", "std", "min", "25%", "50%", "75%", "max"):
                stats[key] = _json_value(desc.get(key))
        elif inferred in {"datetime", "date_text"}:
            dates = pd.to_datetime(series, errors="coerce", format="mixed")
            valid = dates.dropna()
            stats = {
                "min": _json_value(valid.min()) if not valid.empty else None,
                "max": _json_value(valid.max()) if not valid.empty else None,
                "invalid_count": int(series.notna().sum() - dates.notna().sum()),
            }

        counts = series.astype("string").fillna("<NULL>").value_counts(dropna=False).head(10)
        top_values = [{"value": _json_value(k), "count": int(v)} for k, v in counts.items()]
        fields.append(FieldProfile(
            name=str(name),
            inferred_type=inferred,
            missing_count=missing_count,
            missing_rate=0.0 if row_count == 0 else round(missing_count / row_count, 6),
            unique_count=unique_count,
            duplicate_rate=duplicate_rate,
            statistics=stats,
            top_values=top_values,
        ))
    return DataProfile(
        row_count=row_count,
        column_count=len(frame.columns),
        duplicate_rows=int(frame.duplicated().sum()),
        fields=fields,
        warnings=warnings,
    )
