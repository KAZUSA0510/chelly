#!/usr/bin/env python3
"""Read-only case inventory and tabular data-quality audit.

Writes inspection.json and inspection.md. Optionally copies an immutable-input
snapshot. No source value is changed and no SQLite write transaction is opened.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".data", ".json", ".jsonl", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
MAX_LIST = 50


class NotTabularJSON(Exception):
    """A JSON configuration/object that is not a table candidate."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    return value


def decode_bytes(raw: bytes) -> tuple[str, str]:
    errors = []
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError as exc:
            errors.append(f"{encoding}: {exc}")
    raise ValueError("No supported encoding decoded the file: " + "; ".join(errors))


def read_delimited(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    raw = path.read_bytes()
    text, encoding = decode_bytes(raw)
    suffix = path.suffix.lower()
    delimiter = "\t" if suffix == ".tsv" else "," if suffix == ".csv" else None
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",\t;|").delimiter
        except csv.Error:
            delimiter = None
    engine = "python" if delimiter is None else "c"
    # UCI-style .data files commonly have no header. Audit every line without
    # guessing semantic names; the executable plan must confirm the dictionary.
    no_header_audit = suffix == ".data"
    frame = pd.read_csv(io.StringIO(text), sep=delimiter, engine=engine,
                        keep_default_na=False, header=None if no_header_audit else 0)
    header_sep = delimiter or ","
    try:
        first_row = next(csv.reader(io.StringIO(text), delimiter=header_sep))
    except (csv.Error, StopIteration):
        first_row = []
    if no_header_audit:
        frame.columns = [f"column_{index}" for index in range(1, len(frame.columns) + 1)]
        header = []
        duplicates = []
    else:
        header = first_row
        duplicates = sorted({str(x) for x in header if header.count(x) > 1})
    return frame, {
        "encoding": encoding,
        "delimiter": delimiter or "auto",
        "header_mode": "none_for_.data_audit" if no_header_audit else "first_row",
        "requires_dictionary_confirmation": no_header_audit,
        "raw_header": header,
        "first_physical_row": first_row,
        "nonempty_physical_lines": sum(bool(line.strip()) for line in text.splitlines()),
        "duplicate_raw_headers": duplicates,
    }


