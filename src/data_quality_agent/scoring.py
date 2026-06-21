from __future__ import annotations

from collections import Counter, defaultdict

from .models import DataProfile, QualityIssue, QualityScore


DEFAULT_WEIGHTS = {"completeness": 0.25, "uniqueness": 0.15, "validity": 0.25, "consistency": 0.25, "timeliness": 0.10}
SEVERITY_POINTS = {"critical": 10.0, "high": 5.0, "medium": 2.0, "low": 1.0}


def calculate_score(profile: DataProfile, issues: list[QualityIssue], config: dict | None = None) -> QualityScore:
    cfg = config or {}
    weights = cfg.get("dimension_weights", DEFAULT_WEIGHTS)
    cap = float(cfg.get("max_deduction_per_rule", 25))
    by_rule: dict[str, float] = defaultdict(float)
    by_dimension_rule: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_field: dict[str, float] = defaultdict(float)

    for issue in issues:
        points = SEVERITY_POINTS[issue.severity]
        by_rule[issue.rule_id] = min(cap, by_rule[issue.rule_id] + points)
        by_dimension_rule[issue.dimension][issue.rule_id] += points
        if issue.column:
            by_field[issue.column] += points

    dimensions: dict[str, float] = {}
    for dimension in weights:
        deduction = sum(min(cap, value) for value in by_dimension_rule[dimension].values())
        dimensions[dimension] = round(max(0.0, 100.0 - deduction), 2)
    overall = round(sum(dimensions[d] * float(weights[d]) for d in weights), 2)
    fields = {field.name: round(max(0.0, 100.0 - min(100.0, by_field.get(field.name, 0.0))), 2) for field in profile.fields}
    counts = Counter(issue.severity for issue in issues)
    return QualityScore(
        overall=overall,
        dimensions=dimensions,
        fields=fields,
        severity_counts={key: int(counts.get(key, 0)) for key in ("critical", "high", "medium", "low")},
        deductions_by_rule={key: round(value, 2) for key, value in by_rule.items()},
    )
