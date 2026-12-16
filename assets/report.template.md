# <TASK_SPECIFIC_REPORT_TITLE>

- Case ID: `<CASE_ID>`
- Run status: `<success|partial|failed>`
- Input: `<EXACT_FILE_AND_TABLE_OR_QUERY>`
- Analysis plan: [analysis_plan.json](evidence/analysis_plan.json)
- Machine-readable results: [analysis_results.json](analysis_results.json)

## Requested questions and completion

| Original requested item | Output section/artifact | Status | Reason if incomplete |
|---|---|---|---|
| <verbatim requirement> | <result/table/figure locator> | <done/partial/failed> | <specific reason> |

## Data and field semantics

<State the actual data dictionary, source variant, units, entity represented by each row, group meanings, and constraints. Distinguish supplied semantics from inferred semantics.>

## Cleaning and quality control

<Justify every operation from the task and observed data. Report raw, excluded, and retained row counts. Link [row_lineage.csv](data/row_lineage.csv), [value_changes.csv](data/value_changes.csv), and [excluded_rows.csv](data/excluded_rows.csv). Screening flags alone do not justify deletion.>

## Statistical methods

<State design, independent/paired unit, estimand, test, alpha, sidedness, effect size, interval, missing-data handling, and multiplicity family. Explain assumption checks without reducing method selection to a single normality p-value.>

## Results

<Populate this section programmatically from analysis_results.json and the generated tables. Give exact values with scientifically appropriate rounding, units, sample sizes, effect sizes, intervals, and adjusted p-values where applicable. Do not type numbers from memory.>

<Embed selected figures with relative paths such as ![Caption](figures/figure_01_boxplot.png), and link their source CSV and SVG.>

## Anomalies, uncertainty, and limitations

<Separate source-data limitations, failed operations, statistical uncertainty, and items requiring human confirmation. Do not claim absence of an effect from p > alpha or causation from observational association.>

## Reproduction

<Link [commands.md](evidence/commands.md), [run_log.json](evidence/run_log.json), [inspection.json](evidence/inspection.json), and [validation.json](evidence/validation.json). Record the actual source and script hashes and package versions from those files.>
