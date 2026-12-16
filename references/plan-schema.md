# Analysis plan schema, version 1.0

`run_workflow.py` executes one source table or one read-only SQL query per run. Use separate output directories for independent sources, or express a join explicitly in the SQL source and record its row-count checks. Copy `assets/analysis_plan.template.json` to `/app/work/analysis_plan.json`; replace every placeholder and remove operations not justified by the task.

## Source

Delimited text with a header row:

```json
{"path": "data/table.csv", "encoding": "utf-8-sig", "separator": ",", "has_header": true}
```

Headerless text requires names from the actual supplied dictionary, in source-column order:

```json
{"path": "data/records.data", "separator": ",", "has_header": false, "column_names": ["measurement_1", "measurement_2", "class_label"]}
```

`.data` defaults to `has_header: false` and therefore fails until `column_names` is supplied. Other delimited files default to `has_header: true`; set it explicitly for a headerless CSV/TSV. The reader checks the dictionary-name count and uniqueness. Inspector audits `.data` with synthetic `column_1`, `column_2`, ... labels solely to avoid losing the first row; these are not semantic names.

Excel (`sheet` is a name or zero-based position), JSON/JSONL, and SQLite are supported. `.xlsx` requires openpyxl and legacy `.xls` requires xlrd. JSON array, `records`/`data`/`rows` arrays, column mappings, JSONL, and single flat objects have identical interpretations in inspection and execution:

```json
{"path": "data/workbook.xlsx", "sheet": "measurements"}
{"path": "data/records.json"}
{"path": "data/study.sqlite", "sqlite_table": "measurements"}
{"path": "data/study.sqlite", "sql": "SELECT m.sample_id, m.value, s.group_label FROM measurements AS m JOIN samples AS s ON s.sample_id = m.sample_id"}
```

Paths resolve under `--input`; parent traversal and external paths are rejected. Delimited and Excel input use `keep_default_na=False`: pandas does not silently convert `NA`, `NaN`, blank, or similar strings. Declare each source-supported missing token in `replace_missing`, including an empty string only when blank truly means missing. SQL must be one `SELECT`/`WITH` statement and the database is opened with SQLite `mode=ro`. Include key columns and stable row identifiers in SQL. Check row counts before and after every join; an unexplained many-to-many expansion is an error, not a result.

## Cleaning operations

Operations execute in array order. Every operation is saved with before/after row counts. Any dropped row is copied to `data/excluded_rows.csv`; every changed value is written to `data/value_changes.csv` with its stable `source_row_1_based`.

| `op` | Required fields | Optional fields and exact behavior |
|---|---|---|
| `strip_strings` | none | `columns`; otherwise all object columns. Strips leading/trailing whitespace only. |
| `replace_missing` | `tokens` | `columns`; otherwise all data columns. Exact token matches become missing. Do not include valid zero, empty strings, or category labels without a source-data basis. |
| `coerce_numeric` | `columns` | `on_error`: `fail` (default) or `set_missing`. Failed conversions and infinite values are logged by source row. `set_missing` explicitly sets both to missing and requires task justification. |
| `drop_exact_duplicates` | none | `columns`; otherwise all data columns except source row. Keeps the first full-record duplicate and records `duplicate_of`. Do not use for repeated measures that are legitimately identical. |
| `drop_missing` | `columns` | Drops rows missing any listed column. Prefer analysis-specific complete cases when different outcomes have different missingness. |
| `impute_missing` | `column` or `columns` | `strategy`: `constant`, `mean`, `median`, `mode`; `value` for constant; `group_by` for group mean/median/mode. The computed statistic and every changed cell are logged. |
| `range_rule` | `column` | `min`, `max`, `include_min`, `include_max`, `flag_non_numeric`, `label`; `action` is `flag` (default) or `drop`; `flag_column` names the retained Boolean flag. |

Do not impute an outcome before a confirmatory test merely to increase sample size. Mean/median imputation understates uncertainty and can distort associations. When imputation is requested, identify it as a single-imputation analysis and add an un-imputed sensitivity analysis when scientifically relevant. IQR and Shapiro diagnostics are not deletion rules.

## Analyses

All analysis tables are written under `tables/` and their full numeric payloads are included in `analysis_results.json`. Non-finite JSON values become `null` with an accompanying error or diagnostic; they are not emitted as invalid JSON `NaN`.

### Description

```json
{"type": "describe", "columns": ["age", "value"], "group_by": ["arm"]}
```

