// map_controls.js - a compact, numbered map of the visible controls on the page.
// Usage: sjs.sh <url-substring> map_controls.js ['{"find": "amount", "limit": 80, "within": "form"}']
// Each entry: n, tag, type, role, label, sel (a selector unique on the page), and flags.
// Field values are never included (they can be private); read one field when you need it.
var opts = ARGS || {};
var limit = opts.limit || 80;
var find = (opts.find || "").toLowerCase();
var root = opts.within ? document.querySelector(opts.within) : document;
if (!root) throw new Error("no element matches within=" + opts.within);
var QUERY = "a[href],button,input,select,textarea,summary,[contenteditable=true],[contenteditable=''],"
  + "[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=checkbox],[role=radio],"
  + "[role=switch],[role=combobox],[role=textbox],[tabindex]:not([tabindex='-1'])";
function clip(text, n) { text = (text || "").replace(/\s+/g, " ").trim(); return text.length > n ? text.slice(0, n - 1) + "…" : text; }
function visible(el) {
  var r = el.getBoundingClientRect();
  if (r.width === 0 && r.height === 0) return el.type === "file";
  var cs = getComputedStyle(el);
  return cs.visibility !== "hidden" && cs.display !== "none";
}
function unique(sel) { try { return document.querySelectorAll(sel).length === 1; } catch (e) { return false; } }
function q(v) { return JSON.stringify(v); }
function selectorFor(el) {
  var tag = el.tagName.toLowerCase();
  var attrs = [["data-testid", el.getAttribute("data-testid")], ["data-test", el.getAttribute("data-test")],
               ["name", el.getAttribute("name")], ["aria-label", el.getAttribute("aria-label")],
               ["placeholder", el.getAttribute("placeholder")]];
  if (el.id && unique("#" + CSS.escape(el.id))) return "#" + CSS.escape(el.id);
  for (var i = 0; i < attrs.length; i++) {
    if (!attrs[i][1]) continue;
    var s = "[" + attrs[i][0] + "=" + q(attrs[i][1]) + "]";
    if (unique(s)) return s;
    if (unique(tag + s)) return tag + s;
  }
  var parts = [], node = el;
  while (node && node.nodeType === 1 && parts.length < 6) {
    var part = node.tagName.toLowerCase();
    if (node.id && unique("#" + CSS.escape(node.id))) { parts.unshift("#" + CSS.escape(node.id)); break; }
    var parent = node.parentElement;
    if (parent) {
      var same = Array.prototype.filter.call(parent.children, function (c) { return c.tagName === node.tagName; });
      if (same.length > 1) part += ":nth-of-type(" + (same.indexOf(node) + 1) + ")";
    }
    parts.unshift(part);
    if (unique(parts.join(" > "))) break;
    node = parent;
  }
  return parts.join(" > ");
}
function labelFor(el) {
  var text = el.getAttribute("aria-label") || "";
  if (!text && el.labels && el.labels.length) text = el.labels[0].innerText;
  if (!text && el.getAttribute("aria-labelledby")) {
    var ref = document.getElementById(el.getAttribute("aria-labelledby").split(" ")[0]);
    if (ref) text = ref.innerText;
  }
  if (!text) text = el.getAttribute("placeholder") || el.getAttribute("title") || "";
  if (!text && !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) text = el.innerText || el.textContent;
  return clip(text, 60);
}
var out = [], total = 0;
Array.prototype.forEach.call(root.querySelectorAll(QUERY), function (el) {
  if (!visible(el)) return;
  var entry = { n: 0, tag: el.tagName.toLowerCase(), label: labelFor(el) };
  if (el.type && el.tagName === "INPUT") entry.type = el.type;
  if (el.getAttribute("role")) entry.role = el.getAttribute("role");
  if (el.getAttribute("data-testid")) entry.testid = el.getAttribute("data-testid");
  if (el.disabled || el.getAttribute("aria-disabled") === "true") entry.disabled = true;
  if (el.checked || el.getAttribute("aria-checked") === "true" || el.getAttribute("aria-selected") === "true") entry.on = true;
  if (el.getAttribute("aria-expanded")) entry.expanded = el.getAttribute("aria-expanded") === "true";
  if (el.type === "file") entry.multiple = !!el.multiple;
  var hay = (entry.label + " " + (entry.testid || "") + " " + (el.getAttribute("name") || "") + " " + (el.id || "")).toLowerCase();
  if (find && hay.indexOf(find) < 0) return;
  total++;
  if (out.length >= limit) return;
  entry.n = total;
  entry.sel = selectorFor(el);
  out.push(entry);
});
return { title: document.title, url: location.href, shown: out.length, total: total, controls: out };
