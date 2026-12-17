// editor_insert.js - put text into a rich editor (contenteditable, ProseMirror, tiptap, Lexical,
// Draft.js), then read it back.
// Usage: sjs.sh <url-substring> editor_insert.js '{"selector": ".ProseMirror", "text": "Line one\nLine two", "mode": "paste"}'
// Modes:
//   paste      (default) a synthetic paste with text/plain and text/html paragraphs; most
//              editors accept it and keep line breaks
//   insertText document.execCommand("insertText") per line and "insertParagraph" between lines;
//              works where an editor ignores synthetic paste, but one editor kept only the
//              last line of multi-line text, so check `text` in the result
//   tiptap     the editor's own API: element.editor.commands.setContent(html)
// "replace": true selects the existing content first, so it is replaced.
// Returns {mode, text} where text is the editor's innerText afterwards: compare it.
var el = document.querySelector(ARGS.selector);
if (!el) throw new Error("no element matches " + ARGS.selector);
var editable = el.isContentEditable ? el : el.querySelector("[contenteditable=true]");
if (!editable) throw new Error("no contenteditable at or inside " + ARGS.selector);
var body = String(ARGS.text || "");
var mode = ARGS.mode || "paste";
function esc(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
var html = body.split("\n").map(function (line) { return "<p>" + (esc(line) || "<br>") + "</p>"; }).join("");
editable.focus();
var sel = window.getSelection();
var range = document.createRange();
range.selectNodeContents(editable);
if (!ARGS.replace) range.collapse(false);
sel.removeAllRanges();
sel.addRange(range);
if (mode === "tiptap") {
  var host = el.editor ? el : editable.editor ? editable : el.closest("[class*=tiptap], .ProseMirror");
  var editor = host && host.editor;
  if (!editor || !editor.commands) throw new Error("no tiptap editor on this element; use mode paste or insertText");
  if (ARGS.replace) editor.commands.setContent(html, true);
  else editor.commands.insertContent(html);
} else if (mode === "insertText") {
  if (ARGS.replace) document.execCommand("delete");
  body.split("\n").forEach(function (line, i) {
    if (i > 0) document.execCommand("insertParagraph");
    if (line) document.execCommand("insertText", false, line);
  });
} else if (mode === "paste") {
  var dt = new DataTransfer();
  dt.setData("text/plain", body);
  dt.setData("text/html", html);
  editable.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
} else {
  throw new Error("mode must be paste, insertText or tiptap");
}
return new Promise(function (resolve) {
  setTimeout(function () { resolve({ mode: mode, text: editable.innerText }); }, 300);
});
