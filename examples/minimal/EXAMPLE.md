# Minimal synthetic invocation example

This is an **illustrative synthetic example**, not an organizer case, benchmark answer, or measured scientific result. `minimal.csv` contains 16 invented rows, including one exact duplicate, two missing responses (one encoded as `NA`), and one missing predictor.

From an installed Skill directory (normally `/skills/weekly-skill`):

```bash
mkdir -p /app/work/minimal-demo
python3 /skills/weekly-skill/scripts/run_workflow.py \
  --plan /skills/weekly-skill/examples/minimal/plan.json \
  --input /skills/weekly-skill/examples/minimal \
  --output /app/work/minimal-demo
python3 /skills/weekly-skill/scripts/validate_result.py --help
```

The plan demonstrates explicit blank/`NA`-to-missing conversion (default pandas NA inference is disabled), numeric coercion, exact-duplicate removal, median imputation of the predictor, response-range flagging, grouped description, Welch comparison, Pearson correlation, HC3 regression, and three plots. Predictor imputation is included only to exercise the interface; it is not a general recommendation for confirmatory analysis.

Expected structural output for this supplied synthetic file:

```json
{
  "status": "success",
  "raw_rows": 16,
  "cleaned_rows": 15,
  "analyses": 4,
  "figures": 3,
  "analysis_errors": 0,
  "figure_errors": 0
}
```

The command writes:

- `data/cleaned.csv`, `data/row_lineage.csv`, `data/value_changes.csv`, and `data/excluded_rows.csv`;
- `analysis_results.json` and analysis/figure-source CSV files under `tables/`;
- PNG and editable SVG figures under `figures/`;
- the exact plan, source hash, software versions, operation log, and script hash under `evidence/`.

The duplicate source row is excluded once. The two missing responses remain missing and are excluded only by analyses requiring response values; the predictor's single missing value is changed and logged. This example does not create an official-case `result.json` and must not be copied as a formal test answer.
