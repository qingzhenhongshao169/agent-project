from __future__ import annotations

import hashlib
import os
from pathlib import Path

import duckdb
import pandas as pd

from .models import Dataset


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _read_csv_pandas(path: Path) -> pd.DataFrame:
    errors: list[str] = []
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return pd.read_csv(path, encoding=encoding, dtype_backend="numpy_nullable")
        except UnicodeDecodeError as exc:
            errors.append(f"{encoding}: {exc}")
    raise ValueError("CSV 编码无法识别；已尝试 UTF-8 和 GB18030。" + " | ".join(errors))


def _read_csv_duckdb(path: Path) -> pd.DataFrame:
    con = duckdb.connect(":memory:")
    try:
        return con.execute(
            "SELECT * FROM read_csv_auto(?, header=true, sample_size=-1)", [str(path)]
        ).fetchdf()
    except Exception as exc:
        raise ValueError(f"DuckDB 无法读取 CSV: {exc}") from exc
    finally:
        con.close()


def load_dataset(path: str | Path, sheet: str | None = None, backend: str = "auto") -> Dataset:
    source = Path(path).expanduser().resolve()
    if not source.exists() or not source.is_file():
        raise FileNotFoundError(f"数据文件不存在: {source}")
    if source.stat().st_size == 0:
        raise ValueError("数据文件为空。")
    suffix = source.suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise ValueError("仅支持 CSV 和 XLSX。")

    threshold = int(os.getenv("DQ_DUCKDB_THRESHOLD_MB", "100")) * 1024 * 1024
    selected = backend
    if backend == "auto":
        selected = "duckdb" if suffix == ".csv" and source.stat().st_size > threshold else "pandas"
    if suffix == ".xlsx":
        selected = "pandas"

    try:
        if suffix == ".csv":
            frame = _read_csv_duckdb(source) if selected == "duckdb" else _read_csv_pandas(source)
        else:
            frame = pd.read_excel(source, sheet_name=sheet or 0, dtype_backend="numpy_nullable")
    except ValueError as exc:
        if str(exc).startswith(("CSV 编码无法识别", "DuckDB 无法读取")):
            raise
        raise ValueError(f"无法读取数据文件: {exc}") from exc
    except Exception as exc:
        raise ValueError(f"无法读取数据文件: {exc}") from exc
    if frame.empty and len(frame.columns) == 0:
        raise ValueError("文件中没有可审核的数据。")

    actual_sheet = sheet
    if suffix == ".xlsx" and actual_sheet is None:
        actual_sheet = pd.ExcelFile(source).sheet_names[0]
    return Dataset(
        path=source,
        sheet=actual_sheet,
        backend=selected,
        frame=frame,
        source_sha256=sha256_file(source),
    )


def write_parquet_snapshot(dataset: Dataset, output_dir: str | Path) -> Path:
    target = Path(output_dir) / f"{dataset.path.stem}.{dataset.source_sha256[:12]}.parquet"
    target.parent.mkdir(parents=True, exist_ok=True)
    dataset.frame.to_parquet(target, index=False)
    dataset.parquet_path = target
    return target
