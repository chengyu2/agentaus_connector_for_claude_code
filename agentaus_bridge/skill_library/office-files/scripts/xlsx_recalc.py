#!/usr/bin/env python3
"""Recalculate an .xlsx with LibreOffice and report the formula results.

openpyxl writes formulas but never computes them: a workbook it saved has no cached
values, so a reader (or openpyxl with data_only=True) sees empty cells until Excel opens it.
This script has LibreOffice load the workbook with "always recalculate", save a copy, and
then reads that copy's cached values with the standard library only.

    python3 xlsx_recalc.py <file.xlsx> [--out <copy.xlsx>] [--cells "Sheet1!B5,Totals!C2"]

- The input file is never changed. The recalculated copy goes to --out, or to a temporary
  folder that is removed afterwards.
- Prints one line per sheet (formula count), every error cell (#DIV/0!, #REF!, ...),
  every formula cell still without a value, and the value of each --cells entry.
- Exit status: 0 clean, 1 an error or empty formula cell was found, 2 the run failed.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
ERRORS = ("#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A")

RECALC_ALWAYS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""


def find_soffice() -> str | None:
    found = shutil.which("soffice")
    if found:
        return found
    mac = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    return mac if os.path.exists(mac) else None


def recalculate(src: str, dest: str, soffice: str, timeout: int = 180) -> None:
    """Load `src` in a throwaway LibreOffice profile set to always recalculate; save to `dest`."""
    with tempfile.TemporaryDirectory() as work:
        user = os.path.join(work, "profile", "user")
        os.makedirs(user)
        with open(os.path.join(user, "registrymodifications.xcu"), "w") as handle:
            handle.write(RECALC_ALWAYS)
        stem = os.path.splitext(os.path.basename(src))[0]
        inbox = os.path.join(work, "in")
        os.makedirs(inbox)
        copy = os.path.join(inbox, stem + ".xlsx")
        shutil.copyfile(src, copy)  # the original may be open in Excel
        outdir = os.path.join(work, "out")
        cmd = [soffice, f"-env:UserInstallation=file://{work}/profile", "--headless",
               "--norestore", "--convert-to", "xlsx:Calc MS Excel 2007 XML",
               "--outdir", outdir, copy]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        produced = os.path.join(outdir, stem + ".xlsx")
        if not os.path.exists(produced):
            raise RuntimeError("LibreOffice produced no file: " + (run.stderr or run.stdout).strip())
        shutil.copyfile(produced, dest)


def _shared_strings(z: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
            for si in root.findall("m:si", NS)]


def sheets(z: zipfile.ZipFile) -> list[tuple[str, str]]:
    """(sheet name, part path) in workbook order."""
    book = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels.findall("rel:Relationship", NS)}
    out = []
    for sheet in book.findall("m:sheets/m:sheet", NS):
        t = target.get(sheet.get(f"{{{NS['r']}}}id"), "")
        path = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join("xl", t))
        out.append((sheet.get("name"), path))
    return out


def read_cells(path: str) -> dict[str, dict[str, dict]]:
    """{sheet: {"A1": {"formula": str|None, "value": str|None, "type": str}}}"""
    result: dict[str, dict[str, dict]] = {}
    with zipfile.ZipFile(path) as z:
        strings = _shared_strings(z)
        for name, part in sheets(z):
            cells: dict[str, dict] = {}
            root = ET.fromstring(z.read(part))
            for c in root.iter(f"{{{NS['m']}}}c"):
                f = c.find("m:f", NS)
                v = c.find("m:v", NS)
                kind = c.get("t", "n")
                value = v.text if v is not None else None
                if kind == "s" and value is not None:
                    value = strings[int(value)]
                elif kind == "inlineStr":
                    value = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
                formula = None
                if f is not None:
                    formula = f.text or ("(shared)" if f.get("t") == "shared" else "")
                cells[c.get("r")] = {"formula": formula, "value": value, "type": kind}
            result[name] = cells
    return result


def report(cells: dict[str, dict[str, dict]], wanted: list[str]) -> tuple[list[str], int]:
    lines, problems = [], 0
    for sheet, table in cells.items():
        formulas = [ref for ref, c in table.items() if c["formula"] is not None]
        lines.append(f"SHEET {sheet}: {len(table)} cells, {len(formulas)} formulas")
        for ref in formulas:
            c = table[ref]
            if c["type"] == "e" or (c["value"] or "") in ERRORS:
                lines.append(f"ERROR {sheet}!{ref} = {c['value']}  (formula: ={c['formula']})")
                problems += 1
            elif c["value"] in (None, "") and c["type"] != "str":
                lines.append(f"EMPTY {sheet}!{ref}  (formula: ={c['formula']})")
                problems += 1
    for item in wanted:
        sheet, _, ref = item.rpartition("!")
        sheet = sheet.strip("'") or next(iter(cells), "")
        c = cells.get(sheet, {}).get(ref.upper())
        lines.append(f"CELL {sheet}!{ref.upper()} = {c['value'] if c else '(no such cell)'}")
    return lines, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file")
    parser.add_argument("--out", help="where to keep the recalculated copy (never the input)")
    parser.add_argument("--cells", default="", help='comma-separated, e.g. "Sheet1!B5,Totals!C2"')
    parser.add_argument("--no-recalc", action="store_true",
                        help="only read the cached values already in the file")
    args = parser.parse_args(argv)

    src = os.path.abspath(args.file)
    if not os.path.isfile(src):
        print(f"NO FILE {src}", file=sys.stderr)
        return 2
    if args.out and os.path.abspath(args.out) == src:
        print("REFUSED: --out is the input file; write a new versioned file", file=sys.stderr)
        return 2
    wanted = [c.strip() for c in args.cells.split(",") if c.strip()]

    with tempfile.TemporaryDirectory() as tmp:
        target = src
        if not args.no_recalc:
            soffice = find_soffice()
            if not soffice:
                print("NEED LibreOffice (soffice) to recalculate", file=sys.stderr)
                return 2
            target = os.path.abspath(args.out) if args.out else os.path.join(tmp, "recalc.xlsx")
            try:
                recalculate(src, target, soffice)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                print(f"RECALC FAILED: {exc}", file=sys.stderr)
                return 2
            if args.out:
                print(f"RECALCULATED COPY {target}")
        lines, problems = report(read_cells(target), wanted)
    print("\n".join(lines))
    print("OK" if problems == 0 else f"PROBLEMS {problems}")
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
