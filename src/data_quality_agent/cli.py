from __future__ import annotations

import argparse
import json
from pathlib import Path

from .models import AnomalyConfig, AuditRequest
from .service import resume_audit, run_audit


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="统计数据质量审核 Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="启动一次审核")
    audit.add_argument("data", type=Path)
    audit.add_argument("--rules", required=True, type=Path)
    audit.add_argument("--output", type=Path, default=Path("outputs"))
    audit.add_argument("--sheet")
    audit.add_argument("--backend", choices=["auto", "pandas", "duckdb"], default="auto")
    audit.add_argument("--date-column")
    audit.add_argument("--numeric-column", action="append", default=[])
    audit.add_argument("--group-column", action="append", default=[])
    audit.add_argument("--frequency")
    audit.add_argument("--no-llm", action="store_true")
    audit.add_argument("--no-interrupt", action="store_true")
    resume = sub.add_parser("resume", help="提交人工复核并恢复")
    resume.add_argument("run_id")
    resume.add_argument("--reviews", required=True, type=Path, help="issue_id 到状态的 JSON 文件")
    resume.add_argument("--output", type=Path, default=Path("outputs"))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "audit":
        anomaly = AnomalyConfig(numeric_columns=args.numeric_column, date_column=args.date_column, group_columns=args.group_column, frequency=args.frequency)
        result = run_audit(AuditRequest(data_path=args.data, rules_path=args.rules, output_dir=args.output, sheet=args.sheet, backend=args.backend, anomaly_config=anomaly, use_llm=not args.no_llm, interrupt_on_high_risk=not args.no_interrupt))
    else:
        reviews = json.loads(args.reviews.read_text(encoding="utf-8"))
        result = resume_audit(args.run_id, reviews, args.output)
    print(result.model_dump_json(indent=2))
    return 0
