from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from .io import sha256_file
from .models import Dataset, QualityIssue, Rule, RuleSet


ALLOWED_AST = (
    ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Name,
    ast.Load, ast.Constant, ast.And, ast.Or, ast.Not, ast.Add, ast.Sub, ast.Mult,
    ast.Div, ast.Mod, ast.Pow, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt,
    ast.GtE, ast.BitAnd, ast.BitOr, ast.USub, ast.UAdd,
)


def validate_expression(expression: str, columns: list[str]) -> None:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"自定义表达式语法错误: {exc}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_AST):
            raise ValueError(f"自定义表达式包含禁止语法: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in columns:
            raise ValueError(f"自定义表达式引用未知字段: {node.id}")


def load_rules(path: str | Path) -> RuleSet:
    rule_path = Path(path).resolve()
    try:
        payload = yaml.safe_load(rule_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"规则 YAML 无法读取: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
        raise ValueError("规则文件必须包含 rules 列表。")
    result = RuleSet.model_validate(payload)
    result.sha256 = sha256_file(rule_path)
    return result


def _issue_id(rule_id: str, row: int | None, column: str | None, observed: Any) -> str:
    raw = json.dumps([rule_id, row, column, str(observed)], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _blank_mask(series: pd.Series) -> pd.Series:
    return series.isna() | series.astype("string").str.strip().eq("")


def _type_invalid(series: pd.Series, expected: str) -> pd.Series:
    present = ~_blank_mask(series)
    if expected in {"number", "numeric", "float"}:
        valid = pd.to_numeric(series, errors="coerce").notna()
    elif expected in {"integer", "int"}:
        numeric = pd.to_numeric(series, errors="coerce")
        valid = numeric.notna() & (numeric % 1 == 0)
    elif expected in {"date", "datetime"}:
        valid = pd.to_datetime(series, errors="coerce", format="mixed").notna()
    elif expected in {"boolean", "bool"}:
        valid = series.astype("string").str.lower().isin(["true", "false", "1", "0", "yes", "no"])
    else:
        valid = series.map(lambda x: isinstance(x, str) or pd.isna(x))
    return present & ~valid


def _mask_for_rule(frame: pd.DataFrame, rule: Rule) -> tuple[pd.Series, str, str | None]:
    if rule.type not in {"unique", "unique_combination", "expression", "cross_field"} and rule.column not in frame.columns:
        raise ValueError(f"规则 {rule.id} 引用了不存在的字段: {rule.column}")
    series = frame[rule.column] if rule.column else pd.Series(False, index=frame.index)
    p = rule.params
    if rule.type == "required":
        return _blank_mask(series), "非空", rule.column
    if rule.type == "type":
        expected = str(p.get("expected", "string"))
        return _type_invalid(series, expected), expected, rule.column
    if rule.type == "unique":
        return series.notna() & series.duplicated(keep=False), "唯一值", rule.column
    if rule.type == "unique_combination":
        cols = rule.columns
        missing = [c for c in cols if c not in frame.columns]
        if missing:
            raise ValueError(f"规则 {rule.id} 引用了不存在的字段: {missing}")
        return frame.duplicated(subset=cols, keep=False), f"联合唯一: {cols}", ",".join(cols)
    if rule.type == "range":
        numeric = pd.to_numeric(series, errors="coerce")
        mask = numeric.notna() & False
        if p.get("min") is not None:
            mask |= numeric < float(p["min"])
        if p.get("max") is not None:
            mask |= numeric > float(p["max"])
        return mask, f"范围 [{p.get('min', '-∞')}, {p.get('max', '∞')}]", rule.column
    if rule.type == "enum":
        allowed = p.get("values", [])
        return ~_blank_mask(series) & ~series.isin(allowed), f"允许值: {allowed}", rule.column
    if rule.type == "regex":
        pattern = str(p.get("pattern", ""))
        re.compile(pattern)
        return ~_blank_mask(series) & ~series.astype("string").str.fullmatch(pattern, na=False), f"格式: {pattern}", rule.column
    if rule.type == "date_range":
        dates = pd.to_datetime(series, errors="coerce", format="mixed")
        mask = ~_blank_mask(series) & dates.isna()
        if p.get("min"):
            mask |= dates.notna() & (dates < pd.Timestamp(p["min"]))
        if p.get("max"):
            mask |= dates.notna() & (dates > pd.Timestamp(p["max"]))
        return mask, f"日期范围 [{p.get('min', '-∞')}, {p.get('max', '∞')}]", rule.column
    if rule.type == "cross_field":
        left, right, op = p.get("left"), p.get("right"), p.get("operator", "<=")
        if left not in frame or right not in frame:
            raise ValueError(f"规则 {rule.id} 的跨字段不存在。")
        left_numeric = pd.to_numeric(frame[left], errors="coerce")
        right_numeric = pd.to_numeric(frame[right], errors="coerce")
        if left_numeric.notna().any() and right_numeric.notna().any():
            lhs, rhs = left_numeric, right_numeric
        else:
            lhs, rhs = frame[left], frame[right]
        ops = {"<=": lhs <= rhs, "<": lhs < rhs, ">=": lhs >= rhs, ">": lhs > rhs, "==": lhs == rhs, "!=": lhs != rhs}
        valid = ops.get(op)
        if valid is None:
            raise ValueError(f"规则 {rule.id} 使用不支持的运算符: {op}")
        comparable = lhs.notna() & rhs.notna()
        return comparable & ~valid.fillna(False), f"{left} {op} {right}", f"{left},{right}"
    if rule.type == "expression":
        expression = str(p.get("expression", ""))
        validate_expression(expression, [str(c) for c in frame.columns])
        valid = frame.eval(expression, engine="python")
        if not pd.api.types.is_bool_dtype(valid):
            raise ValueError(f"规则 {rule.id} 的表达式必须返回布尔值。")
        return ~valid.fillna(False), expression, rule.column
    raise ValueError(f"不支持的规则类型: {rule.type}")


def run_quality_rules(dataset: Dataset, rules: RuleSet) -> list[QualityIssue]:
    frame = dataset.frame
    issues: list[QualityIssue] = []
    max_issues = int(__import__("os").getenv("DQ_MAX_ISSUES", "10000"))
    for rule in rules.rules:
        mask, expected, column = _mask_for_rule(frame, rule)
        for idx in frame.index[mask]:
            observed: Any
            if rule.type == "unique_combination":
                observed = {c: frame.at[idx, c] for c in rule.columns}
            elif rule.type == "cross_field":
                observed = {c: frame.at[idx, c] for c in (rule.params["left"], rule.params["right"])}
            else:
                observed = frame.at[idx, rule.column] if rule.column else None
            row_number = int(idx) + 2 if isinstance(idx, int) else None
            clean_observed = observed
            if not isinstance(observed, dict):
                try:
                    if pd.isna(observed):
                        clean_observed = None
                except (TypeError, ValueError):
                    pass
            issues.append(QualityIssue(
                issue_id=_issue_id(rule.id, row_number, column, observed),
                rule_id=rule.id,
                dimension=rule.dimension,
                severity=rule.severity,
                sheet=dataset.sheet,
                row_number=row_number,
                column=column,
                observed_value=clean_observed,
                expected=expected,
                message=rule.message or f"字段未满足规则 {rule.id}",
                evidence={"rule_type": rule.type, "params": rule.params},
            ))
            if len(issues) >= max_issues:
                return issues
    return issues
