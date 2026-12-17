// click.js - click one element the way a person would, so Radix/Headless UI menus and
// comboboxes respond: pointerdown, mousedown, pointerup, mouseup, then click().
// Usage: sjs.sh <url-substring> click.js '{"selector": "[data-testid=save]"}'
//        sjs.sh <url-substring> click.js '{"text": "Travel", "role": "option"}'
//        sjs.sh <url-substring> click.js '{"text": "Delete", "within": "[role=menu]", "exact": true}'
// With `text`, matches visible elements whose own text equals it (exact) or contains it,
// among [role=ROLE] when `role` is given, else buttons, links, options and menu items.
// Fails when nothing or more than one element matches, listing the candidates.
var opts = ARGS || {};
var scope = opts.within ? document.querySelector(opts.within) : document;
if (!scope) throw new Error("no element matches within=" + opts.within);
function visible(el) { var r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }
function text(el) { return (el.innerText || el.textContent || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim(); }
var el;
if (opts.selector) {
  el = scope.querySelector(opts.selector);
  if (!el) throw new Error("no element matches " + opts.selector);
} else if (opts.text) {
  var pool = opts.role ? "[role=" + opts.role + "]"
    : "button,a,[role=button],[role=option],[role=menuitem],[role=menuitemradio],[role=menuitemcheckbox],[role=tab],[role=link],li,label";
  var want = String(opts.text).toLowerCase();
  var matches = Array.prototype.filter.call(scope.querySelectorAll(pool), function (c) {
    var t = text(c).toLowerCase();
    return visible(c) && (opts.exact ? t === want : t.indexOf(want) >= 0);
  });
  // Prefer the innermost match: a menu item inside a matching list item.
  matches = matches.filter(function (c) { return !matches.some(function (d) { return d !== c && c.contains(d); }); });
  if (matches.length > 1 && !opts.exact) {
    var exact = matches.filter(function (c) { return text(c).toLowerCase() === want; });
    if (exact.length === 1) matches = exact;
  }
  if (matches.length !== 1)
    throw new Error(matches.length + " elements match " + JSON.stringify(opts.text)
      + (matches.length ? ": " + matches.slice(0, 5).map(function (c) { return c.tagName.toLowerCase() + " " + JSON.stringify(text(c).slice(0, 40)); }).join(", ") : "")
      + "; narrow it with role, within or exact");
  el = matches[0];
} else {
  throw new Error('give "selector" or "text"');
}
if (el.disabled || el.getAttribute("aria-disabled") === "true") throw new Error("the element is disabled");
el.scrollIntoView({ block: "center" });
var r = el.getBoundingClientRect();
var at = { bubbles: true, cancelable: true, composed: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0 };
var hasPointer = typeof PointerEvent === "function";
if (hasPointer) el.dispatchEvent(new PointerEvent("pointerdown", Object.assign({ pointerId: 1, pointerType: "mouse", isPrimary: true, buttons: 1 }, at)));
el.dispatchEvent(new MouseEvent("mousedown", Object.assign({ buttons: 1 }, at)));
if (el.focus) el.focus();
if (hasPointer) el.dispatchEvent(new PointerEvent("pointerup", Object.assign({ pointerId: 1, pointerType: "mouse", isPrimary: true }, at)));
el.dispatchEvent(new MouseEvent("mouseup", at));
el.click();
return { clicked: el.tagName.toLowerCase(), text: text(el).slice(0, 60), expanded: el.getAttribute("aria-expanded") };
