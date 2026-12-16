---
name: "scientific-analysis-auditor"
description: "Run reproducible multistep scientific data analysis on supplied CSV, TSV, JSON, Excel, SQLite, or PDF materials: inspect fields, clean with row-level provenance, compute statistics, render plots, and return contract-complete results. Use for research-table quality control, group comparisons, regressions, database queries, and evidence-linked reports. Skip for citation-only formatting or paper writing without data analysis."
---

# Scientific Analysis Auditor

Produce the requested scientific result and an auditable chain from each source value to the final number, figure, and statement. Use the bundled deterministic scripts instead of rebuilding common audit and statistics code. Never substitute remembered dataset contents, prepared answers, or inferred labels for the actual case materials.

## Runtime contract

The evaluator installs this Skill at `/skills/weekly-skill`. Case input is under `/input`, including `/input/case.json` and `/input/task.md`; use `/app/work` for intermediate work and `/app/output` for final results and editable artifacts.

Non-negotiable rules:

1. Read the actual `task.md`, `case.json`, field dictionaries, constraints, and materials before choosing a method. Build a checklist of every requested output and every original `output_contract` field.
2. Preserve all original `output_contract` fields and their requested structure. Add `case_id`, `status`, `sources`, `uncertainty`, and `change_records` to `/app/output/result.json`.
3. Do not fabricate data, software state, citations, benchmark scores, comparisons, or successful execution. Distinguish source observations, computed results, literature findings, inferences, and unresolved explanations.
4. Save an honest partial result early whenever the task is large or a blocker appears. A partial result must identify completed items, missing items, exact failures, and their consequences.
5. Keep source files unchanged. Preserve an input snapshot and hashes, stable source-row identifiers, cleaning rules, old/new values, excluded rows, code/plans, logs, versions, and figure source data.
6. Work within the platform's request, time, and response budgets. Do not spend calls reimplementing a bundled capability or generating unrequested benchmark comparisons.

## Execute the analysis chain

### 1. Establish semantics and completion criteria

Write `/app/work/requirements.md` with the verbatim requested items, observational unit, variable roles, source variant, units, output fields, and completion tests. Identify paired/repeated/clustered structures before considering independent-group tests. If semantics are absent, mark them as inferred or unresolved rather than asserting them.

If a PDF is supplied, read the actual PDF, not a filename or pre-extracted answer layer. Use available tools such as `pdftotext -layout` into `/app/work` and retain page-specific source locators. If extraction or rendering is unavailable, record that limitation. For requested editable Office, slide, or diagram artifacts, provide both the editable source and a real rendered PDF/PNG preview and inspect the preview.

Check the required imports before running. Dependencies and installation instructions are in `GUIDE.md` and `requirements.txt`; do not claim an unavailable package was installed.

### 2. Inventory inputs without modifying them

Run:

```bash
mkdir -p /app/work /app/output/evidence
python3 /skills/weekly-skill/scripts/inspect_case.py \
  --input /input --work /app/work --snapshot /app/output/evidence/raw
cp /app/work/inspection.json /app/output/evidence/inspection.json
cp /app/work/inspection.md /app/output/evidence/inspection.md
```

Read `inspection.json` and the source dictionary. Reconcile file/sheet/table counts, row counts, columns, types, missing tokens, duplicate records, candidate keys, units, SQLite foreign keys, and query requirements. IQR fences and numeric-conversion candidates are screening flags only.

Treat import alignment as a hard acceptance check: verify whether the first physical row is a header, the exact column order, and raw/cleaned row counts. `.data` is audited as headerless with synthetic names to prevent first-row loss; the execution plan must set `has_header` and, for headerless input, `column_names` from the actual dictionary. Legacy `.xls` requires xlrd. When the task declares full Concrete/Iris/Wine snapshots, investigate any mismatch with the declared 1030/150/178 rows; do not force a match when the task explicitly queries a subset.

The inspector returns 2 after saving partial evidence if any required file is missing or cannot be parsed. Diagnose the recorded error; do not treat `inspection.md` existence as proof of success. Nested JSON configuration files may be inventoried and intentionally skipped as non-tabular.

### 3. Make an explicit analysis plan

Read `references/plan-schema.md` for the executable schema and `references/statistics.md` for method selection. Copy `assets/analysis_plan.template.json` to `/app/work/analysis_plan.json`, replace every placeholder, and remove every unrequested operation. Use the smallest justified cleaning sequence.

- Do not deduplicate repeated measures merely because all recorded values match.
- Do not impute outcomes or delete statistical outliers by default. Justify each missing-value rule, range rule, exclusion, and imputation from the task and data semantics.
- Delimited and Excel files disable pandas' default NA inference. Declare exact missing tokens explicitly; blank and zero are not universally missing.
- For SQLite, inspect schema first and use a read-only table source or explicit `SELECT`/`WITH`. Save SQL, join keys, unmatched counts, and before/after join cardinalities.
- For multiple independent sources, use separate plans/runs and preserve each result. For a multi-table analysis, express and validate the join rather than concatenating unrelated rows.
- If the required design is unsupported (for example paired/repeated models, survival, survey weights, or causal identification), develop validated custom code in `/app/work`, copy the final executable version to `/app/output/evidence`, or return a bounded partial result. Do not force the data into an independent-group routine.

