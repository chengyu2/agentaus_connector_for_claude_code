// sheet_paste.js - paste a block of cells into the open Google Sheet, starting at one cell.
// Usage: sjs.sh docs.google.com/spreadsheets/d/<ID> sheet_paste.js @args.json
//   args.json: {"cell": "B2", "rows": [["a", "b"], ["c", "d"]]}   or   {"cell": "B2", "tsv": "a\tb\nc\td"}
//   Optional: "sheet" - only paste if the active sheet tab has this name.
// Selects the cell through the name box, then dispatches a synthetic paste of the TSV into
// Sheets' hidden text-event target. Returns {cell, rows, cols, warnings}.
// It does NOT prove the cells changed: re-read the sheet as CSV afterwards (see SKILL.md).
var cell = ARGS && ARGS.cell;
if (!cell || !/^[A-Za-z]{1,3}[0-9]{1,7}$/.test(cell))
  throw new Error('ARGS.cell must be a cell like "B2"; got ' + JSON.stringify(cell));
var tsv = ARGS.tsv;
var warnings = [];
if (Array.isArray(ARGS.rows)) {
  tsv = ARGS.rows.map(function (row, i) {
    return row.map(function (value, j) {
      var text = value === null || value === undefined ? "" : String(value);
      if (/[\t\r\n]/.test(text)) {
        warnings.push("row " + (i + 1) + " col " + (j + 1) + ": tab or newline inside a cell was replaced by a space");
        text = text.replace(/[\t\r\n]+/g, " ");
      }
      return text;
    }).join("\t");
  }).join("\n");
}
if (typeof tsv !== "string" || !tsv) throw new Error("give ARGS.rows (array of arrays) or ARGS.tsv (string)");
var lines = tsv.split(/\r?\n/);
var cols = 0;
lines.forEach(function (line, i) {
  var cells = line.split("\t");
  cols = Math.max(cols, cells.length);
  cells.forEach(function (text, j) {
    var where = "row " + (i + 1) + " col " + (j + 1) + ": ";
    if (/^'/.test(text)) warnings.push(where + "Sheets drops a leading apostrophe; the cell will read " + JSON.stringify(text.slice(1)));
    else if (/^[=+@]/.test(text)) warnings.push(where + "starts with " + text[0] + " so Sheets will treat it as a formula");
    else if (/^0[0-9]+$/.test(text)) warnings.push(where + "leading zeros will be lost (number)");
  });
});
if (ARGS.sheet) {
  var activeTab = document.querySelector(".docs-sheet-active-tab .docs-sheet-tab-name");
  var active = activeTab ? activeTab.textContent.trim() : null;
  if (active !== ARGS.sheet) throw new Error("active sheet is " + JSON.stringify(active) + ", not " + JSON.stringify(ARGS.sheet) + "; switch tabs first");
}
var box = document.querySelector("#t-name-box");
if (!box) throw new Error("no name box (#t-name-box): this is not a Google Sheets editor page, or the user is signed out");
function key(target, type) {
  var ev = new KeyboardEvent(type, { key: "Enter", code: "Enter", bubbles: true, cancelable: true });
  Object.defineProperty(ev, "keyCode", { get: function () { return 13; } });
  Object.defineProperty(ev, "which", { get: function () { return 13; } });
  target.dispatchEvent(ev);
}
box.focus();
box.value = cell.toUpperCase();
box.dispatchEvent(new Event("input", { bubbles: true }));
key(box, "keydown");
key(box, "keypress");
key(box, "keyup");
return new Promise(function (resolve, reject) {
  setTimeout(function () {
    var frame = document.querySelector(".docs-texteventtarget-iframe");
    var doc = frame && frame.contentDocument;
    var target = doc && (doc.querySelector("[contenteditable=true]") || doc.body);
    if (!target) { reject(new Error("no paste target (.docs-texteventtarget-iframe) found")); return; }
    if (target.focus) target.focus();
    var dt = new DataTransfer();
    dt.setData("text/plain", tsv);
    target.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
    resolve({
      cell: cell.toUpperCase(), rows: lines.length, cols: cols, warnings: warnings,
      next: "wait 2 s, then re-read the sheet as CSV and compare before reporting"
    });
  }, 600);
});
