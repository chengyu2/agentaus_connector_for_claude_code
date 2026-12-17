// set_value.js - set a text field, textarea or select so React/Vue/Angular notice, then read it back.
// Usage: sjs.sh <url-substring> set_value.js '{"selector": "input[name=amount]", "value": "42.50"}'
// Uses the native value setter (a plain `el.value = x` is overwritten by React on the next
// render), then dispatches input and change, then blur. Returns {selector, value} as read back.
var el = document.querySelector(ARGS.selector);
if (!el) throw new Error("no element matches " + ARGS.selector);
var value = ARGS.value === null || ARGS.value === undefined ? "" : String(ARGS.value);
var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
  : el.tagName === "SELECT" ? HTMLSelectElement.prototype
  : el.tagName === "INPUT" ? HTMLInputElement.prototype : null;
if (!proto) throw new Error(el.tagName.toLowerCase() + " is not an input, textarea or select: for a rich editor use editor_insert.js; for a custom dropdown use click.js");
if (el.tagName === "SELECT" && !Array.prototype.some.call(el.options, function (o) { return o.value === value; })) {
  var byText = Array.prototype.find.call(el.options, function (o) { return o.text.trim() === value; });
  if (!byText) throw new Error("no option with value or text " + JSON.stringify(value) + "; options: "
    + Array.prototype.map.call(el.options, function (o) { return o.text.trim(); }).slice(0, 20).join(" | "));
  value = byText.value;
}
el.focus();
Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
el.dispatchEvent(new Event("input", { bubbles: true }));
el.dispatchEvent(new Event("change", { bubbles: true }));
el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
return { selector: ARGS.selector, value: el.value };