Start `/app/output/evidence/commands.md` now. Append the actual commands, working directories, exit codes, custom-code paths, and recovery actions as they occur.

### 4. Execute and recover without losing evidence

Run:

```bash
python3 /skills/weekly-skill/scripts/run_workflow.py \
  --plan /app/work/analysis_plan.json --input /input --output /app/output
```

The workflow writes `analysis_results.json`, cleaned/excluded data, row lineage, value changes, analysis tables, figure source CSVs, PNG/SVG figures, the exact plan, and a run log with source/script hashes and package versions. It returns 2 on partial or fatal failure while retaining available evidence.

On failure, read `evidence/run_log.json` and the per-analysis error. Fix only the justified cause, preserve the original failure in `change_records`, and rerun. Empty inputs, duplicate column names, failed type conversion, rank deficiency, invalid SQL, and undefined statistics must not be converted into apparent success.

For custom analysis, save the exact Python/SQL under `/app/output/evidence/`, execute it from a reproducible command, and produce equivalent machine-readable results, input hashes, versions, row lineage, and figure data. Merge its payload carefully into `analysis_results.json` without erasing prior failures.

### 5. Review scientific and numerical correctness

Inspect the computed outputs rather than assuming a zero exit makes the answer correct. At minimum:

- Reconcile raw, excluded, retained, analysis-complete, and plotted denominators. Explain every discrepancy.
- Spot-check retained/dropped source rows and old/new values against the raw snapshot. Confirm duplicate-of and missing-token decisions.
- Verify contrast direction, group order, units, test design, sidedness, alpha, effect size, interval, and multiplicity family. Report diagnostics without selecting a method solely from the most favorable p-value.
- Do not interpret `p > alpha` as equivalence or observational association as causation. Rank tests do not automatically test medians.
- Inspect scatter/residual/distribution plots and influential observations. Check that every figure has unit-aware axes, an appropriate aggregation level, a caption, and linked source data. Identify any error-bar quantity explicitly.
- Re-run failed or undefined items only after addressing the stated cause. Preserve null, unfavorable, and unexplained findings.

### 6. Backfill the report and structured result from computed files

Use `assets/report.template.md` for `/app/output/report.md`. Populate all key numbers programmatically from `analysis_results.json` or the analysis CSVs; save any backfill script under `evidence/`. Do not manually transcribe a number from a plot or from model memory. Link each figure, its source CSV/SVG, and its corresponding result table.

Create `/app/output/result.json` with:

- exact `case_id` and every original `output_contract` field;
- all requested cleaned tables, statistics, plots, code/query results, and report paths;
- `status`: `success` only when every required item and validation passed, `partial` when some usable results remain, and `failed` when no core request could be completed;
- `sources`: non-empty exact file and SHA-256, sheet/table/SQL and row/key/page locators; every hash must occur in the input inspection;
- `uncertainty`: data, statistical, extraction, and interpretation limits, with failed or human-confirmation items separated;
- `change_records`: cleaning decisions, corrected execution errors, report/result revisions, affected rows/files, and reasons.

Do not omit a required field because its value is null or a task failed. Use the contract's requested null/container representation and explain the limit.

### 7. Validate and return

Run:

```bash
python3 /skills/weekly-skill/scripts/validate_result.py \
  --case /input/case.json --result /app/output/result.json --output /app/output
```

Read `evidence/validation.json`; fix all errors and rerun. This validator checks structure and provenance, not scientific correctness. Compare the final report and `result.json` against `requirements.md`, the actual result tables, and the original task one final time.

Return a concise status summary with links to `result.json`, `report.md`, principal figures, and validation evidence. State any partial/failed item directly. Do not claim improvement over a base Agent unless the platform actually produced that comparison.

## Resource map

- `GUIDE.md`: installation, interface, outputs, limitations, failure handling, and maintenance.
- `references/plan-schema.md`: complete executable plan schema and module behavior.
- `references/statistics.md`: scientific method and claim-strength rules.
- `assets/analysis_plan.template.json`: adaptable plan, not a case answer.
- `assets/report.template.md`: evidence-linked report structure.
- `scripts/inspect_case.py`: read-only inventory, data-quality audit, and raw snapshot.
- `scripts/run_workflow.py`: ordered cleaning, analysis, visualization, and provenance.
- `scripts/validate_result.py`: contract/artifact/status validation.
- `examples/minimal/EXAMPLE.md`: explicitly synthetic end-to-end invocation and structural example output.
