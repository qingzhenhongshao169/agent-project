from __future__ import annotations

import json
import os
from collections import Counter

from dotenv import load_dotenv
from openai import OpenAI

from .models import AgentSummary, QualityIssue, QualityScore


def template_summary(score: QualityScore, issues: list[QualityIssue], reason: str | None = None) -> AgentSummary:
    counts = Counter(issue.severity for issue in issues)
    top = sorted(issues, key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3}[x.severity])[:5]
    priorities = [f"[{i.severity.upper()}] {i.message}（{i.column or i.rule_id}，行 {i.row_number or '汇总'}）" for i in top]
    actions = ["优先复核 critical/high 问题的业务影响与修复责任人。", "修复后使用相同规则与参数重新审核，并对比两次运行指纹。"]
    uncertainties = ["统计异常表示需要复核的候选问题，不等同于业务错误。", "未提供权威对照数据，因此不评价数据准确性。"]
    if reason:
        uncertainties.append(f"LLM 摘要已降级为确定性模板：{reason}")
    return AgentSummary(
        executive_summary=f"本次审核得分 {score.overall:.1f}/100，共发现 {len(issues)} 个问题，其中 critical/high 为 {counts['critical'] + counts['high']} 个。",
        priority_findings=priorities or ["未发现规则或统计异常。"],
        recommended_actions=actions,
        uncertainties=uncertainties,
        human_review_required=bool(counts["critical"] or counts["high"]),
        generated_by="template",
    )


def generate_summary(score: QualityScore, issues: list[QualityIssue], use_llm: bool = True) -> tuple[AgentSummary, str | None]:
    load_dotenv()
    key = os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
    if not use_llm or not key:
        reason = "未启用 LLM" if not use_llm else "未配置 LLM_API_KEY"
        return template_summary(score, issues, reason), reason
    evidence = [i.model_dump(mode="json") for i in sorted(issues, key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3}[x.severity])[:30]]
    prompt = f"""你是高级统计数据质量审核员。只能根据以下结构化证据总结，不得新增数字、规则或准确性结论。
质量得分：{score.model_dump_json()}
问题证据：{json.dumps(evidence, ensure_ascii=False)}
返回 JSON，字段必须是 executive_summary(str)、priority_findings(list[str])、recommended_actions(list[str])、uncertainties(list[str])、human_review_required(bool)。
明确指出统计异常需要人工确认，且未提供权威对照数据时不能声称准确性已验证。"""
    try:
        client = OpenAI(api_key=key, base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com"), timeout=45, max_retries=1)
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL", "deepseek-chat"),
            messages=[{"role": "system", "content": "输出严格 JSON，不使用 Markdown。"}, {"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0,
        )
        content = response.choices[0].message.content or "{}"
        summary = AgentSummary.model_validate_json(content)
        summary.generated_by = "llm"
        return summary, None
    except Exception as exc:
        reason = f"{type(exc).__name__}: {str(exc)[:180]}"
        return template_summary(score, issues, reason), reason
