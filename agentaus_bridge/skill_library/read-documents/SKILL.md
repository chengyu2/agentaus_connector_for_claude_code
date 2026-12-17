---
name: read-documents
description: Read Word documents, spreadsheets, presentations and PDFs correctly, keeping tables intact and citing rows and pages. Use when a question involves a .docx, .xlsx, .pptx, .doc, .odt or .pdf, when a document read comes back as binary noise or suspiciously short, or before extracting a table from any office file. Covers converting with LibreOffice or a PDF extractor, checking the extraction, and citing what was read.
license: Apache-2.0
metadata:
  source: .claude/skills/read-documents in the Agentaus bridge repository
  adapted-for: agentaus
---

# Reading office documents without losing their tables

A `.docx`, `.xlsx` or `.pptx` is a zip archive: read as text it is binary noise. A PDF is
worse: read raw it returns megabytes of nonsense that looks like content. This skill gets
the text out with its table rows intact, checks it, and cites it.

## When to use

- Any question about the contents of a `.docx`, `.xlsx`, `.pptx`, `.doc`, `.odt` or `.pdf`.
- A read came back as binary, empty, or far shorter than the file size suggests.
- Before extracting a table from an office file.
- Not for: computing statistics over a spreadsheet → use the `analyse-data` skill (read the sheet with `pandas`).

## Steps

### 1. On bridge turns, let the bridge convert it

When `agentaus_search` and `agentaus_zoom` are offered, the bridge converts office files
with LibreOffice automatically. They see the document as text with **one table row per
line, cells separated by ` | `**, so a line number identifies a row and a citation into a
spreadsheet works exactly like one into source code.

1. Call `agentaus_search` with the document's absolute path and your question.
2. Call `agentaus_zoom` on each citation you intend to quote.

### 2. Otherwise, convert it yourself

1. Check LibreOffice is there: `which soffice || ls /Applications/LibreOffice.app/Contents/MacOS/soffice`.
2. Convert to HTML into a new, empty output folder:

```bash
mkdir -p /tmp/docs-out && soffice --headless --convert-to html --outdir /tmp/docs-out "/path/to/file.docx"
```

3. Use HTML rather than `txt` for anything with tables: it keeps `<table>`, `<tr>` and `<td>`.
   For plain prose, `--convert-to txt:Text` is enough.
4. For a spreadsheet, `--convert-to csv` writes the first sheet only; to read every sheet,
   use `python3 -c "import pandas as pd; print(pd.ExcelFile('/path/file.xlsx').sheet_names)"` and read each by name.
5. Parse the HTML tables into one line per row, cells joined by ` | `.

### 3. PDFs go through a text extractor, not LibreOffice

LibreOffice opens a PDF as a drawing: one eight-page PDF came back as 112 characters of
stylesheet and a hundred GIFs, which reads as "this document is empty".

1. On bridge turns, `agentaus_search` and `agentaus_zoom` already extract PDFs through a
   ladder of extractors and OCR, with `[page N]` markers.
2. Otherwise run `pdftotext -layout "/path/file.pdf" /tmp/docs-out/file.txt` (poppler).
   `-layout` keeps column and table geometry.
3. If `pdftotext` is missing, try `python3 -c "from pdfminer.high_level import extract_text; print(extract_text('/path/file.pdf'))"`.
4. If a page still comes back empty, it is a scan: it needs OCR (`tesseract`, or the
   operating system's OCR). If no OCR is available, say the page is image-only.

### 4. Check the extraction before trusting it

1. Count the rows of each table you will use, and compare with what the document shows.
2. Check that the last row is not far larger than the rest: that is the signature of a row boundary that never closed.
3. Compare the extracted character count with the page count; a 20-page PDF that yields 300 characters is a failed extraction, not a short document.

### 5. Cite what you read

- Cite `file:line` for converted office files (one line per row).
- Cite `[page N]` for PDFs: a page is the only coordinate a PDF has.
- Say which tool read the document: "LibreOffice extracted 137,607 characters" is checkable.

## Using Doc Hub

- **Save:** after converting a long document yourself, write the text as Markdown (rows one
  per line, `[page N]` markers kept, the source path on the first line) to
  `~/.agentaus-bridge/doc-hub/pages/documents/<document-slug>.md` (or under
  `$AGENTAUS_DOC_HUB_DIR/pages/`), with `install -m 600 /tmp/docs-out/file.md "$dest"`.
  Later turns and helpers can then search it instead of re-converting it into context.
  Skip any document holding passwords, keys, or bank or card numbers.
- **Query:** `agentaus_doc_hub` scope `pages` for big-picture questions across saved
  documents ("which of these contracts mention liability caps?"); then `Read` the passage to quote it.
- **Not ready:** first ingest takes 20-40 minutes. For a document you just saved, use
  `agentaus_search`, `Grep` or `Read` on the converted file now.

## If this → do that

- `Read` on a `.docx` returns binary → convert it (step 1 or 2); do not try again with `Read`.
- A table answer cell is split across lines → re-convert to HTML and rebuild rows from `<tr>`; a row must be one line or line citations stop meaning anything.
- `soffice` not found and no bridge tools → `python3 -c "import docx"` (python-docx) can read `.docx` tables cell by cell; otherwise say the document could not be read.
- A PDF certificate yields almost nothing after OCR → say it is unreadable; do not describe what it probably says.

## Rules

- **Do not flatten the XML with a regex.** Measured against LibreOffice on one real 43-row
  requirements table, a regex flatten lost 2,695 characters across 12 rows, could not see the
  compliance column at all, and let the last row swallow 77,000 characters. None of that raises an error.
- Convert once, then work from the text. Re-converting per question is slow.
- An unreadable document named as unreadable is useful; one guessed at is not.

## Done when

- Every quoted passage was read from the extracted text and carries `file:line` or `[page N]`.
- The row count of each table used was checked, and the reply names the tool that read the document.
