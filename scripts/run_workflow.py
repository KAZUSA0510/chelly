#!/usr/bin/env python3
"""Execute an explicit, versioned scientific tabular-analysis plan.

The plan controls every cleaning operation. The script preserves row lineage and
value changes, computes analyses, writes figure source data, and emits machine-
readable results. Screening rules never silently delete observations.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import sqlite3
import sys
import traceback
import warnings
from datetime import datetime, timezone
from typing import Any

os.environ.setdefault("MPLBACKEND", "Agg")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy
from scipy import stats


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if value is pd.NA or value is pd.NaT:
        return None
    return value


def nonfinite_paths(value: Any, path: str = "analysis") -> list[str]:
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in nonfinite_paths(item, f"{path}.{key}")]
    if isinstance(value, (list, tuple)):
        return [found for index, item in enumerate(value) for found in nonfinite_paths(item, f"{path}[{index}]")]
    if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
        return [path]
    return []


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(json_safe(payload), handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def read_json_source(path: Path, encoding: str) -> tuple[pd.DataFrame, str]:
    text = path.read_text(encoding=encoding)
    if path.suffix.lower() == ".jsonl":
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
        return pd.DataFrame(records), "jsonl"
    payload = json.loads(text)
    if isinstance(payload, list):
        return pd.json_normalize(payload), "array"
    if isinstance(payload, dict):
        for key in ("records", "data", "rows"):
            if key in payload and isinstance(payload[key], list):
                return pd.json_normalize(payload[key]), f"object.{key}"
        if payload and all(isinstance(value, (list, tuple)) for value in payload.values()):
            return pd.DataFrame(payload), "column_mapping"
        if payload and all(not isinstance(value, (dict, list, tuple)) for value in payload.values()):
            return pd.DataFrame([payload]), "single_flat_object"
        raise ValueError("Nested JSON object has no records/data/rows array; provide a documented table-shaped JSON source")
    raise ValueError("JSON root is not an object or array")


def resolve_input(input_root: Path, supplied: str) -> Path:
    path = Path(supplied)
    resolved = (input_root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(input_root)
    except ValueError as exc:
        raise ValueError(f"Source must be inside the input directory: {supplied}") from exc
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    return resolved


def read_source(source: dict[str, Any], input_root: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    path = resolve_input(input_root, source["path"])
    suffix = path.suffix.lower()
    metadata: dict[str, Any] = {"path": str(path), "sha256": sha256_file(path)}
    if "sql" in source:
        statement = source["sql"].strip()
        if not re.match(r"^(select|with)\b", statement, flags=re.IGNORECASE):
            raise ValueError("Only a single read-only SELECT/WITH query is allowed")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            frame = pd.read_sql_query(statement, connection)
        finally:
            connection.close()
        metadata["sql"] = statement
        metadata["read_only"] = True
        return frame, metadata
    if "sqlite_table" in source:
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            table = str(source["sqlite_table"])
            frame = pd.read_sql_query(f"SELECT * FROM {quote_identifier(table)}", connection)
        finally:
            connection.close()
        metadata["sqlite_table"] = table
        metadata["read_only"] = True
        return frame, metadata
    encoding = source.get("encoding", "utf-8-sig")
    if suffix in {".xlsx", ".xls"}:
        frame = pd.read_excel(path, sheet_name=source.get("sheet", 0), keep_default_na=False)
        metadata["sheet"] = source.get("sheet", 0)
        metadata["keep_default_na"] = False
        return frame, metadata
    if suffix in {".json", ".jsonl"}:
        frame, json_shape = read_json_source(path, encoding)
        metadata.update({"encoding": encoding, "json_shape": json_shape})
        return frame, metadata
    separator = source.get("separator", "\t" if suffix == ".tsv" else ",")
    if not isinstance(separator, str) or len(separator) != 1:
        raise ValueError("Delimited source separator must be one character")
    has_header = source.get("has_header", suffix != ".data")
    if not isinstance(has_header, bool):
        raise ValueError("source has_header must be true or false")
    column_names = source.get("column_names")
    if has_header and column_names is not None:
        raise ValueError("column_names is only valid with has_header=false; use a documented rename operation in custom code")
    if not has_header:
        if not isinstance(column_names, list) or not column_names or not all(isinstance(name, str) and name for name in column_names):
            raise ValueError("Headerless input requires non-empty source column_names from the actual data dictionary")
        if len(set(column_names)) != len(column_names):
            raise ValueError("source column_names must be unique")
    else:
        with path.open("r", encoding=encoding, newline="") as handle:
            header = next(csv.reader(handle, delimiter=separator), [])
        duplicated_headers = sorted({name for name in header if header.count(name) > 1})
        if duplicated_headers:
            raise ValueError(f"Duplicate input column names require an explicit source repair: {duplicated_headers}")
    frame = pd.read_csv(path, encoding=encoding, sep=separator, keep_default_na=False,
                        header=0 if has_header else None)
    if not has_header:
        if len(frame.columns) != len(column_names):
            raise ValueError(f"Data dictionary supplies {len(column_names)} names but file has {len(frame.columns)} columns")
        frame.columns = column_names
    metadata.update({"encoding": encoding, "separator": separator, "keep_default_na": False,
                     "has_header": has_header, "column_names_from_dictionary": column_names if not has_header else None})
    return frame, metadata


def value_key(value: Any) -> tuple[str, Any]:
    if pd.isna(value):
        return ("missing", None)
    if isinstance(value, (np.generic,)):
        value = value.item()
    return (type(value).__name__, value)


def row_key(row: pd.Series) -> tuple[Any, ...]:
    return tuple(value_key(value) for value in row)


def categorical_keys_and_labels(series: pd.Series):
    """Preserve type-distinct categories and disambiguate colliding display labels."""
    keys = series.map(value_key)
    first_by_key = {}
    for key, value in zip(keys, series):
        if key not in first_by_key:
            first_by_key[key] = value
    base_labels = {key: str(value) for key, value in first_by_key.items()}
    base_counts = {}
    for label in base_labels.values():
        base_counts[label] = base_counts.get(label, 0) + 1
    labels = {}
    for key, value in first_by_key.items():
        base = base_labels[key]
        labels[key] = (f"{value!r} [{value_key(value)[0]}]" if base_counts[base] > 1 else base)
    return keys, labels, first_by_key


class CleaningState:
    def __init__(self, raw: pd.DataFrame):
        self.raw = raw.copy()
        self.raw.columns = [str(column) for column in self.raw.columns]
        self.frame = self.raw.copy()
        self.frame.insert(0, "source_row_1_based", np.arange(1, len(self.frame) + 1))
        self.lineage = pd.DataFrame({
            "source_row_1_based": np.arange(1, len(self.frame) + 1),
            "status": "retained",
            "dropped_at_operation": pd.Series([None] * len(self.frame), dtype=object),
            "reason": pd.Series([None] * len(self.frame), dtype=object),
        })
        self.changes: list[dict[str, Any]] = []
        self.excluded: list[pd.DataFrame] = []
        self.operations: list[dict[str, Any]] = []

    def record_changes(self, before: pd.DataFrame, after: pd.DataFrame,
                       columns: list[str], operation: int, rule: str) -> None:
        for column in columns:
            if column not in before or column not in after:
                continue
            left, right = before[column], after[column]
            unequal = ~((left == right) | (left.isna() & right.isna()))
            for index in before.index[unequal.fillna(True)]:
                self.changes.append({
                    "source_row_1_based": int(before.at[index, "source_row_1_based"]),
                    "operation": operation, "column": column, "rule": rule,
                    "old_value": json_safe(left.at[index]), "new_value": json_safe(right.at[index]),
                })

    def drop(self, mask: pd.Series, operation: int, reason: str) -> list[int]:
        mask = mask.reindex(self.frame.index).fillna(False).astype(bool)
        indices = list(self.frame.index[mask])
        source_rows = [int(self.frame.at[index, "source_row_1_based"]) for index in indices]
        if indices:
            excluded = self.frame.loc[indices].copy()
            excluded["dropped_at_operation"] = operation
            excluded["reason"] = reason
            self.excluded.append(excluded)
            lineage_mask = self.lineage["source_row_1_based"].isin(source_rows)
            self.lineage.loc[lineage_mask, "status"] = "dropped"
            self.lineage.loc[lineage_mask, "dropped_at_operation"] = operation
            self.lineage.loc[lineage_mask, "reason"] = reason
            self.frame = self.frame.loc[~mask].copy()
        return source_rows

    def apply(self, operations: list[dict[str, Any]]) -> None:
        for number, rule in enumerate(operations, start=1):
            operation = str(rule.get("op", ""))
            before_rows = len(self.frame)
            detail: dict[str, Any] = {}
            before = self.frame.copy(deep=True)
            if operation == "strip_strings":
                columns = rule.get("columns") or [c for c in self.frame.columns
                                                  if c != "source_row_1_based" and self.frame[c].dtype == object]
                for column in columns:
                    self.frame[column] = self.frame[column].map(
                        lambda value: value.strip() if isinstance(value, str) else value)
                self.record_changes(before, self.frame, columns, number, "strip leading/trailing whitespace")
                detail["columns"] = columns
            elif operation == "replace_missing":
                columns = rule.get("columns") or [c for c in self.frame.columns if c != "source_row_1_based"]
                tokens = rule.get("tokens", [])
                if not isinstance(tokens, list) or not tokens:
                    raise ValueError("replace_missing requires a non-empty tokens list")
                self.frame[columns] = self.frame[columns].replace(tokens, np.nan)
                self.record_changes(before, self.frame, columns, number, f"exact tokens to missing: {tokens}")
                detail.update({"columns": columns, "tokens": tokens})
            elif operation == "coerce_numeric":
                columns = rule["columns"]
                on_error = rule.get("on_error", "fail")
                if on_error not in {"fail", "set_missing"}:
                    raise ValueError("coerce_numeric on_error must be 'fail' or 'set_missing'")
                failed: dict[str, list[int]] = {}
                nonfinite: dict[str, list[int]] = {}
                for column in columns:
                    original_non_missing = self.frame[column].notna()
                    converted = pd.to_numeric(self.frame[column], errors="coerce")
                    nonfinite_mask = pd.Series(
                        converted.notna().to_numpy() & ~np.isfinite(converted.to_numpy(dtype=float, na_value=np.nan)),
                        index=self.frame.index)
                    failure_mask = original_non_missing & (converted.isna() | nonfinite_mask)
                    if failure_mask.any():
                        failed[column] = [int(x) for x in self.frame.loc[failure_mask, "source_row_1_based"]]
                    if nonfinite_mask.any():
                        nonfinite[column] = [int(x) for x in self.frame.loc[nonfinite_mask, "source_row_1_based"]]
                    self.frame[column] = converted.mask(nonfinite_mask)
                if failed and on_error == "fail":
                    raise ValueError(f"Numeric conversion/non-finite validation failed at operation {number}: {failed}")
                self.record_changes(before, self.frame, columns, number, f"numeric coercion; on_error={on_error}")
                detail.update({"columns": columns, "on_error": on_error, "failed_source_rows": failed,
                               "nonfinite_source_rows": nonfinite})
            elif operation == "drop_exact_duplicates":
                columns = rule.get("columns") or [c for c in self.frame.columns if c != "source_row_1_based"]
                first_by_key: dict[tuple[Any, ...], int] = {}
                duplicate_rows, duplicate_of = [], {}
                for _, row in self.frame.iterrows():
                    key = row_key(row[columns])
                    source_row = int(row["source_row_1_based"])
                    if key in first_by_key:
                        duplicate_rows.append(source_row)
                        duplicate_of[str(source_row)] = first_by_key[key]
                    else:
                        first_by_key[key] = source_row
                mask = self.frame["source_row_1_based"].isin(duplicate_rows)
                self.drop(mask, number, f"exact duplicate on {columns}; kept first occurrence")
                detail.update({"columns": columns, "dropped_source_rows": duplicate_rows,
                               "duplicate_of": duplicate_of})
            elif operation == "drop_missing":
                columns = rule["columns"]
                mask = self.frame[columns].isna().any(axis=1)
                dropped = self.drop(mask, number, f"missing in any of {columns}")
                detail.update({"columns": columns, "dropped_source_rows": dropped})
            elif operation == "impute_missing":
                columns = rule["columns"] if "columns" in rule else [rule["column"]]
                strategy = rule.get("strategy", "constant")
                group_by = rule.get("group_by", [])
                values: dict[str, Any] = {}
                for column in columns:
                    if group_by:
                        if strategy not in {"mean", "median", "mode"}:
                            raise ValueError("Grouped imputation supports mean, median, or mode")
                        def fill_group(series: pd.Series) -> pd.Series:
                            if strategy == "mean":
                                statistic = series.mean()
                            elif strategy == "median":
                                statistic = series.median()
                            else:
                                modes = series.mode(dropna=True)
                                statistic = modes.iloc[0] if len(modes) else np.nan
                            return series.fillna(statistic)
                        self.frame[column] = self.frame.groupby(group_by, dropna=False)[column].transform(fill_group)
                        values[column] = "group-specific; recorded per changed row"
                    else:
                        if strategy == "constant":
                            if "value" not in rule:
                                raise ValueError("constant imputation requires value")
                            statistic = rule["value"]
                        elif strategy == "mean":
                            statistic = self.frame[column].mean()
                        elif strategy == "median":
                            statistic = self.frame[column].median()
                        elif strategy == "mode":
                            modes = self.frame[column].mode(dropna=True)
                            statistic = modes.iloc[0] if len(modes) else np.nan
                        else:
                            raise ValueError(f"Unsupported imputation strategy: {strategy}")
                        self.frame[column] = self.frame[column].fillna(statistic)
                        values[column] = json_safe(statistic)
                self.record_changes(before, self.frame, columns, number,
                                    f"impute_missing strategy={strategy}; group_by={group_by}")
                detail.update({"columns": columns, "strategy": strategy, "group_by": group_by,
                               "statistics": values,
                               "remaining_missing": {c: int(self.frame[c].isna().sum()) for c in columns}})
            elif operation == "range_rule":
                column = rule["column"]
                numeric = pd.to_numeric(self.frame[column], errors="coerce")
                mask = pd.Series(False, index=self.frame.index)
                if "min" in rule:
                    mask |= numeric < rule["min"] if rule.get("include_min", True) else numeric <= rule["min"]
                if "max" in rule:
                    mask |= numeric > rule["max"] if rule.get("include_max", True) else numeric >= rule["max"]
                mask |= numeric.isna() & self.frame[column].notna() if rule.get("flag_non_numeric", True) else False
                action = rule.get("action", "flag")
                label = rule.get("label", f"outside [{rule.get('min')}, {rule.get('max')}]")
                if action == "drop":
                    dropped = self.drop(mask, number, f"{column}: {label}")
                    detail["dropped_source_rows"] = dropped
                elif action == "flag":
                    flag_column = rule.get("flag_column", f"flag_range__{column}")
                    self.frame[flag_column] = mask
                    detail["flag_column"] = flag_column
                    detail["flagged_source_rows"] = [int(x) for x in self.frame.loc[mask, "source_row_1_based"]]
                else:
                    raise ValueError("range_rule action must be 'flag' or 'drop'")
                detail.update({"column": column, "action": action, "label": label})
            else:
                raise ValueError(f"Unsupported cleaning operation {operation!r} at position {number}")
            self.operations.append({"operation": number, "rule": rule, "rows_before": before_rows,
                                    "rows_after": len(self.frame), "detail": detail})


def holm_adjust(p_values: list[float | None]) -> list[float | None]:
    valid = [(index, float(value)) for index, value in enumerate(p_values)
             if value is not None and math.isfinite(float(value))]
    adjusted: list[float | None] = [None] * len(p_values)
    valid.sort(key=lambda item: item[1])
    running = 0.0
    total = len(valid)
    for rank, (index, value) in enumerate(valid):
        running = max(running, min(1.0, (total - rank) * value))
        adjusted[index] = running
    return adjusted


def hedges_g(first: pd.Series, second: pd.Series) -> float | None:
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        return None
    pooled_df = n1 + n2 - 2
    pooled_var = ((n1 - 1) * first.var(ddof=1) + (n2 - 1) * second.var(ddof=1)) / pooled_df
    if pooled_var <= 0:
        return None
    correction = 1 - 3 / (4 * pooled_df - 1)
    return float(correction * (first.mean() - second.mean()) / math.sqrt(pooled_var))


def welch_t(first: pd.Series, second: pd.Series, alpha: float = 0.05) -> dict[str, Any]:
    if not 0 < alpha < 1:
        raise ValueError("alpha must be strictly between 0 and 1")
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        raise ValueError("Welch t-test requires at least two observations per group")
    v1, v2 = first.var(ddof=1), second.var(ddof=1)
    variance_term = v1 / n1 + v2 / n2
    if not math.isfinite(variance_term) or variance_term <= 0:
        raise ValueError("Welch t-test is undefined when both groups have zero variance")
    result = stats.ttest_ind(first, second, equal_var=False, nan_policy="omit")
    denominator = (v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1)
    degrees = variance_term ** 2 / denominator if denominator > 0 else None
    difference = float(first.mean() - second.mean())
    interval = [None, None]
    if degrees and variance_term >= 0:
        half = stats.t.ppf(1 - alpha / 2, degrees) * math.sqrt(variance_term)
        interval = [difference - half, difference + half]
    return {"test": "Welch independent-samples t-test", "statistic": float(result.statistic),
            "df": degrees, "p_value": float(result.pvalue), "mean_difference_first_minus_second": difference,
            "difference_ci": interval, "confidence_level": 1 - alpha, "hedges_g": hedges_g(first, second)}


def mann_whitney(first: pd.Series, second: pd.Series) -> dict[str, Any]:
    if len(first) < 1 or len(second) < 1:
        raise ValueError("Mann-Whitney requires at least one observation per group")
    result = stats.mannwhitneyu(first, second, alternative="two-sided", method="auto")
    rank_biserial = 2 * float(result.statistic) / (len(first) * len(second)) - 1
    return {"test": "Mann-Whitney U (two-sided)", "statistic": float(result.statistic),
            "p_value": float(result.pvalue), "rank_biserial_first_minus_second": rank_biserial}


def welch_anova(groups: list[pd.Series]) -> dict[str, Any]:
    sizes = np.array([len(group) for group in groups], dtype=float)
    means = np.array([group.mean() for group in groups], dtype=float)
    variances = np.array([group.var(ddof=1) for group in groups], dtype=float)
    if np.any(sizes < 2) or np.any(variances <= 0):
        raise ValueError("Welch ANOVA requires at least two observations and nonzero variance in every group")
    k = len(groups)
    weights = sizes / variances
    weight_sum = weights.sum()
    weighted_mean = np.sum(weights * means) / weight_sum
    correction = np.sum((1 - weights / weight_sum) ** 2 / (sizes - 1))
    numerator = np.sum(weights * (means - weighted_mean) ** 2) / (k - 1)
    statistic = numerator / (1 + 2 * (k - 2) * correction / (k ** 2 - 1))
    df2 = (k ** 2 - 1) / (3 * correction)
    return {"test": "Welch heteroscedastic one-way ANOVA", "statistic": float(statistic),
            "df1": k - 1, "df2": float(df2), "p_value": float(stats.f.sf(statistic, k - 1, df2)),
            "effect_size_note": "Use group summaries and pairwise Hedges g; no omega squared is reported for Welch ANOVA"}


def group_compare(frame: pd.DataFrame, spec: dict[str, Any]) -> tuple[dict[str, Any], pd.DataFrame]:
    group_column = spec["group"]
    outcomes = spec["outcomes"]
    if not outcomes:
        raise ValueError("compare_groups requires at least one outcome")
    alpha = float(spec.get("alpha", 0.05))
    if not 0 < alpha < 1:
        raise ValueError("alpha must be strictly between 0 and 1")
    requested = spec.get("test", "welch_auto")
    pairwise_requested = bool(spec.get("pairwise", True))
    results = []
    summary_rows = []
    pairwise_pending = []
    for outcome in outcomes:
        selected = [group_column, outcome] + (["source_row_1_based"] if "source_row_1_based" in frame else [])
        base = frame[selected].copy()
        numeric = pd.to_numeric(base[outcome], errors="coerce")
        invalid_mask = base[outcome].notna() & numeric.isna()
        nonfinite_mask = pd.Series(
            numeric.notna().to_numpy() & ~np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan)),
            index=base.index)
        if invalid_mask.any() or nonfinite_mask.any():
            problem_mask = invalid_mask | nonfinite_mask
            source_rows = ([int(x) for x in base.loc[problem_mask, "source_row_1_based"]]
                           if "source_row_1_based" in base else [int(x) + 1 for x in np.flatnonzero(problem_mask)])
            results.append({"outcome": outcome, "group_column": group_column,
                            "error": "Non-numeric or non-finite outcome values require an explicit cleaning decision",
                            "affected_source_rows": source_rows})
            continue
        missing_count = int(base[[group_column, outcome]].isna().any(axis=1).sum())
        subset = base.dropna(subset=[group_column, outcome]).copy()
        subset[outcome] = numeric.loc[subset.index]
        group_keys, group_labels, first_group_values = categorical_keys_and_labels(subset[group_column])
        unique_group_keys = list(group_keys.drop_duplicates())
        names = [group_labels[key] for key in unique_group_keys]
        groups = [subset.loc[group_keys.map(lambda current, target=key: current == target), outcome].astype(float)
                  for key in unique_group_keys]
        group_types = [value_key(first_group_values[key])[0] for key in unique_group_keys]
        for name, values in zip(names, groups):
            summary_rows.append({"outcome": outcome, "group": name, "n": len(values),
                                 "mean": values.mean(), "std_sample": values.std(ddof=1),
                                 "median": values.median(), "q1": values.quantile(0.25),
                                 "q3": values.quantile(0.75)})
        entry: dict[str, Any] = {"outcome": outcome, "group_column": group_column,
                                 "groups": names, "group_value_types": group_types,
                                 "n": [len(group) for group in groups],
                                 "missing_group_or_outcome_rows_excluded": missing_count}
        if len(groups) < 2:
            entry["error"] = "At least two observed groups are required"
            results.append(entry)
            continue
        normality = {}
        for name, values in zip(names, groups):
            if 3 <= len(values) <= 5000 and values.nunique() > 1:
                test = stats.shapiro(values)
                normality[name] = {"statistic": float(test.statistic), "p_value": float(test.pvalue)}
            elif values.nunique() <= 1:
                normality[name] = {"status": "not computed; group is constant"}
            else:
                normality[name] = {"status": "not computed; Shapiro requires 3 <= n <= 5000"}
        entry["shapiro_by_group"] = normality
        all_values = pd.concat(groups)
        if all(len(group) >= 2 for group in groups):
            if any(group.var(ddof=1) > 0 for group in groups):
                levene = stats.levene(*groups, center="median")
                if math.isfinite(float(levene.statistic)) and math.isfinite(float(levene.pvalue)):
                    entry["levene_median_centered"] = {"statistic": float(levene.statistic), "p_value": float(levene.pvalue)}
                else:
                    entry["levene_median_centered"] = {"status": "undefined for these group distributions"}
            else:
                entry["levene_median_centered"] = {"status": "not computed; every group has zero within-group variance"}
        try:
            test_name = requested
            if requested == "welch_auto":
                test_name = "welch" if len(groups) == 2 else "welch_anova"
            if test_name == "welch" and len(groups) == 2:
                entry.update(welch_t(groups[0], groups[1], alpha=alpha))
            elif test_name == "student" and len(groups) == 2:
                test = stats.ttest_ind(groups[0], groups[1], equal_var=True)
                entry.update({"test": "Student independent-samples t-test", "statistic": float(test.statistic),
                              "df": len(groups[0]) + len(groups[1]) - 2, "p_value": float(test.pvalue),
                              "mean_difference_first_minus_second": float(groups[0].mean() - groups[1].mean()),
                              "hedges_g": hedges_g(groups[0], groups[1])})
            elif test_name == "mann_whitney" and len(groups) == 2:
                entry.update(mann_whitney(groups[0], groups[1]))
            elif test_name == "welch_anova":
                entry.update(welch_anova(groups) if len(groups) > 2 else welch_t(groups[0], groups[1], alpha=alpha))
            elif test_name == "anova":
                test = stats.f_oneway(*groups)
                between = sum(len(group) * (group.mean() - all_values.mean()) ** 2 for group in groups)
                total = ((all_values - all_values.mean()) ** 2).sum()
                entry.update({"test": "Classical one-way ANOVA", "statistic": float(test.statistic),
                              "df1": len(groups) - 1, "df2": len(all_values) - len(groups),
                              "p_value": float(test.pvalue), "eta_squared": float(between / total) if total > 0 else None})
            elif test_name == "kruskal":
                test = stats.kruskal(*groups)
                epsilon = max(0.0, (float(test.statistic) - len(groups) + 1) / (len(all_values) - len(groups)))
                entry.update({"test": "Kruskal-Wallis rank test", "statistic": float(test.statistic),
                              "df": len(groups) - 1, "p_value": float(test.pvalue), "epsilon_squared": epsilon})
            else:
                raise ValueError(f"Test {requested!r} is invalid for {len(groups)} groups")
            for metric in ("statistic", "p_value"):
                if metric in entry and not math.isfinite(float(entry[metric])):
                    raise ValueError(f"{test_name} produced an undefined {metric}; inspect group sizes and variance")
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["alpha"] = alpha
        entry["interpretation_guard"] = "A nonsignificant p-value does not establish equivalence; report effect size and interval."
        results.append(entry)
        if pairwise_requested and len(groups) > 2:
            for first in range(len(groups)):
                for second in range(first + 1, len(groups)):
                    try:
                        pair = (mann_whitney(groups[first], groups[second]) if requested == "kruskal"
                                else welch_t(groups[first], groups[second], alpha=alpha))
                        pair.update({"outcome": outcome, "first_group": names[first], "second_group": names[second]})
                    except Exception as exc:
                        pair = {"outcome": outcome, "first_group": names[first], "second_group": names[second],
                                "error": f"{type(exc).__name__}: {exc}", "p_value": None}
                    pairwise_pending.append(pair)
    if pairwise_pending:
        adjusted = holm_adjust([pair.get("p_value") for pair in pairwise_pending])
        method_label = "Mann-Whitney" if requested == "kruskal" else "Welch"
        for pair, value in zip(pairwise_pending, adjusted):
            pair["holm_p_value_within_analysis"] = value
            pair["multiplicity_family"] = f"All pairwise {method_label} tests across outcomes in this comparison specification"
    two_group_results = [entry for entry in results if len(entry.get("groups", [])) == 2]
    if pairwise_requested and two_group_results:
        adjusted = holm_adjust([entry.get("p_value") for entry in two_group_results])
        for entry, value in zip(two_group_results, adjusted):
            entry["holm_p_value_within_analysis"] = value
            entry["multiplicity_family"] = "All primary two-group comparisons across outcomes in this comparison specification"
    return {"design": "independent groups", "requested_test": requested, "alpha": alpha,
            "results": results, "pairwise": pairwise_pending, "group_summary": summary_rows}, pd.DataFrame(summary_rows)


def correlations(frame: pd.DataFrame, spec: dict[str, Any]) -> tuple[dict[str, Any], pd.DataFrame]:
    columns = spec["columns"]
    if len(columns) < 2:
        raise ValueError("Correlation analysis requires at least two columns")
    method = spec.get("method", "pearson")
    if method not in {"pearson", "spearman"}:
        raise ValueError("correlation method must be pearson or spearman")
    rows = []
    for first in range(len(columns)):
        for second in range(first + 1, len(columns)):
            x_name, y_name = columns[first], columns[second]
            selected = [x_name, y_name] + (["source_row_1_based"] if "source_row_1_based" in frame else [])
            raw = frame[selected].copy()
            numeric = raw[[x_name, y_name]].apply(pd.to_numeric, errors="coerce")
            invalid = raw[[x_name, y_name]].notna() & numeric.isna()
            finite_array = np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
            nonfinite = numeric.notna() & ~pd.DataFrame(finite_array, index=raw.index, columns=[x_name, y_name])
            row: dict[str, Any] = {"x": x_name, "y": y_name, "method": method}
            if invalid.any(axis=None) or nonfinite.any(axis=None):
                problem = (invalid | nonfinite).any(axis=1)
                source_rows = ([int(x) for x in raw.loc[problem, "source_row_1_based"]]
                               if "source_row_1_based" in raw else [int(x) + 1 for x in np.flatnonzero(problem)])
                row.update({"error": "Non-numeric or non-finite values require an explicit cleaning decision before correlation",
                            "affected_source_rows": source_rows})
                rows.append(row)
                continue
            pair = numeric.dropna()
            row["n"] = len(pair)
            if len(pair) < 3 or pair[x_name].nunique() < 2 or pair[y_name].nunique() < 2:
                row["error"] = "At least three complete pairs and nonconstant variables are required"
            else:
                test = stats.pearsonr(pair[x_name], pair[y_name]) if method == "pearson" else stats.spearmanr(pair[x_name], pair[y_name])
                if not math.isfinite(float(test.statistic)) or not math.isfinite(float(test.pvalue)):
                    row["error"] = "Correlation produced an undefined coefficient or p-value"
                else:
                    row.update({"coefficient": float(test.statistic), "p_value": float(test.pvalue)})
                    if method == "pearson" and len(pair) > 3 and abs(test.statistic) < 1:
                        z = np.arctanh(test.statistic)
                        half = stats.norm.ppf(0.975) / math.sqrt(len(pair) - 3)
                        row["coefficient_95ci_fisher_z"] = [float(np.tanh(z - half)), float(np.tanh(z + half))]
            rows.append(row)
    adjusted = holm_adjust([row.get("p_value") for row in rows])
    for row, value in zip(rows, adjusted):
        row["holm_p_value_within_analysis"] = value
    table = pd.DataFrame(rows)
    return {"method": method, "pairwise_missing": True, "multiplicity": "Holm across all tested pairs",
            "pairs": rows}, table


def contingency(frame: pd.DataFrame, spec: dict[str, Any]) -> tuple[dict[str, Any], pd.DataFrame]:
    row_column, column_column = spec["row"], spec["column"]
    subset = frame[[row_column, column_column]].dropna()
    observed = pd.crosstab(subset[row_column], subset[column_column])
    if observed.shape[0] < 2 or observed.shape[1] < 2:
        raise ValueError("Contingency analysis requires at least a 2 by 2 observed table")
    test = stats.chi2_contingency(observed, correction=False)
    n = observed.to_numpy().sum()
    denominator = min(observed.shape) - 1
    result = {"test": "Pearson chi-square test of independence", "rows": row_column,
              "columns": column_column, "n": int(n), "statistic": float(test.statistic),
              "df": int(test.dof), "p_value": float(test.pvalue),
              "cramers_v_uncorrected": float(math.sqrt(test.statistic / (n * denominator))),
              "expected_counts": test.expected_freq.tolist(),
              "expected_below_5": int((test.expected_freq < 5).sum()),
              "complete_rows_excluded": int(len(frame) - len(subset))}
    if observed.shape == (2, 2):
        fisher = stats.fisher_exact(observed)
        odds_ratio = float(fisher.statistic)
        result["fisher_exact"] = {"odds_ratio": odds_ratio if math.isfinite(odds_ratio) else None,
                                  "p_value": float(fisher.pvalue)}
        if not math.isfinite(odds_ratio):
            result["fisher_exact"]["diagnostic"] = "A zero cell makes the sample odds ratio infinite or undefined; Fisher p-value remains defined."
    table = observed.reset_index()
    return result, table


def regression(frame: pd.DataFrame, spec: dict[str, Any], output: Path, label: str) -> tuple[dict[str, Any], pd.DataFrame]:
    outcome = spec["outcome"]
    numeric_predictors = spec.get("numeric_predictors", [])
    categorical_predictors = spec.get("categorical_predictors", [])
    predictors = numeric_predictors + categorical_predictors
    if not predictors:
        raise ValueError("Regression requires at least one numeric or categorical predictor")
    needed = [outcome] + predictors
    selected = needed + (["source_row_1_based"] if "source_row_1_based" in frame else [])
    subset = frame[selected].dropna().copy()
    y = pd.to_numeric(subset[outcome], errors="raise").to_numpy(dtype=float)
    pieces = [subset[numeric_predictors].apply(pd.to_numeric, errors="raise")]
    category_mappings = {}
    if categorical_predictors:
        labelled = pd.DataFrame(index=subset.index)
        for column in categorical_predictors:
            keys, labels, first_values = categorical_keys_and_labels(subset[column])
            labelled[column] = keys.map(labels)
            category_mappings[column] = [{"label": labels[key], "value_type": key[0],
                                          "value": json_safe(first_values[key])} for key in first_values]
        pieces.append(pd.get_dummies(labelled, drop_first=True, dtype=float))
    design = pd.concat(pieces, axis=1)
    design.insert(0, "intercept", 1.0)
    x = design.to_numpy(dtype=float)
    finite_rows = np.isfinite(x).all(axis=1) & np.isfinite(y)
    if not finite_rows.all():
        affected = subset.iloc[np.flatnonzero(~finite_rows)]
        source_rows = (affected["source_row_1_based"].astype(int).tolist()
                       if "source_row_1_based" in affected else (affected.index.to_numpy() + 1).tolist())
        raise ValueError(f"Regression requires finite outcome/predictor values; clean these source rows explicitly: {source_rows}")
    n, p = x.shape
    residual_df = n - p
    if residual_df <= 0:
        raise ValueError(f"Regression needs n > parameters; got n={n}, parameters={p}")
    beta, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    if rank < p:
        raise ValueError("Design matrix is rank deficient; remove redundant predictors or dummy levels")
    fitted = x @ beta
    residuals = y - fitted
    sse = float(residuals @ residuals)
    centered = y - y.mean()
    sst = float(centered @ centered)
    r2 = 1 - sse / sst if sst > 0 else None
    sigma2 = sse / residual_df
    xtx_inverse = np.linalg.inv(x.T @ x)
    se_type = spec.get("se_type", "HC3")
    if se_type == "HC3":
        leverage = np.sum((x @ xtx_inverse) * x, axis=1)
        scaled_residuals = residuals / np.maximum(1 - leverage, 1e-12)
        meat = x.T @ (x * scaled_residuals[:, None] ** 2)
        covariance = xtx_inverse @ meat @ xtx_inverse
    elif se_type == "classical":
        covariance = sigma2 * xtx_inverse
    else:
        raise ValueError("regression se_type must be HC3 or classical")
    standard_errors = np.sqrt(np.maximum(np.diag(covariance), 0))
    if np.any(~np.isfinite(standard_errors)) or np.any(standard_errors == 0):
        raise ValueError("Regression has undefined/zero coefficient standard errors; inspect fit, leverage, and residual degrees of freedom")
    t_values = beta / standard_errors
    p_values = 2 * stats.t.sf(np.abs(t_values), residual_df)
    critical = stats.t.ppf(0.975, residual_df)
    coefficients = []
    for index, name in enumerate(design.columns):
        coefficients.append({"term": str(name), "estimate": float(beta[index]),
                             "std_error": float(standard_errors[index]), "t": float(t_values[index]),
                             "p_value": float(p_values[index]),
                             "ci95": [float(beta[index] - critical * standard_errors[index]),
                                      float(beta[index] + critical * standard_errors[index])]})
    f_statistic = ((sst - sse) / (p - 1)) / (sse / residual_df) if p > 1 and sse > 0 else None
    result = {"outcome": outcome, "numeric_predictors": numeric_predictors,
              "categorical_predictors": categorical_predictors, "categorical_level_mapping": category_mappings,
              "n_complete": n,
              "incomplete_rows_excluded": int(len(frame) - n), "parameters": p,
              "residual_df": residual_df, "se_type": se_type, "r_squared": r2,
              "adjusted_r_squared": 1 - (1 - r2) * (n - 1) / residual_df if r2 is not None else None,
              "rmse_residual_df": math.sqrt(sigma2), "f_statistic_classical": f_statistic,
              "f_p_value_classical": float(stats.f.sf(f_statistic, p - 1, residual_df)) if f_statistic is not None else None,
              "coefficients": coefficients,
              "inference_note": "HC3 intervals are coefficient-wise; classical omnibus F is descriptive when HC3 is selected."}
    if 3 <= n <= 5000 and np.unique(residuals).size > 1:
        shapiro = stats.shapiro(residuals)
        result["residual_shapiro"] = {"statistic": float(shapiro.statistic), "p_value": float(shapiro.pvalue)}
    elif np.unique(residuals).size <= 1:
        result["residual_shapiro"] = {"status": "not computed; residuals are constant"}
    auxiliary_x = x
    auxiliary_y = residuals ** 2
    auxiliary_beta = np.linalg.lstsq(auxiliary_x, auxiliary_y, rcond=None)[0]
    auxiliary_fitted = auxiliary_x @ auxiliary_beta
    aux_total = float(((auxiliary_y - auxiliary_y.mean()) ** 2).sum())
    aux_sse = float(((auxiliary_y - auxiliary_fitted) ** 2).sum())
    aux_r2 = max(0.0, 1 - aux_sse / aux_total) if aux_total > 0 else 0.0
    result["breusch_pagan"] = {"lm": float(n * aux_r2), "df": p - 1,
                                "p_value": float(stats.chi2.sf(n * aux_r2, p - 1)),
                                "note": "Diagnostic only; HC3 coefficient inference does not require homoscedasticity."}
    predictions = pd.DataFrame({"source_row_1_based": subset["source_row_1_based"] if "source_row_1_based" in subset else subset.index + 1,
                                "observed": y, "fitted": fitted, "residual": residuals})
    predictions.to_csv(output / "tables" / f"{label}_predictions.csv", index=False)
    figure, axes = plt.subplots(1, 2, figsize=(10, 4.3))
    axes[0].scatter(fitted, residuals, alpha=0.75)
    axes[0].axhline(0, color="black", linewidth=1)
    axes[0].set(xlabel="Fitted value", ylabel="Residual", title="Residuals vs fitted")
    stats.probplot(residuals, dist="norm", plot=axes[1])
    axes[1].set_title("Normal Q-Q of residuals")
    figure.tight_layout()
    figure.savefig(output / "figures" / f"{label}_diagnostics.png", dpi=160)
    figure.savefig(output / "figures" / f"{label}_diagnostics.svg")
    plt.close(figure)
    result["predictions_csv"] = f"tables/{label}_predictions.csv"
    result["diagnostic_png"] = f"figures/{label}_diagnostics.png"
    result["diagnostic_svg"] = f"figures/{label}_diagnostics.svg"
    return result, predictions


def validated_numeric(frame: pd.DataFrame, column: str, context: str) -> pd.Series:
    original = frame[column]
    numeric = pd.to_numeric(original, errors="coerce")
    finite_mask = np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
    invalid = original.notna() & numeric.isna()
    nonfinite = numeric.notna().to_numpy() & ~finite_mask
    problem = invalid.to_numpy() | nonfinite
    if problem.any():
        source_rows = (frame.loc[problem, "source_row_1_based"].astype(int).tolist()
                       if "source_row_1_based" in frame else (np.flatnonzero(problem) + 1).tolist())
        raise ValueError(f"{context} requires numeric finite values in {column!r}; clean source rows explicitly: {source_rows}")
    return numeric


def describe(frame: pd.DataFrame, spec: dict[str, Any]) -> pd.DataFrame:
    columns = spec.get("columns") or [column for column in frame.columns
                                      if pd.api.types.is_numeric_dtype(frame[column])
                                      and column != "source_row_1_based" and not column.startswith("flag_")]
    if not columns:
        raise ValueError("Description found no numeric columns; provide valid columns or use a categorical count/summary")
    group_by = spec.get("group_by", [])
    rows = []
    groups = [(None, frame)] if not group_by else frame.groupby(group_by, dropna=False, sort=False)
    for group_name, subset in groups:
        if not isinstance(group_name, tuple):
            group_name = (group_name,)
        for column in columns:
            original = subset[column]
            numeric = pd.to_numeric(original, errors="coerce")
            finite_mask = np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
            finite = numeric[finite_mask]
            invalid_count = int((original.notna() & numeric.isna()).sum())
            nonfinite_count = int((numeric.notna().to_numpy() & ~finite_mask).sum())
            row = {key: json_safe(value) for key, value in zip(group_by, group_name)}
            with warnings.catch_warnings(), np.errstate(all="ignore"):
                warnings.simplefilter("ignore", RuntimeWarning)
                row.update({"column": column, "n_rows": len(subset), "missing": int(original.isna().sum()),
                            "invalid_non_null": invalid_count, "nonfinite": nonfinite_count,
                            "n_finite": len(finite), "mean": finite.mean(), "std_sample": finite.std(ddof=1),
                            "min": finite.min(), "q1": finite.quantile(0.25), "median": finite.median(),
                            "q3": finite.quantile(0.75), "max": finite.max()})
            metric_problems = []
            for metric in ("mean", "std_sample", "min", "q1", "median", "q3", "max"):
                value = row[metric]
                if metric == "std_sample" and len(finite) < 2:
                    row[metric] = None
                    continue
                if value is None or not math.isfinite(float(value)):
                    metric_problems.append(metric)
                    row[metric] = None
            if len(finite) == 1:
                row["note"] = "Sample standard deviation is undefined for n < 2"
            if len(finite) == 0:
                row.update({"status": "undefined", "error": "No finite numeric observations"})
            elif metric_problems:
                row.update({"status": "partial",
                            "error": f"Derived summary is undefined/non-finite despite finite inputs: {metric_problems}"})
            elif invalid_count or nonfinite_count:
                row.update({"status": "partial", "error": "Summary excludes invalid/non-finite values; clean them explicitly before inferential use"})
            else:
                row["status"] = "success"
            rows.append(row)
    return pd.DataFrame(rows)


def save_figure(figure: plt.Figure, output: Path, name: str, source: pd.DataFrame) -> dict[str, str]:
    figure.tight_layout()
    png, svg = output / "figures" / f"{name}.png", output / "figures" / f"{name}.svg"
    data_path = output / "tables" / f"{name}_source.csv"
    figure.savefig(png, dpi=160)
    figure.savefig(svg)
    plt.close(figure)
    source.to_csv(data_path, index=False)
    return {"png": f"figures/{name}.png", "svg": f"figures/{name}.svg",
            "source_data": f"tables/{name}_source.csv"}


def make_figure(frame: pd.DataFrame, spec: dict[str, Any], output: Path, name: str) -> dict[str, str]:
    kind = spec["type"]
    title = spec.get("title", "")
    if kind == "histogram":
        column = spec["column"]
        source = frame[["source_row_1_based", column]].copy() if "source_row_1_based" in frame else frame[[column]].copy()
        figure, axis = plt.subplots(figsize=(6.4, 4.4))
        values = validated_numeric(frame, column, "Histogram").dropna()
        if values.empty:
            raise ValueError("Histogram has no finite numeric observations")
        axis.hist(values, bins=spec.get("bins", 20), edgecolor="white", alpha=0.85)
        axis.set(xlabel=spec.get("xlabel", column), ylabel="Count", title=title)
    elif kind == "boxplot":
        outcome, group = spec["outcome"], spec["group"]
        numeric = validated_numeric(frame, outcome, "Boxplot")
        source = frame[[group]].copy()
        source[outcome] = numeric
        source = source.dropna()
        group_keys, group_labels, first_group_values = categorical_keys_and_labels(source[group])
        unique_group_keys = list(group_keys.drop_duplicates())
        names = [group_labels[key] for key in unique_group_keys]
        groups = [source.loc[group_keys.map(lambda current, target=key: current == target), outcome]
                  for key in unique_group_keys]
        source["group_display"] = group_keys.map(group_labels)
        source["group_value_type"] = group_keys.map(lambda key: key[0])
        if len(groups) < 1 or any(values.empty for values in groups):
            raise ValueError("Boxplot has no complete numeric observations in at least one group")
        figure, axis = plt.subplots(figsize=(max(6.4, len(names) * 1.4), 4.6))
        axis.boxplot(groups, tick_labels=names, showmeans=True)
        if spec.get("show_points", True):
            rng = np.random.default_rng(2026)
            for index, values in enumerate(groups, start=1):
                jitter = rng.uniform(-0.08, 0.08, len(values))
                axis.scatter(np.full(len(values), index) + jitter, values, s=18, alpha=0.55)
        axis.set(xlabel=spec.get("xlabel", group), ylabel=spec.get("ylabel", outcome), title=title)
    elif kind == "scatter":
        x_name, y_name = spec["x"], spec["y"]
        columns = [x_name, y_name] + ([spec["group"]] if "group" in spec else [])
        source = frame[columns].copy()
        source[x_name] = validated_numeric(frame, x_name, "Scatterplot")
        source[y_name] = validated_numeric(frame, y_name, "Scatterplot")
        source = source.dropna()
        if source.empty:
            raise ValueError("Scatterplot has no complete numeric observations")
        figure, axis = plt.subplots(figsize=(6.4, 4.6))
        if "group" in spec:
            group_keys, group_labels, _ = categorical_keys_and_labels(source[spec["group"]])
            source["group_display"] = group_keys.map(group_labels)
            source["group_value_type"] = group_keys.map(lambda key: key[0])
            for label, subset in source.groupby("group_display", sort=False):
                axis.scatter(subset[x_name], subset[y_name], label=str(label), alpha=0.7)
            axis.legend(title=spec["group"])
        else:
            axis.scatter(source[x_name], source[y_name], alpha=0.7)
        if spec.get("regression_line", False):
            x = pd.to_numeric(source[x_name], errors="coerce").to_numpy(dtype=float)
            y = pd.to_numeric(source[y_name], errors="coerce").to_numpy(dtype=float)
            finite = np.isfinite(x) & np.isfinite(y)
            if finite.sum() >= 2 and len(np.unique(x[finite])) > 1:
                slope, intercept = np.polyfit(x[finite], y[finite], 1)
                grid = np.linspace(x[finite].min(), x[finite].max(), 100)
                axis.plot(grid, intercept + slope * grid, color="black", linewidth=1.2)
        axis.set(xlabel=spec.get("xlabel", x_name), ylabel=spec.get("ylabel", y_name), title=title)
    elif kind == "correlation_heatmap":
        columns = spec["columns"]
        method = spec.get("method", "pearson")
        numeric = pd.DataFrame({column: validated_numeric(frame, column, "Correlation heatmap")
                                for column in columns})
        matrix = numeric.corr(method=method)
        matrix_values = matrix.to_numpy(dtype=float)
        if not np.isfinite(matrix_values).all():
            undefined_columns = matrix.columns[~np.isfinite(matrix_values).all(axis=0)].astype(str).tolist()
            raise ValueError(f"Correlation heatmap is undefined; inspect constant columns or insufficient complete pairs: {undefined_columns}")
        source = matrix.reset_index().rename(columns={"index": "column"})
        size = max(5.5, len(columns) * 0.65)
        figure, axis = plt.subplots(figsize=(size, size * 0.86))
        image = axis.imshow(matrix, vmin=-1, vmax=1, cmap="coolwarm")
        axis.set_xticks(range(len(columns)), labels=columns, rotation=60, ha="right")
        axis.set_yticks(range(len(columns)), labels=columns)
        if len(columns) <= 12:
            for row in range(len(columns)):
                for column in range(len(columns)):
                    value = matrix.iloc[row, column]
                    axis.text(column, row, "" if pd.isna(value) else f"{value:.2f}",
                              ha="center", va="center", fontsize=8)
        figure.colorbar(image, ax=axis, label=f"{method} correlation")
        axis.set_title(title)
    elif kind == "missingness":
        columns = spec.get("columns") or [column for column in frame.columns if column != "source_row_1_based"]
        percentages = frame[columns].isna().mean() * 100
        source = percentages.rename("missing_percent").reset_index().rename(columns={"index": "column"})
        figure, axis = plt.subplots(figsize=(max(6.4, len(columns) * 0.55), 4.4))
        axis.bar(source["column"], source["missing_percent"])
        axis.set(ylabel="Missing values (%)", title=title, ylim=(0, 100))
        axis.tick_params(axis="x", rotation=60)
    elif kind == "category_counts":
        column = spec["column"]
        source = frame[column].value_counts(dropna=False).rename("count").reset_index()
        source.columns = [column, "count"]
        source[column] = source[column].astype(str)
        figure, axis = plt.subplots(figsize=(max(6.4, len(source) * 0.6), 4.4))
        axis.bar(source[column], source["count"])
        axis.set(xlabel=column, ylabel="Count", title=title)
        axis.tick_params(axis="x", rotation=45)
    else:
        raise ValueError(f"Unsupported figure type: {kind}")
    return save_figure(figure, output, name, source)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="UTF-8 analysis plan JSON")
    parser.add_argument("--input", default="/input", help="Trusted case input root")
    parser.add_argument("--output", default="/app/output", help="Result artifact directory")
    args = parser.parse_args()
    plan_path, input_root, output = Path(args.plan).resolve(), Path(args.input).resolve(), Path(args.output).resolve()
    for directory in (output / "data", output / "tables", output / "figures", output / "evidence"):
        directory.mkdir(parents=True, exist_ok=True)
    started = utc_now()
    log: dict[str, Any] = {"status": "running", "started_utc": started, "plan": str(plan_path),
                           "script_sha256": sha256_file(Path(__file__).resolve()),
                           "software": {"python": platform.python_version(), "numpy": np.__version__,
                                        "pandas": pd.__version__, "scipy": scipy.__version__,
                                        "matplotlib": matplotlib.__version__},
                           "warnings": [], "analysis_errors": [], "figure_errors": []}
    try:
        plan_bytes = plan_path.read_bytes()
        plan = json.loads(plan_bytes)
        if plan.get("schema_version") != "1.0":
            raise ValueError("Plan schema_version must be '1.0'")
        log["plan_sha256"] = sha256_bytes(plan_bytes)
        write_json(output / "evidence" / "analysis_plan.json", plan)
        raw, source_metadata = read_source(plan["source"], input_root)
        log["source"] = source_metadata
        if raw.empty or len(raw.columns) == 0:
            raise ValueError("Source contains zero data rows or zero columns; no scientific statistic can be computed")
        duplicated_columns = list(raw.columns[raw.columns.duplicated()].astype(str))
        if duplicated_columns:
            raise ValueError(f"Duplicate result columns require an explicit source repair: {duplicated_columns}")
        state = CleaningState(raw)
        state.apply(plan.get("cleaning", []))
        state.frame.to_csv(output / "data" / "cleaned.csv", index=False)
        state.lineage.to_csv(output / "data" / "row_lineage.csv", index=False)
        pd.DataFrame(state.changes, columns=["source_row_1_based", "operation", "column", "rule",
                                             "old_value", "new_value"]).to_csv(output / "data" / "value_changes.csv", index=False)
        excluded = pd.concat(state.excluded, ignore_index=True) if state.excluded else pd.DataFrame(
            columns=list(state.frame.columns) + ["dropped_at_operation", "reason"])
        excluded.to_csv(output / "data" / "excluded_rows.csv", index=False)
        log["cleaning_operations"] = state.operations
        log["row_counts"] = {"raw": len(raw), "cleaned": len(state.frame), "excluded": len(raw) - len(state.frame)}
        if state.frame.empty:
            raise ValueError("Cleaning removed every row; cleaned/lineage/excluded evidence was saved, but the workflow has no retained data")
        results: dict[str, Any] = {"schema_version": "1.0", "status": "success", "started_utc": started,
                                   "source": source_metadata, "row_counts": log["row_counts"],
                                   "cleaning_operations": state.operations, "analyses": [], "figures": []}
        for index, spec in enumerate(plan.get("analyses", []), start=1):
            label = f"analysis_{index:02d}_{spec.get('type', 'unknown')}"
            try:
                if spec["type"] == "describe":
                    table = describe(state.frame, spec)
                    payload: dict[str, Any] = {"type": "describe", "specification": spec,
                                               "records": json_safe(table.to_dict(orient="records"))}
                elif spec["type"] == "compare_groups":
                    payload, table = group_compare(state.frame, spec)
                    payload["type"] = "compare_groups"
                elif spec["type"] == "correlation":
                    payload, table = correlations(state.frame, spec)
                    payload["type"] = "correlation"
                elif spec["type"] == "contingency":
                    payload, table = contingency(state.frame, spec)
                    payload["type"] = "contingency"
                elif spec["type"] == "regression":
                    payload, table = regression(state.frame, spec, output, label)
                    payload["type"] = "regression"
                else:
                    raise ValueError(f"Unsupported analysis type: {spec['type']}")
                table_path = output / "tables" / f"{label}.csv"
                table.to_csv(table_path, index=False)
                payload["table"] = f"tables/{label}.csv"
                item_errors = []
                if spec["type"] == "compare_groups":
                    item_errors.extend(item["error"] for item in payload.get("results", []) if item.get("error"))
                    item_errors.extend(item["error"] for item in payload.get("pairwise", []) if item.get("error"))
                elif spec["type"] == "correlation":
                    item_errors.extend(item["error"] for item in payload.get("pairs", []) if item.get("error"))
                elif spec["type"] == "describe":
                    item_errors.extend(f"{row.get('column')}: {row.get('error')}"
                                       for _, row in table.iterrows() if row.get("status") != "success")
                nonfinite = nonfinite_paths(payload)
                item_errors.extend(f"Non-finite numeric payload at {path}; inspect the undefined calculation" for path in nonfinite)
                if item_errors:
                    payload["status"] = "partial"
                    log["analysis_errors"].append({"index": index, "specification": spec,
                                                   "error": "; ".join(item_errors)})
                else:
                    payload["status"] = "success"
                results["analyses"].append(payload)
            except Exception as exc:
                error = {"index": index, "specification": spec, "error": f"{type(exc).__name__}: {exc}"}
                log["analysis_errors"].append(error)
                results["analyses"].append({"type": spec.get("type"), "specification": spec,
                                            "status": "failed", "error": error["error"]})
        for index, spec in enumerate(plan.get("figures", []), start=1):
            name = f"figure_{index:02d}_{spec.get('type', 'unknown')}"
            try:
                artifact = make_figure(state.frame, spec, output, name)
                artifact.update({"type": spec["type"], "specification": spec})
                results["figures"].append(artifact)
            except Exception as exc:
                log["figure_errors"].append({"index": index, "specification": spec,
                                             "error": f"{type(exc).__name__}: {exc}"})
        if log["analysis_errors"] or log["figure_errors"]:
            results["status"] = "partial"
        results["warnings"] = log["warnings"]
        results["finished_utc"] = utc_now()
        write_json(output / "analysis_results.json", results)
        log["status"] = results["status"]
        log["finished_utc"] = results["finished_utc"]
        write_json(output / "evidence" / "run_log.json", log)
        print(json.dumps({"status": results["status"], "raw_rows": len(raw), "cleaned_rows": len(state.frame),
                          "analyses": len(results["analyses"]), "figures": len(results["figures"]),
                          "analysis_errors": len(log["analysis_errors"]), "figure_errors": len(log["figure_errors"])},
                         ensure_ascii=False))
        return 2 if results["status"] != "success" else 0
    except Exception as exc:
        log["status"] = "failed"
        log["finished_utc"] = utc_now()
        log["fatal_error"] = {"type": type(exc).__name__, "message": str(exc),
                              "traceback": traceback.format_exc()}
        write_json(output / "evidence" / "run_log.json", log)
        write_json(output / "analysis_results.json", {"schema_version": "1.0", "status": "failed",
                                                       "error": log["fatal_error"], "finished_utc": log["finished_utc"]})
        print(json.dumps({"status": "failed", "error": f"{type(exc).__name__}: {exc}",
                          "run_log": str(output / "evidence" / "run_log.json")}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
