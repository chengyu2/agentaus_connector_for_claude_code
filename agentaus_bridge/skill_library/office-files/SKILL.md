---
name: office-files
description: Create, edit, fill and convert Word, Excel, PowerPoint and PDF files with python-docx, openpyxl, python-pptx, pypdf and LibreOffice, then render the pages to PNG and look at them before handing the file back. Use when asked to make or change a .docx, .xlsx, .pptx or .pdf, fill a template or form, apply house style, recalculate a spreadsheet, or convert between these formats.
license: Apache-2.0
compatibility: Needs python3; python-docx, openpyxl, python-pptx and pypdf as the task requires; LibreOffice (soffice) and poppler (pdftoppm, pdffonts) for conversion and page checks
metadata:
  adapted-for: agentaus
  source: written for the Agentaus bridge from the user's own document sessions; no text from any vendor document skill
---

# Office files: change them safely, then look at the result

An office file can be "done" and still wrong: a formula cell with no value, a cover text box
that spills onto page 2, a heading in a fallback font, a template section silently dropped,
or a new copy saved where the user will never find it. This procedure writes a new version,
checks it by rendering the pages, and lists every change.

## When to use

- "Make a Word document / spreadsheet / deck / PDF", "fill this template", "update the
  table in this .docx", "apply our house style", "convert this to PDF".
- Editing a file the user has open in Word, Excel or PowerPoint.
- Not for: only reading or extracting a table → load the `read-documents` skill.
- Not for: a chart's design → load `dataviz` or `analyse-data` first, then embed the image here.

## Rules

