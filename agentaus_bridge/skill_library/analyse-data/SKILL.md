---
name: analyse-data
description: Analyse a dataset and report what it shows - aggregates, distributions, charts, regressions and other statistical models, in Python or R. Use when asked to analyse, model, chart, plot, visualise, summarise or compute statistics over a CSV, TSV, spreadsheet, Parquet file, or a dataset downloaded from a public data portal or statistics agency. Covers checking the toolchain and the file before trusting a number, running the code rather than predicting its output, verifying charts, and reporting the numbers with the caveats that decide whether they mean anything.
license: Apache-2.0
metadata:
  source: .claude/skills/analyse-data in the Agentaus bridge repository
  adapted-for: agentaus
---

# Analysing data, and knowing whether the answer means anything

An analysis goes wrong in two ways, and only one is arithmetic. The other is computing the
right statistic over the wrong rows. Both are cheap to prevent, and neither is caught by
re-reading your own code.

## When to use

- "Analyse this CSV", "chart X against Y", "fit a regression", "what does this spreadsheet show".
- A dataset downloaded from a public data portal, a statistics agency or an export.
- Not for: reading a document's prose or tables to quote them → use the `read-documents` skill.
- Not for: setting up a Python environment from scratch → use the `conda-python` skill, then come back.

## Steps

### 1. Check the toolchain before you write against it

1. Do not assume an import exists. A script written against the stack you expected fails
   on its first run, and the turn goes on `ModuleNotFoundError` instead of the question.
2. Run this one bounded `Bash` command to see what is installed:

```bash
python3 -c "import importlib.util as u;[print(m, bool(u.find_spec(m))) for m in ['pandas','numpy','scipy','statsmodels','matplotlib','openpyxl','pyarrow']]"; which python3 Rscript
```

3. If the project has an environment, use its interpreter instead of the system one:
   `./.venv/bin/python`, or the conda environment named in the project's docs. For conda
   (finding it in a non-interactive shell, creating or reusing an environment), follow the
   `conda-python` skill.
4. If a needed library is missing, install it into the project's environment, or say
   plainly that you could not.
5. Never silently replace a missing library with a hand-rolled version of what it does.
6. Say in your answer which interpreter you used.

### 2. Check the file is what it claims to be

This is the step that separates an analysis from a calculation, and the one that gets
skipped. Before the headline number, print and record:

- **Row count, and what a row is.** One entity? One entity-year? A total row at the bottom
  that will double your sum?
- **Rows outside the population you were asked about.** Example: a public one-year grants
  file carried 179 late-lodged claims for the *previous* year, so 13,135 rows described
  12,956 entities for the stated year. A per-entity mean moved noticeably.
- **Columns that supersede other columns.** The same file had an *amended* amount column
  filled on 295 rows. Which one you use is a decision; state it.
- **Missing, zero and sentinel values.** How many, and whether dropping them is what the
  question meant.
- **Units and scale.** Dollars or thousands of dollars; nominal or real; which base year.
  A real series plotted against a nominal one is a plausible-looking chart of nothing.

Read the metadata sheet or data dictionary if the file ships one. It usually answers all
of this in one read.

### 3. Run the code; never predict what it would print

1. `Write` the script to a file, then run it with `Bash`. A saved script is also what
   makes the result reproducible.
2. Print every number you intend to quote. A number never printed is a number you are
   about to state from memory.
3. Report the value the library computed. Never re-derive a statistic by hand. Example: a
   p-value hand-computed from a normal approximation gave `0.3756`; `statsmodels`, using
   the t-distribution on 10 degrees of freedom, gave `0.3964`. Read `.pvalues`, `.bse`,
   `.rsquared` and confidence intervals off the fitted object.

### 4. Verify the artefact

After a script writes a chart or file, check it with `Bash`:

```bash
ls -l chart.png && python3 -c "from PIL import Image;im=Image.open('chart.png');print(im.size)"
```

- Check size and dimensions, not just existence: a 0-byte or blank PNG passes an existence test.
- Label both axes with units, title the figure, and put the statistic you claim in the panel.
- If `PIL` is not installed, check the byte size with `ls -l` and open the image with `Read`.

### 5. Cross-check the headline (no limit on this model)

There is no API or token limit on this model. When the result will be relied on:

1. Start one `Agent` helper (`subagent_type: "general-purpose"`) with the file path and
   the question only - not your code or your answer.
2. Ask it to compute the headline figure independently and return the number and the row count used.
3. If its figure differs from yours, find out why before reporting. The difference is
   usually a row filter or a column choice from step 2.

### 6. Report the analysis, not just the answer

A bare figure answers a calculator question. On identical tasks with identical correct
results, the useful reply ran about 2,000 characters and the thin one 119. State:

- **The headline numbers**, plainly. You ran the code; do not write "may be 0.849" about a value you computed.
- **What was used**: which rows, which column, which interpreter, how many observations entered the model.
- **What it means**: direction, size in the data's units, and whether it is distinguishable
  from zero. `n=12` with `R²=0.07` is not "no relationship"; it is "this sample cannot tell".
- **What would change it**: each caveat from step 2 with the number it moves and by how much.
- **What you could not do**, if anything.

## Using Doc Hub

- **Save:** the data dictionary or metadata sheet (converted to text) and a short Markdown
  note of the findings - source URL or path, rows used, column choices, headline numbers,
  caveats - to `~/.agentaus-bridge/doc-hub/pages/data/<dataset-slug>.md` (or under
  `$AGENTAUS_DOC_HUB_DIR/pages/`), with `install -m 600 note.md "$dest"`. Never save the raw
  data rows, or anything personal, secret or financial-account related.
- **Query:** `agentaus_doc_hub` scope `pages` for "what did we find about this dataset
  before?"; scope `code` for how the current repository produces or loads the data.
- **Not ready:** do not wait for ingest (20-40 minutes the first time). Compute from the file now; Doc Hub serves later sessions.

## If this → do that

- Asked for R, and `which Rscript` prints nothing → say R is not installed, and offer the Python equivalent. Do not present R you could not run as a result.
- `ModuleNotFoundError: statsmodels` → install it into the project environment (`conda-python` skill), rerun; do not hand-code OLS.
- A `.xlsx` with several sheets → list the sheet names first (`pd.ExcelFile(path).sheet_names`) and say which sheet you used.
- The last row's value is roughly the sum of the others → it is a total row; drop it and say so.
- A model drops rows for missing values → report the number of observations it actually used.
- The result is not significant → report that as the finding; do not hunt for a specification that gives a star.

## Rules

- Never state a figure you did not see printed.
- Never present an unexecuted script's expected output as a result.
- Say how many observations a model used, every time.
- Do not use `agentaus_search` on a data file to answer a question about its contents. Search reads prose by meaning; a 13,000-row table is computed over, not read.

## Done when

- The script is saved and ran to completion; every quoted number appears in its printed output.
- Each chart or file written was checked for size and dimensions.
- The reply names the interpreter, the rows used, and the caveats with their effect.

