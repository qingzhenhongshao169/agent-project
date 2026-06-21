from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from data_quality_agent.models import AnomalyConfig, AuditRequest
from data_quality_agent.service import resume_audit, run_audit


OUTPUT_DIR = ROOT / "outputs"
UPLOAD_DIR = OUTPUT_DIR / ".data_quality" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def save_upload(upload) -> Path:
    payload = upload.getvalue()
    digest = hashlib.sha256(payload).hexdigest()[:12]
    target = UPLOAD_DIR / f"{digest}_{Path(upload.name).name}"
    target.write_bytes(payload)
    return target


st.set_page_config(page_title="统计数据质量审核 Agent", page_icon="✅", layout="wide")
st.title("统计数据质量审核 Agent")
st.caption("确定性检查负责算对，Agent 负责解释；原始数据只读，所有结论保留证据。")

with st.sidebar:
    st.header("审核配置")
    data_upload = st.file_uploader("上传 CSV / XLSX", type=["csv", "xlsx"])
    rules_upload = st.file_uploader("上传 YAML 规则", type=["yaml", "yml"])
    sheet = st.text_input("工作表（可留空）")
    date_column = st.text_input("日期字段", value="report_date")
    numeric_text = st.text_input("数值字段（逗号分隔）", value="revenue,cost,orders")
    group_text = st.text_input("分组字段（逗号分隔）", value="store_id")
    frequency = st.selectbox("期望频率", ["", "D", "W", "MS", "QS", "YS"])
    iqr_multiplier = st.slider("IQR 倍数", 1.0, 3.0, 1.5, 0.1)
    mad_threshold = st.slider("MAD 阈值", 2.0, 6.0, 3.5, 0.1)
    change_threshold = st.slider("环比突变阈值", 0.2, 5.0, 1.0, 0.1)
    use_llm = st.checkbox("启用 LLM 摘要", value=False)
    interrupt = st.checkbox("高风险问题暂停复核", value=True)
    start = st.button("开始审核", type="primary", use_container_width=True)

if start:
    if not data_upload or not rules_upload:
        st.error("请同时上传数据文件和 YAML 规则。")
    else:
        try:
            data_path, rules_path = save_upload(data_upload), save_upload(rules_upload)
            config = AnomalyConfig(
                numeric_columns=[x.strip() for x in numeric_text.split(",") if x.strip()],
                date_column=date_column or None,
                group_columns=[x.strip() for x in group_text.split(",") if x.strip()],
                frequency=frequency or None,
                iqr_multiplier=iqr_multiplier,
                mad_threshold=mad_threshold,
                change_threshold=change_threshold,
            )
            with st.spinner("正在审核并保存证据链……"):
                st.session_state.result = run_audit(AuditRequest(data_path=data_path, rules_path=rules_path, output_dir=OUTPUT_DIR, sheet=sheet or None, anomaly_config=config, use_llm=use_llm, interrupt_on_high_risk=interrupt))
        except Exception as exc:
            st.exception(exc)

result = st.session_state.get("result")
if result:
    cols = st.columns(5)
    cols[0].metric("质量总分", result.quality_score.overall)
    cols[1].metric("问题总数", len(result.issues))
    cols[2].metric("Critical", result.quality_score.severity_counts["critical"])
    cols[3].metric("High", result.quality_score.severity_counts["high"])
    cols[4].metric("状态", result.review_status)
    st.subheader("管理摘要")
    st.write(result.agent_summary.executive_summary)

    issues = pd.DataFrame([i.model_dump(mode="json") for i in result.issues])
    if not issues.empty:
        left, right = st.columns(2)
        with left:
            severity_counts = issues["severity"].value_counts().reset_index()
            st.plotly_chart(px.bar(severity_counts, x="severity", y="count", color="severity"), use_container_width=True)
        with right:
            field_counts = issues["column"].fillna("汇总").value_counts().head(10).reset_index()
            st.plotly_chart(px.bar(field_counts, x="count", y="column", orientation="h"), use_container_width=True)
        st.subheader("问题明细")
        severity_filter = st.multiselect("严重度", ["critical", "high", "medium", "low"], default=["critical", "high", "medium", "low"])
        st.dataframe(issues[issues["severity"].isin(severity_filter)], use_container_width=True, hide_index=True)

    if result.review_status == "awaiting_review":
        st.warning("流程已持久化并暂停：请确认高风险问题。")
        reviews = {}
        for issue in [i for i in result.issues if i.severity in {"critical", "high"}]:
            reviews[issue.issue_id] = st.selectbox(f"{issue.message}｜行 {issue.row_number or '汇总'}", ["pending", "confirmed", "false_positive"], key=issue.issue_id)
        if st.button("提交复核并恢复报告生成", type="primary"):
            with st.spinner("恢复审核流程……"):
                st.session_state.result = resume_audit(result.run_id, reviews, OUTPUT_DIR)
            st.rerun()

    if result.artifacts:
        st.subheader("下载报告")
        c1, c2 = st.columns(2)
        html = Path(result.artifacts["html"])
        excel = Path(result.artifacts["excel"])
        c1.download_button("下载 HTML 报告", html.read_bytes(), html.name, "text/html", use_container_width=True)
        c2.download_button("下载 Excel 明细", excel.read_bytes(), excel.name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    with st.expander("审计指纹与运行警告"):
        st.json(result.fingerprints.model_dump())
        st.write(result.warnings)