- **Read first.** Load `read-documents` and read the whole source file before changing it. Count its sections, tables, slides or sheets; that count is your check later.
- **Never overwrite the original.** Write a new versioned file next to it (`Report v2.docx`, `Budget 2026-12-17.xlsx`). The original may be open in Word, and a save over an open file is lost or locked.
- **Keep all content when filling a template.** Every section, table row, footnote and appendix of the source must reach the new file. Count them before and after.
- **Render and look.** A file that opens is not a file that is right. Run `scripts/render_pages.sh` and read the PNGs (`Read` shows images) before saying it is finished.
- **List every change** you made, in the reply: section or cell, before → after.
- **Save where the user asked**, with the name they asked for. If they named an existing file to replace, write the new version to a temporary name, check it, then move it over the old one so Finder shows a new modified date.
- **No stray copies.** After saving, list the folder: remove copies you made by mistake (`name (1).docx`, `name 2.docx`, `~$name.docx` lock files are Word's own; leave those).
- **There is no API or token limit on this model.** Spend calls on checks: render every page, re-read every changed cell, and start helpers (`Agent`) to proof-read long documents in parallel slices.

## Steps

1. **Read the source** with `read-documents`. Note: page or slide count, headings, tables (rows x columns), named styles, fonts, page size and margins, and any fields the user wants filled.
2. **Write down the change list** before editing: each item names where (section, table and row, cell, slide) and what. Ask the user only about real gaps (a missing value, an ambiguous instruction).
3. **Pick the tool** from the table below. Edit a copy in a scratch folder, not the original.
4. **Make the edits** with a Python script written to a file and run with `Bash`, so it can be re-run after a fix.
5. **Recalculate spreadsheets.** Run `python3 scripts/xlsx_recalc.py <copy.xlsx> --out <checked.xlsx> --cells "Sheet!B5,..."`. It prints every `ERROR` cell and every formula still `EMPTY`. Fix each, run it again until it prints `OK`.
6. **Render.** Run `bash scripts/render_pages.sh <new file> <scratch>/pages 80` and read the PNGs it lists. Check the "Look for" list below.
7. **Fix and re-render** until every check passes. After two failed fixes of the same problem, stop and report both attempts.
8. **Save** to the place and name the user asked for (Rules above). List the folder afterwards.
9. **Report:** the saved path, page or slide count, the change list (before → after), and anything you could not do.

## Which tool

| Task | Tool | Pitfalls |
| --- | --- | --- |
| Edit text in a `.docx`, keeping styles | `python-docx`: change `run.text` inside the existing runs | Setting `paragraph.text` deletes every run and its formatting. A word can be split across several runs: join the runs' text to find it, then edit the runs. |
| Fill a branded `.docx` template | `python-docx` on a copy of the template | Copy whole paragraphs and tables with `copy.deepcopy(element._element)` to keep their styles. Text boxes and shapes are not in `doc.paragraphs`: find them in the XML (`w:txbxContent`). Headers and footers live in `doc.sections[n].header`. |
| Create or edit an `.xlsx` | `openpyxl` | It never computes formulas: run `scripts/xlsx_recalc.py`. `load_workbook(data_only=True)` then `save` deletes every formula, so never save a workbook opened that way. Write to the top-left cell of a merged range only. Copy `cell.number_format`, `font`, `fill`, `border` and `alignment` when you add rows; new cells have none. |
| Edit a `.pptx` | `python-pptx` | Keep the layout's placeholders; text set on a shape keeps the first run's style only if you edit `text_frame.paragraphs[n].runs[m].text`. Check text fits its box on the rendered slide: python-pptx never shrinks text. |
| Read, merge, split, rotate a PDF | `pypdf` | Text in a scanned PDF is an image: `pdftotext` returns nothing; say so rather than guess. |
| Fill a PDF form | `pypdf` (`writer.update_page_form_field_values`) | List the field names first (`reader.get_fields()`); set `NeedAppearances` or the values may not show. |
| Convert between formats | `soffice --headless --convert-to <format> --outdir <dir> <file>`, `<format>` one of `pdf`, `docx`, `xlsx`, `pptx` | Close nothing of the user's: pass `-env:UserInstallation=file:///tmp/lo-<n>` so a running LibreOffice does not block the conversion. A `.docx` → `.pdf` conversion uses LibreOffice's fonts, not Word's; read the font lines `render_pages.sh` prints. |
| A brand-new document with simple layout | Markdown or HTML → `soffice --convert-to docx` | Fine for drafts; for a branded file start from the user's template. |

## Look for, on every rendered page

- The page count matches the limit the user gave (a "2-page" brief is 2 pages, not 2.1).
- Cover-page text boxes hold their text: no title running off the box or onto the next page.
- `MISSING FONT` lines from `render_pages.sh` → the font is not installed here, so line breaks and page count may differ on the user's machine. Say so; do not swap the font without asking.
- Tables: no row split across pages with its header lost; no column cut off at the margin.
- Placeholders gone: search the text for `[`, `{{`, `TBC`, `XXX`, `Lorem`.
- Headers, footers, page numbers and the date are right on every page.
- Images present and not stretched.

## House style, when the user asks for it

- Use the spelling variant the user asks for, for example Australian English: `organisation`, `colour`, `analyse`, `licence` (noun) / `license` (verb), `program` (software and government), `centre`.
- No hype words: `cutting-edge`, `world-class`, `revolutionary`, `seamless`, `leverage`, `unlock`, `game-changer`, `best-in-class`. Say what the thing does instead.
- Keep the template's own styles: apply its named styles (`Heading 1`, `Body Text`) rather than direct formatting.
- Dates, numbers and units in one format throughout.

## Using Doc Hub

- **Save long sources as text** so later turns and helpers can search them instead of re-reading the file: after `read-documents`, write the text as Markdown to `~/.agentaus-bridge/doc-hub/pages/office/<file-slug>.md` (or under `$AGENTAUS_DOC_HUB_DIR/pages/office/`), with the source path and date at the top. Create it with mode `0600`.
- Do not save a document that holds passwords, bank or card numbers, keys, or personal records (CVs, payslips, medical forms).
- **Ask Doc Hub** with `agentaus_doc_hub`, scope `pages`, for big-picture questions about documents saved earlier ("which version of the budget has the travel line?"); scope `reports` for what earlier helpers found.
- Ingest takes many minutes the first time: never wait for it. For a file you just saved, use `Read` or `Grep` on it now. If the tool says a dataset is not ready, use local tools.
- In a helper's brief, tell it to call `agentaus_doc_hub` for the big picture before reading files one by one.

## If this → do that

- The user says "update the report" and the report is open in Word → write `Report v2.docx` beside it, then tell them to close the old one before you replace it, or leave both.
- `xlsx_recalc.py` prints `EMPTY Sheet1!D7` → the formula references a sheet or name that does not exist, or LibreOffice could not compute it: read the formula and fix it.
- A template has a table with 3 rows and the data has 12 → deep-copy the last data row 9 times so each new row keeps its borders and fonts.
- The rendered cover page shows the title cut off → shorten the text only if the user allowed it; otherwise reduce the font size in that text box by the smallest step that fits, and list the change.
- `render_pages.sh` prints `PAGES 3` for a 2-page limit → tighten spacing or cut text the user marked optional; report what you cut.
- The user wants a `.pdf` of a `.docx` they edit in Word → convert with LibreOffice, render, and warn about any `MISSING FONT`; offer that they export from Word for the exact look.
- Asked to "convert this PDF to Word" → convert with `soffice --infilter="writer_pdf_import"`, render both, and say which parts (columns, tables) did not survive.

## Done when

- The new file exists at the path the user asked for, and the folder holds no stray copies you made.
- `xlsx_recalc.py` prints `OK` for every spreadsheet you changed.
- Every page was rendered and read; the page count, fonts and text boxes pass the "Look for" list.
- The reply lists every change and anything not done.

## References

- `scripts/render_pages.sh <file> <outdir> [dpi]` - converts to PDF (throwaway LibreOffice profile), writes `page-N.png`, prints `PAGES`, the fonts asked for and embedded, and `MISSING FONT` lines. Never modifies the input.
- `scripts/xlsx_recalc.py <file> [--out <copy>] [--cells ...] [--no-recalc]` - recalculates in LibreOffice with "always recalculate", then reads the cached values with the standard library and prints `ERROR`, `EMPTY` and `CELL` lines. Exit 1 on any problem. Never writes the input.
