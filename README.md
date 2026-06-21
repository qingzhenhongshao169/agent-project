# 统计数据质量审核与报表生成 Agent

一个面向 CSV/XLSX 的可审计数据质量 MVP。Python 负责确定性检查和统计计算，LangGraph 负责持久化审核流程，LLM 只解释已有证据；无模型服务时会自动降级并继续生成报告。

## 核心能力

- CSV/XLSX 只读加载，Pandas/DuckDB 自动后端
- 数据画像、YAML 规则、IQR、MAD、环比、缺期和勾稽检查
- 可解释证据、质量评分、文件/规则/参数/报告 SHA-256
- LangGraph SQLite checkpoint 与高风险人工复核
- HTML 管理报告、Excel 审核明细、Streamlit 页面和 CLI

## 快速启动

```powershell
git clone https://github.com/haikeyiba123/data_quality_agent.git
cd data_quality_agent
python -m pip install -r requirements.txt
$env:PYTHONPATH="$PWD\src"
```

直接跑完整演示，不调用 LLM、不暂停：

```powershell
python -m data_quality_agent audit data\sample_business.csv --rules config\sample_rules.yaml --output outputs --date-column report_date --numeric-column revenue --numeric-column cost --numeric-column orders --group-column store_id --frequency MS --no-llm --no-interrupt
```

启动页面：

```powershell
python -m streamlit run app.py
```

启用 LLM 时复制 `.env.example` 为 `.env` 并填写 `LLM_API_KEY`。默认兼容 DeepSeek，也可通过 `LLM_BASE_URL` 和 `LLM_MODEL` 切换服务。

## YAML 规则

首版支持：`required`、`type`、`unique`、`unique_combination`、`range`、`enum`、`regex`、`date_range`、`cross_field` 和 `expression`。表达式只允许字段、常量、算术、比较和布尔运算，不允许函数、属性访问或任意 Python 代码。

## 人工复核

高风险问题会在 `review_gate` 暂停。Streamlit 可直接提交；CLI 可准备 JSON：

```json
{"issue_id_1": "confirmed", "issue_id_2": "false_positive"}
```

随后执行：

```powershell
python -m data_quality_agent resume RUN_ID --reviews reviews.json --output outputs
```

状态保存在 `outputs/.data_quality/checkpoints.sqlite`，刷新页面或重启进程不会丢失。

## 架构

```mermaid
flowchart LR
    A[CSV / XLSX] --> B[指纹与 Parquet 快照]
    B --> C[数据画像]
    C --> D[YAML 规则]
    D --> E[统计异常]
    E --> F[质量评分]
    F --> G[结构化摘要]
    G --> H{高风险?}
    H -->|是| I[人工复核 / SQLite checkpoint]
    H -->|否| J[HTML / Excel]
    I --> J
```

原始文件不会被修改。统计异常只是需要复核的线索；没有权威对照数据时，系统不会声称数据准确性已经验证。

## 测试

```powershell
python -m pytest -q
```

## 3–5 分钟演示脚本

1. 展示样例数据中的缺失、重复、非法日期和异常收入。
2. 打开 YAML，说明确定性规则与受限表达式。
3. 在 Streamlit 上传文件，运行审核并展示质量得分和问题证据。
4. 对高风险问题提交人工复核，演示 LangGraph 从 SQLite checkpoint 恢复。
5. 下载 HTML 和 Excel，展示同一 `AuditResult`、运行指纹及 LLM 降级记录。

## 简历描述

设计并实现统计数据质量审核 Agent，将可配置规则、稳健异常检测、LangGraph 人工复核与 HTML/Excel 报告串成可恢复工作流；通过输入、规则、参数和产物指纹保证审核可复现，并在 LLM 不可用时自动降级为确定性报告。

## STAR 面试讲解

- **Situation**：数据审核依赖人工逐列检查，重复且难追溯。
- **Task**：把检查、解释、复核和交付沉淀成可复现流程。
- **Action**：用 Pandas/DuckDB 做确定性计算，LangGraph 管理暂停恢复，结构化 LLM 只解释证据，报告共享同一结果模型。
- **Result**：形成可运行 MVP；每个问题可定位到规则、字段和原始行，并能在无 LLM 时完成审核。