`columns` defaults to numeric non-flag columns. Output includes row count, true missing count, invalid/non-finite counts, finite n, mean, sample standard deviation, minimum, quartiles, median, maximum, and per-column status. Grouping uses observed combinations and retains missing group labels. A zero-finite summary is `undefined`; invalid/non-finite exclusions make the analysis `partial`.

### Independent-group comparison

```json
{"type": "compare_groups", "group": "arm", "outcomes": ["value"], "test": "welch_auto", "pairwise": true, "alpha": 0.05}
```

Tests are `welch_auto`, `welch`, `student`, `mann_whitney`, `welch_anova`, `anova`, and `kruskal`. `welch_auto` selects Welch t for two groups and Welch ANOVA for more than two; it does not switch tests in response to Shapiro or Levene p-values. Group order follows first appearance and determines contrast direction. The payload records group summaries, complete-case exclusions, Shapiro diagnostics, median-centered Levene diagnostics, the omnibus result, and effect size where defined. Welch intervals use confidence level `1-alpha`. With `pairwise: true`, two-group primary contrasts receive Holm adjustment across outcomes; with more than two groups, all pairwise contrasts across outcomes are adjusted. Kruskal–Wallis uses pairwise Mann–Whitney contrasts; mean-based omnibus choices use pairwise Welch contrasts and their different estimand is explicit.

For paired, repeated, blocked, or clustered data, do not use this independent-group module. Develop a design-appropriate model in `/app/work`, copy the final executable code to `/app/output/evidence`, retain the unit-level mapping, and explain the changed dependency structure.

### Correlation

```json
{"type": "correlation", "columns": ["x", "y", "z"], "method": "pearson"}
```

Methods are `pearson` and `spearman`. Each pair uses its own complete rows. Pearson includes a Fisher-z 95% interval when defined. Holm correction covers all tested pairs in the specification. Always inspect a scatterplot before interpreting a linear correlation.

### Categorical association

```json
{"type": "contingency", "row": "arm", "column": "response_category"}
```

Computes an uncorrected Pearson chi-square test, expected counts, count of expected cells below 5, and uncorrected Cramer's V. A 2×2 table also includes Fisher's exact test and odds ratio. Sparse expected counts require exact/simulated or category-redefinition consideration; do not silently choose the more favorable p-value.

### Linear regression

```json
{"type": "regression", "outcome": "strength", "numeric_predictors": ["cement", "age"], "categorical_predictors": ["plant"], "se_type": "HC3"}
```

Uses complete cases, an intercept, first-level-referenced dummy coding, and ordinary least-squares point estimates. `HC3` is the default coefficient standard error; `classical` is available when justified. Output includes coefficients, coefficient-wise 95% intervals, residual degrees of freedom, R², adjusted R², residual RMSE, a classical omnibus F statistic, residual Shapiro and Breusch–Pagan diagnostics, predictions/residuals, and PNG/SVG residual diagnostics. Rank-deficient designs and n ≤ parameter count fail explicitly. This is associational unless the design supports a causal estimand.

## Figures

Every figure writes a 160-dpi PNG, an editable SVG, and its exact source-data CSV.

- `histogram`: `column`, optional `bins`, `title`, `xlabel`.
- `boxplot`: `outcome`, `group`, optional `show_points` (default true), `title`, `xlabel`, `ylabel`.
- `scatter`: `x`, `y`, optional `group`, `regression_line`, axis labels and title.
- `correlation_heatmap`: `columns`, `method` (`pearson` or `spearman`), title. Its source CSV is the correlation matrix.
- `missingness`: optional `columns`, title. It shows the post-plan frame; run a separate raw-source plan if the task requires an unmodified missingness chart.
- `category_counts`: `column`, title.

Axis labels must include units where available. Do not truncate an axis to exaggerate a difference. For small groups, retain individual observations. Error bars must identify SD, SE, or confidence interval and their computation level.

## Exit status and recovery

The workflow writes partial artifacts before returning status 2 for analysis or figure failures. Non-numeric/non-finite analysis inputs, undefined key statistics, and zero-finite descriptions propagate to `partial`; they are not silently converted to successful `null` results. Fatal source/cleaning errors produce `status: failed` and a traceback in the run log. If cleaning removes every row, lineage is saved before a requested analysis/figure fails. Read `evidence/run_log.json` and the per-analysis error; repair only the justified cause and rerun. Never convert a failure to `success` by deleting its record.
