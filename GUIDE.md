# Scientific Analysis Auditor: use and maintenance

## Purpose and scope

This Skill takes a scientific tabular task from source inspection through explicit cleaning, statistical analysis, visualization, report generation, and output-contract validation. Its added value is a reproducible evidence chain: source hashes and snapshots, stable source-row identifiers, ordered cleaning rules, value-level changes, analysis plans, figure source data, software/script versions, and final contract checks.

Use it for CSV/TSV, JSON/JSONL, Excel, and SQLite inputs when the requested work includes data quality checks, descriptive or common inferential statistics, plots, and a reproducible report. It supports one table or one explicit read-only SQL query per workflow run. Custom code remains necessary for designs outside the bundled methods.

Do not use it as a citation-format converter, a generic paper-writing prompt, a precomputed dataset answer, or a replacement for design-specific causal/longitudinal/omics models. Never substitute remembered UCI values or labels for actual supplied files.

## Dependencies and installation

Required Python packages are listed in `requirements.txt`: NumPy ≥1.24, pandas ≥2.0, SciPy ≥1.10, Matplotlib ≥3.9; openpyxl ≥3.1 is needed for `.xlsx`, and xlrd ≥2.0.1 for legacy `.xls` files. The scripts use the Python standard library otherwise. Check imports before installation:

```bash
python3 -c "import numpy, pandas, scipy, matplotlib; print(numpy.__version__, pandas.__version__, scipy.__version__, matplotlib.__version__)"
```

If a package is absent and installation is permitted:

```bash
python3 -m pip install -r /skills/weekly-skill/requirements.txt
```

Do not claim that a package, input file, database connection, or rendering succeeded before checking it. No network access, credentials, or private local files are required by the bundled workflow.

## Standard case invocation

Read `/input/task.md`, `/input/case.json`, all supplied field dictionaries/constraints, and the actual materials before selecting methods. Preserve every original `output_contract` field.

```bash
mkdir -p /app/work /app/output/evidence
python3 /skills/weekly-skill/scripts/inspect_case.py \
  --input /input --work /app/work --snapshot /app/output/evidence/raw
cp /app/work/inspection.json /app/output/evidence/inspection.json
cp /app/work/inspection.md /app/output/evidence/inspection.md
```

Inspection status `partial` means that evidence was saved but at least one required input could not be parsed or was missing. Read the errors and recover or document the blocker; do not hide it.

Create `/app/work/analysis_plan.json` from `assets/analysis_plan.template.json`, following `references/plan-schema.md` and `references/statistics.md`. Use only operations justified by the task and source data.

```bash
python3 /skills/weekly-skill/scripts/run_workflow.py \
  --plan /app/work/analysis_plan.json --input /input --output /app/output
```

Record the actual commands, working directory, exit codes, and any manual/custom-code steps in `/app/output/evidence/commands.md`. Save custom analysis/SQL code under `/app/output/evidence/` and include its hash in the change records. If using separate runs for multiple sources, keep their result files and distinguish their output directories before merging into the final report.

## Result assembly

The workflow does not invent task-specific answers or the original output contract. After reading the computed outputs, create `/app/output/result.json` with:

- `case_id`, exactly matching `case.json`;
- every original `output_contract` field, preserving its requested structure and semantics;
- `status`: `success`, `partial`, or `failed`;
- `sources`: non-empty exact file paths and SHA-256 hashes plus sheet/table/query and row/key locators; hashes must match the inspection;
- `uncertainty`: statistical and source limitations, or an explicit evidence-based statement that no additional unresolved uncertainty remains;
- `change_records`: cleaning and result revisions, including affected rows/cells and reasons;
- declared paths to retained artifacts.

Create `/app/output/report.md` from `assets/report.template.md`. Populate numbers programmatically from `analysis_results.json` or analysis CSVs, not from memory or manual transcription. Link figures and their source CSV/SVG. Respond to every original requested item, including null and unfavorable findings.

Validate before returning:

```bash
python3 /skills/weekly-skill/scripts/validate_result.py \
  --case /input/case.json --result /app/output/result.json --output /app/output
```

`evidence/validation.json` must have no errors. Its scope is structural/provenance validation; separately compare every scientific answer with the task, field definitions, analysis plan, and numerical result table.

## Output inventory

| Path | Meaning |
|---|---|
| `result.json` | Contract-complete structured case result and provenance |
| `report.md` | Human-readable, source-linked scientific report |
| `analysis_results.json` | Full machine-readable analysis payload |
| `data/cleaned.csv` | Retained post-plan data with stable source row |
| `data/row_lineage.csv` | Retained/dropped state and reason for every original row |
| `data/value_changes.csv` | Old/new values and rule for each modified cell |
| `data/excluded_rows.csv` | Original excluded rows and exclusion reasons |
| `tables/` | Analysis tables and exact figure source data |
| `figures/` | Rendered PNG and editable SVG outputs |
| `evidence/raw/` | Unmodified input snapshot |
| `evidence/inspection.json` | Input schema/data-quality audit |
| `evidence/analysis_plan.json` | Exact executable cleaning/analysis plan |
| `evidence/run_log.json` | Hashes, versions, operation counts, warnings, failures |
| `evidence/commands.md` | Actual reproducible invocation record |
| `evidence/validation.json` | Final contract and artifact checks |

## Failure handling

| Condition | Required behavior |
|---|---|
| Empty input/query, or cleaning removes every row | Confirm the file/query/schema and preserve lineage. The affected workflow is `failed`; the overall case may be `partial` only if other requested analyses remain valid. State the empty denominator rather than fabricating statistics. |
| Missing/duplicated column | Stop dependent analysis; report the expected/actual fields and raw header issue. Repair only from a documented mapping. |
| Type conversion failure | Default to failure. Inspect exact tokens/units; `set_missing` is an explicit logged decision, not a default. |
| Division by zero or undefined statistic | Emit `null`/error with sample-size or variance reason; never emit JSON NaN/Infinity. |
| Encoding failure | Try supported decoding in inspection, record the selected encoding, and do not silently replace malformed text. |
| SQLite connection/query failure | Preserve the SQL and error, verify read-only path/schema, and mark affected outputs partial/failed. |
| Permission/dependency failure | State the missing permission/package and dependent step; do not claim completion. |
| Unsupported design | Use validated custom code or return an honest partial result; do not force independent-group methods onto dependent data. |
| Unexplained result | Preserve it, identify diagnostics and competing explanations, and request human confirmation when required. |

Scripts return nonzero on fatal or partial execution failures while preserving logs. Rerunning with the same plan, inputs, and software is intended to be deterministic; figure jitter uses a fixed seed.

## Maintenance and self-check

The Skill version is identified by its submitted file hashes; `run_log.json` stores the executing workflow-script hash. After changing a script, update relevant documentation and run both the synthetic success example and at least one failure test (for example, an invalid numeric value with `on_error: fail`). Check that old/new values, excluded rows, error statuses, and `result.json` remain consistent. Do not include generated caches, credentials, formal-case answers, or binary documents in the Skill package.
