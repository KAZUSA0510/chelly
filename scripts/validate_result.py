#!/usr/bin/env python3
"""Validate result.json against the case contract and local artifact evidence.

This checks structure, JSON types, provenance, and artifact paths. It does not
prove scientific correctness. Every top-level contract field is required by the
challenge, including JSON-Schema properties not listed in its required array.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
from typing import Any


def load_strict_json(path: Path) -> Any:
    def reject(constant: str) -> None:
        raise ValueError(f"Non-finite JSON number {constant} is not allowed in {path}")
    with path.open(encoding="utf-8") as handle:
        return json.load(handle, parse_constant=reject)


def parse_contract(contract: Any) -> tuple[list[str], dict[str, Any], list[str]]:
    """Return all top-level fields, their schemas, and unsupported-shape errors."""
    if contract is None:
        return [], {}, []
    errors: list[str] = []
    if isinstance(contract, list):
        fields, schemas = [], {}
        for index, item in enumerate(contract):
            if isinstance(item, str) and item:
                fields.append(item)
            elif isinstance(item, dict):
                name = item.get("name", item.get("key", item.get("field")))
                if isinstance(name, str) and name:
                    fields.append(name)
                    schemas[name] = item.get("schema", item)
                else:
                    errors.append(f"output_contract[{index}] lacks a string name/key/field")
            else:
                errors.append(f"output_contract[{index}] is not a field name or field object")
        return fields, schemas, errors
    if not isinstance(contract, dict):
        return [], {}, [f"Unsupported output_contract type: {type(contract).__name__}"]
    if "fields" in contract:
        value = contract["fields"]
        if isinstance(value, dict):
            return [str(key) for key in value], {str(key): spec for key, spec in value.items()}, []
        if isinstance(value, list):
            return parse_contract(value)
        return [], {}, ["output_contract.fields must be an object or array"]
    if "properties" in contract:
        value = contract["properties"]
        if isinstance(value, dict):
            schemas = {str(key): spec for key, spec in value.items()}
            fields = list(schemas)
            required = contract.get("required", [])
            if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
                return fields, schemas, ["output_contract.required must be an array of field names"]
            for field in required:
                if field not in schemas:
                    fields.append(field)
                    schemas[field] = {}
            return fields, schemas, []
        return [], {}, ["output_contract.properties must be an object"]
    if "required" in contract and isinstance(contract["required"], list) and "type" not in contract:
        return [str(item) for item in contract["required"]], {}, []
    if "type" in contract or "required" in contract or "items" in contract:
        return [], {}, ["Unsupported JSON-Schema output_contract: expected an object with properties"]
    # A direct mapping is a field-to-description/schema mapping. Names such as
    # title and description are legitimate fields and must not be discarded.
    return [str(key) for key in contract], dict(contract), []


def matches_json_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
    if expected == "null":
        return value is None
    return True


def validate_schema(value: Any, schema: Any, path: str, errors: list[str]) -> None:
    if not isinstance(schema, dict):
        return
    expected = schema.get("type")
    if isinstance(expected, str):
        if not matches_json_type(value, expected):
            errors.append(f"{path} must be {expected}, found {type(value).__name__}")
            return
    elif isinstance(expected, list):
        if not all(isinstance(item, str) for item in expected):
            errors.append(f"{path} has an invalid type array in output_contract")
        elif not any(matches_json_type(value, item) for item in expected):
            errors.append(f"{path} does not match any allowed type {expected}")
            return
    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        errors.append(f"{path} is not one of the contract's allowed values")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if isinstance(required, list):
            for key in required:
                if key not in value:
                    errors.append(f"Missing nested required field: {path}.{key}")
        if isinstance(properties, dict):
            for key, subschema in properties.items():
                if key in value:
                    validate_schema(value[key], subschema, f"{path}.{key}", errors)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            validate_schema(item, schema["items"], f"{path}[{index}]", errors)


def walk_named_values(value: Any, path: str = "result"):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from walk_named_values(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk_named_values(item, f"{path}[{index}]")
    else:
        yield path, value


def referenced_artifacts(result: Any, output_root: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    references = []
    errors = []
    path_key = re.compile(r"(?:^|\.)(?:[^.]*(?:path|file|report|figure|preview|artifact|script|table|plot)[^.]*)(?:\[\d+\])?$", re.I)
    known_prefixes = ("data/", "tables/", "figures/", "evidence/", "report.md")
    for json_path, value in walk_named_values(result):
        if json_path.startswith("result.sources"):
            continue
        if not isinstance(value, str) or not value or "\n" in value:
            continue
        is_artifact = bool(path_key.search(json_path)) or value.startswith(known_prefixes)
        if not is_artifact:
            continue
        if value.startswith("/app/output/"):
            candidate = output_root / value.removeprefix("/app/output/")
        elif value.startswith("/"):
            if json_path.startswith("result.sources") and value.startswith("/input/"):
                continue
            errors.append(f"Final artifact must be inside the output directory at {json_path}: {value}")
            continue
        elif value.startswith(known_prefixes):
            candidate = output_root / value
        else:
            continue
        references.append((json_path, candidate))
    return references, errors


def source_records(sources: Any, path: str = "result.sources") -> tuple[list[tuple[str, dict[str, Any]]], list[str]]:
    records: list[tuple[str, dict[str, Any]]] = []
    errors: list[str] = []
    if isinstance(sources, list):
        for index, item in enumerate(sources):
            nested, nested_errors = source_records(item, f"{path}[{index}]")
            records.extend(nested)
            errors.extend(nested_errors)
    elif isinstance(sources, dict):
        if any(key in sources for key in ("path", "file", "sha256", "url", "doi")):
            records.append((path, sources))
        else:
            for key, value in sources.items():
                nested, nested_errors = source_records(value, f"{path}.{key}")
                records.extend(nested)
                errors.extend(nested_errors)
    elif sources is not None:
        errors.append(f"{path} must contain source objects, found {type(sources).__name__}")
    return records, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--result", default="/app/output/result.json")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args()
    case_path, result_path, output_root = Path(args.case), Path(args.result), Path(args.output).resolve()
    errors: list[str] = []
    warnings: list[str] = []
    try:
        case = load_strict_json(case_path)
        result = load_strict_json(result_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"status": "failed", "errors": [str(exc)]}, ensure_ascii=False))
        return 2
    if not isinstance(case, dict) or not isinstance(result, dict):
        print(json.dumps({"status": "failed", "errors": ["case.json and result.json must contain JSON objects"]}))
        return 2
    expected_case_id = case.get("case_id", case.get("id"))
    if "case_id" not in result:
        errors.append("result.json is missing case_id")
    elif expected_case_id is not None and result["case_id"] != expected_case_id:
        errors.append(f"case_id mismatch: expected {expected_case_id!r}, found {result['case_id']!r}")
    fields, schemas, contract_errors = parse_contract(case.get("output_contract"))
    errors.extend(contract_errors)
    if "output_contract" not in case:
        warnings.append("case.json has no output_contract; only standard provenance fields were checked")
    for field in fields:
        if field not in result:
            errors.append(f"Missing output_contract field: {field}")
        elif field in schemas:
            validate_schema(result[field], schemas[field], f"result.{field}", errors)
    for field in ("status", "sources", "uncertainty", "change_records"):
        if field not in result:
            errors.append(f"Missing required provenance field: {field}")
    if result.get("status") not in {"success", "partial", "failed"}:
        errors.append("status must be one of success, partial, failed")
    sources = result.get("sources")
    if "sources" in result and not isinstance(sources, (list, dict)):
        errors.append("sources must be a list or object with exact file/table/query locators")
    if result.get("status") in {"success", "partial"} and not sources:
        errors.append("A successful/partial result must have at least one source locator")
    if result.get("status") in {"partial", "failed"}:
        if not result.get("uncertainty") and not result.get("limitations"):
            errors.append("A partial/failed result must state its limits in uncertainty or limitations")

    inspection_path = output_root / "evidence" / "inspection.json"
    inspection = None
    try:
        inspection = load_strict_json(inspection_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        errors.append(f"Cannot parse evidence/inspection.json: {exc}")
    input_path_hashes = {}
    input_root = Path("/input")
    if isinstance(inspection, dict):
        input_root = Path(inspection.get("input_root", "/input")).resolve()
        for record in inspection.get("files", []):
            if isinstance(record, dict) and isinstance(record.get("sha256"), str) and isinstance(record.get("path"), str):
                resolved = (input_root / record["path"]).resolve()
                input_path_hashes[str(resolved)] = record["sha256"]
    records, record_errors = source_records(sources)
    errors.extend(record_errors)
    verified_input_sources = 0
    for source_path, source in records:
        supplied_path = source.get("path", source.get("file"))
        digest = source.get("sha256")
        is_external = bool(source.get("url") or source.get("doi")) and supplied_path is None
        if is_external:
            continue
        if not isinstance(supplied_path, str) or not supplied_path:
            errors.append(f"{source_path} requires an exact input path/file (or an external url/doi)")
            continue
        candidate = Path(supplied_path)
        resolved = (input_root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
        try:
            resolved.relative_to(input_root)
        except ValueError:
            errors.append(f"{source_path} points outside the inspected input root: {supplied_path}")
            continue
        if str(resolved) not in input_path_hashes:
            errors.append(f"{source_path} path is absent from the input inspection: {supplied_path}")
            continue
        if not isinstance(digest, str) or not digest:
            errors.append(f"{source_path} requires the input SHA-256")
            continue
        if input_path_hashes[str(resolved)] != digest:
            errors.append(f"{source_path} path/hash mismatch: {supplied_path}")
            continue
        verified_input_sources += 1
    if result.get("status") in {"success", "partial"} and not verified_input_sources:
        errors.append("A successful/partial result must contain at least one verified input path and SHA-256")

    analysis_path = output_root / "analysis_results.json"
    if analysis_path.is_file():
        try:
            analysis = load_strict_json(analysis_path)
            if result.get("status") == "success" and analysis.get("status") != "success":
                errors.append(f"result status is success but analysis_results status is {analysis.get('status')!r}")
        except (json.JSONDecodeError, ValueError) as exc:
            errors.append(f"Cannot parse analysis_results.json: {exc}")
    else:
        errors.append("Missing analysis_results.json")
    required_artifacts = [
        "report.md", "evidence/run_log.json", "evidence/inspection.json",
        "evidence/analysis_plan.json", "evidence/commands.md", "data/cleaned.csv",
        "data/row_lineage.csv", "data/value_changes.csv", "data/excluded_rows.csv",
    ]
    for relative in required_artifacts:
        if not (output_root / relative).is_file():
            errors.append(f"Missing required evidence artifact: {relative}")
    snapshot = output_root / "evidence" / "raw"
    if not snapshot.is_dir() or not any(path.is_file() for path in snapshot.rglob("*")):
        errors.append("Missing original-input snapshot under evidence/raw")
    references, artifact_errors = referenced_artifacts(result, output_root)
    errors.extend(artifact_errors)
    for json_path, candidate in references:
        if not candidate.is_file():
            errors.append(f"Declared artifact does not exist at {json_path}: {candidate}")
    try:
        run_log = load_strict_json(output_root / "evidence" / "run_log.json")
        if result.get("status") == "success" and run_log.get("status") != "success":
            errors.append("result status is success but run_log status is not success")
        if not run_log.get("script_sha256"):
            warnings.append("run_log has no analysis script SHA-256")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        errors.append(f"Cannot validate run_log.json: {exc}")
    report = output_root / "report.md"
    if report.is_file():
        text = report.read_text(encoding="utf-8")
        if len(text.strip()) < 100:
            warnings.append("report.md is very short; confirm every requested result is covered")
        if "analysis_results.json" not in text and "data/" not in text and "tables/" not in text:
            warnings.append("report.md has no visible link to machine-readable results or source tables")
    validation = {"status": "success" if not errors else "failed", "case_id": expected_case_id,
                  "contract_fields_checked": fields, "errors": errors, "warnings": warnings,
                  "scope": "Structure, JSON types and provenance only; scientific correctness requires task-by-task review."}
    validation_path = output_root / "evidence" / "validation.json"
    validation_path.parent.mkdir(parents=True, exist_ok=True)
    with validation_path.open("w", encoding="utf-8") as handle:
        json.dump(validation, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    print(json.dumps(validation, ensure_ascii=False))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