def read_json_table(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    text, encoding = decode_bytes(path.read_bytes())
    if path.suffix.lower() == ".jsonl":
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
        return pd.DataFrame(records), {"encoding": encoding, "json_shape": "jsonl"}
    payload = json.loads(text)
    if isinstance(payload, list):
        return pd.json_normalize(payload), {"encoding": encoding, "json_shape": "array"}
    if isinstance(payload, dict):
        for key in ("records", "data", "rows"):
            if key in payload and isinstance(payload[key], list):
                return pd.json_normalize(payload[key]), {"encoding": encoding, "json_shape": f"object.{key}"}
        if payload and all(isinstance(value, (list, tuple)) for value in payload.values()):
            return pd.DataFrame(payload), {"encoding": encoding, "json_shape": "column_mapping"}
        if payload and all(not isinstance(value, (dict, list, tuple)) for value in payload.values()):
            return pd.DataFrame([payload]), {"encoding": encoding, "json_shape": "single_flat_object"}
        raise NotTabularJSON("Nested JSON object has no records/data/rows array; inventoried as configuration, not a data table")
    raise ValueError("JSON root is not an object or array")


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def sqlite_inventory(path: Path) -> tuple[list[tuple[str, pd.DataFrame, dict[str, Any]]], dict[str, Any]]:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    tables = []
    try:
        names = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        schema = {}
        for name in names:
            quoted = quote_identifier(name)
            columns = [dict(zip(("cid", "name", "type", "notnull", "default", "primary_key"), row))
                       for row in connection.execute(f"PRAGMA table_info({quoted})")]
            foreign_keys = [dict(zip(("id", "seq", "table", "from", "to", "on_update", "on_delete", "match"), row))
                            for row in connection.execute(f"PRAGMA foreign_key_list({quoted})")]
            indexes = [dict(zip(("seq", "name", "unique", "origin", "partial"), row))
                       for row in connection.execute(f"PRAGMA index_list({quoted})")]
            frame = pd.read_sql_query(f"SELECT * FROM {quoted}", connection)
            metadata = {"sqlite_table": name, "columns_declared": columns,
                        "foreign_keys": foreign_keys, "indexes": indexes}
            tables.append((name, frame, metadata))
            schema[name] = metadata
        violations = [list(row) for row in connection.execute("PRAGMA foreign_key_check")]
        return tables, {"opened_read_only": True, "schema": schema, "foreign_key_violations": violations}
    finally:
        connection.close()


def numeric_summary(series: pd.Series) -> dict[str, Any]:
    numeric = pd.to_numeric(series, errors="coerce")
    finite = numeric[np.isfinite(numeric)]
    if finite.empty:
        return {"finite_count": 0}
    return {
        "finite_count": int(finite.size),
        "mean": float(finite.mean()),
        "std_sample": float(finite.std(ddof=1)) if finite.size > 1 else None,
        "min": float(finite.min()),
        "q1": float(finite.quantile(0.25)),
        "median": float(finite.median()),
        "q3": float(finite.quantile(0.75)),
        "max": float(finite.max()),
    }


def audit_frame(frame: pd.DataFrame) -> dict[str, Any]:
    frame = frame.copy()
    frame.columns = [str(column) for column in frame.columns]
    row_count = int(len(frame))
    missing_rows = frame.isna().any(axis=1)
    duplicate_mask = frame.duplicated(keep="first")
    duplicate_any = frame.duplicated(keep=False)
    columns = []
    issues = []
    for column in frame.columns:
        series = frame[column]
        non_null = int(series.notna().sum())
        entry: dict[str, Any] = {
            "name": column,
            "pandas_dtype": str(series.dtype),
            "missing_count": int(series.isna().sum()),
            "non_null_count": non_null,
            "distinct_non_null": int(series.nunique(dropna=True)),
        }
        if non_null == 0:
            issues.append(f"Column {column!r} is entirely missing")
        if series.nunique(dropna=True) <= 1:
            issues.append(f"Column {column!r} is constant or empty")
        if pd.api.types.is_numeric_dtype(series.dtype):
            numeric = pd.to_numeric(series, errors="coerce")
            entry["infinite_count"] = int(np.isinf(numeric.to_numpy(dtype=float, na_value=np.nan)).sum())
            entry["numeric_summary"] = numeric_summary(series)
            finite = numeric[np.isfinite(numeric)]
            if len(finite) >= 4:
                q1, q3 = finite.quantile(0.25), finite.quantile(0.75)
                iqr = q3 - q1
                if iqr > 0:
                    mask = (numeric < q1 - 1.5 * iqr) | (numeric > q3 + 1.5 * iqr)
                    entry["iqr_outlier_flag"] = {
                        "lower_fence": float(q1 - 1.5 * iqr),
                        "upper_fence": float(q3 + 1.5 * iqr),
                        "count": int(mask.sum()),
                        "data_rows_1_based": [int(i) + 1 for i in np.flatnonzero(mask.to_numpy())[:MAX_LIST]],
                        "interpretation": "screening flag only; not an automatic exclusion rule",
                    }
        else:
            values = series.dropna()
            if not values.empty:
                converted = pd.to_numeric(values, errors="coerce")
                success = int(converted.notna().sum())
                if success / len(values) >= 0.8:
                    entry["numeric_candidate"] = {
                        "convertible_non_null": success,
                        "failed_non_null": int(len(values) - success),
                        "note": "candidate only; inspect units and sentinel values before coercion",
                    }
            counts = values.astype(str).value_counts(dropna=False).head(10)
            entry["top_values"] = [{"value": str(key), "count": int(val)} for key, val in counts.items()]
        columns.append(entry)
    key_candidates = [entry["name"] for entry in columns
                      if row_count > 0 and entry["missing_count"] == 0
                      and entry["distinct_non_null"] == row_count]
    if duplicate_mask.any():
        issues.append(f"Exact duplicate extra rows: {int(duplicate_mask.sum())}")
    if missing_rows.any():
        issues.append(f"Rows containing missing values: {int(missing_rows.sum())}")
    return {
        "rows": row_count,
        "columns_count": len(frame.columns),
        "columns": columns,
        "exact_duplicates": {
            "extra_rows": int(duplicate_mask.sum()),
            "rows_in_duplicate_sets": int(duplicate_any.sum()),
            "extra_data_rows_1_based": [int(i) + 1 for i in np.flatnonzero(duplicate_mask.to_numpy())[:MAX_LIST]],
        },
        "rows_with_missing": int(missing_rows.sum()),
        "single_column_key_candidates": key_candidates,
        "issues": issues,
    }


def markdown_summary(manifest: dict[str, Any]) -> str:
    lines = ["# Input inspection", "", f"- Status: **{manifest['status']}**",
             f"- Case ID: `{manifest.get('case_id')}`", f"- Files: {len(manifest['files'])}",
             f"- Tables: {len(manifest['tables'])}", "",
             "IQR fences and numeric-conversion candidates are screening flags, not cleaning decisions.", ""]
    for table in manifest["tables"]:
        if "error" in table:
            lines.extend([f"## {table['source']}", "", f"ERROR: {table['error']}", ""])
            continue
        audit = table["audit"]
        lines.extend([f"## {table['source']}", "",
                      f"Rows: {audit['rows']}; columns: {audit['columns_count']}; "
                      f"exact duplicate extra rows: {audit['exact_duplicates']['extra_rows']}; "
                      f"rows with missing values: {audit['rows_with_missing']}.", "",
                      "| Column | Type | Missing | Distinct |", "|---|---|---:|---:|"])
        for column in audit["columns"]:
            lines.append(f"| {column['name']} | {column['pandas_dtype']} | "
                         f"{column['missing_count']} | {column['distinct_non_null']} |")
        if audit["issues"]:
            lines.extend(["", "Screening issues:"] + [f"- {issue}" for issue in audit["issues"]])
        lines.append("")
    if manifest["errors"]:
        lines.extend(["## Errors", ""] + [f"- {error}" for error in manifest["errors"]])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input", help="Case input directory")
    parser.add_argument("--work", default="/app/work", help="Writable audit directory")
    parser.add_argument("--snapshot", default=None, help="Optional raw-input snapshot directory")
    args = parser.parse_args()
    input_root, work = Path(args.input).resolve(), Path(args.work).resolve()
    if not input_root.is_dir():
        parser.error(f"Input directory does not exist: {input_root}")
    work.mkdir(parents=True, exist_ok=True)
    case_path, task_path = input_root / "case.json", input_root / "task.md"
    manifest: dict[str, Any] = {
        "schema_version": "1.0", "generated_utc": utc_now(), "input_root": str(input_root),
        "status": "success", "case_id": None, "output_contract": None,
        "files": [], "tables": [], "errors": [], "software": {
            "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
        },
    }
    try:
        with case_path.open(encoding="utf-8") as handle:
            case = json.load(handle)
        manifest["case_id"] = case.get("case_id", case.get("id")) if isinstance(case, dict) else None
        manifest["case_top_level_keys"] = sorted(case) if isinstance(case, dict) else []
        manifest["output_contract"] = case.get("output_contract") if isinstance(case, dict) else None
        manifest["case_sha256"] = sha256_file(case_path)
    except (OSError, json.JSONDecodeError) as exc:
        manifest["errors"].append(f"Cannot parse {case_path}: {exc}")
    if not task_path.is_file():
        manifest["errors"].append(f"Required task file is missing: {task_path}")
    else:
        manifest["task_sha256"] = sha256_file(task_path)

    files = sorted(path for path in input_root.rglob("*") if path.is_file() and not path.is_symlink())
    for path in files:
        relative = path.relative_to(input_root)
        record = {"path": str(relative), "bytes": path.stat().st_size, "sha256": sha256_file(path),
                  "suffix": path.suffix.lower()}
        manifest["files"].append(record)
        if args.snapshot:
            destination = Path(args.snapshot).resolve() / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
        if path.name in {"case.json", "task.md"} or path.suffix.lower() not in DATA_SUFFIXES:
            continue
        base_source = str(relative)
        try:
            datasets: list[tuple[str, pd.DataFrame, dict[str, Any]]] = []
            suffix = path.suffix.lower()
            if suffix in SQLITE_SUFFIXES:
                datasets, sqlite_meta = sqlite_inventory(path)
                record["sqlite"] = sqlite_meta
            elif suffix in {".xlsx", ".xls"}:
                sheets = pd.read_excel(path, sheet_name=None, keep_default_na=False)
                datasets = [(str(name), frame, {"sheet": str(name)}) for name, frame in sheets.items()]
            elif suffix in {".json", ".jsonl"}:
                frame, meta = read_json_table(path)
                datasets = [("json", frame, meta)]
            else:
                frame, meta = read_delimited(path)
                datasets = [("table", frame, meta)]
            if not datasets:
                manifest["errors"].append(f"No data tables found in {base_source}")
            for label, frame, meta in datasets:
                source = base_source if label in {"table", "json"} else f"{base_source}::{label}"
                manifest["tables"].append({"source": source, "read_metadata": json_safe(meta),
                                           "audit": audit_frame(frame)})
        except NotTabularJSON as exc:
            record["skipped_non_tabular_json"] = str(exc)
        except Exception as exc:  # Preserve partial evidence for diagnosis.
            error = f"{base_source}: {type(exc).__name__}: {exc}"
            manifest["errors"].append(error)
            manifest["tables"].append({"source": base_source, "error": error})
    if manifest["errors"]:
        manifest["status"] = "partial"
    manifest["finished_utc"] = utc_now()
    with (work / "inspection.json").open("w", encoding="utf-8") as handle:
        json.dump(json_safe(manifest), handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    (work / "inspection.md").write_text(markdown_summary(manifest), encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "files": len(manifest["files"]),
                      "tables": len(manifest["tables"]), "errors": len(manifest["errors"]),
                      "inspection": str(work / "inspection.json")}, ensure_ascii=False))
    return 2 if manifest["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
