// capture_file_input.js - for sites that create their file input only when you click "Upload".
// Usage: sjs.sh <url-substring> capture_file_input.js
//   then click the site's upload button with JS (no file dialog opens),
//   then run the files from `make_upload_js.py FILE - --target captured`.
// Overrides HTMLInputElement.prototype.click (and showPicker) so a file input's click is
// swallowed and the input is kept in window.__capturedFileInput instead of opening the
// native file chooser (which would block every later AppleScript call until dismissed).
// Other inputs click as normal. window.__restoreFileInputClick() puts the originals back;
// the attach step calls it for you.
if (!window.__sjsOrigInputClick) {
  window.__sjsOrigInputClick = HTMLInputElement.prototype.click;
  window.__sjsOrigShowPicker = HTMLInputElement.prototype.showPicker;
}
window.__capturedFileInput = null;
function keep(input) {
  window.__capturedFileInput = input;
  window.__capturedFileInputAt = Date.now();
}
HTMLInputElement.prototype.click = function () {
  if (this.type === "file") { keep(this); return; }
  return window.__sjsOrigInputClick.apply(this, arguments);
};
if (window.__sjsOrigShowPicker) {
  HTMLInputElement.prototype.showPicker = function () {
    if (this.type === "file") { keep(this); return; }
    return window.__sjsOrigShowPicker.apply(this, arguments);
  };
}
window.__restoreFileInputClick = function () {
  HTMLInputElement.prototype.click = window.__sjsOrigInputClick;
  if (window.__sjsOrigShowPicker) HTMLInputElement.prototype.showPicker = window.__sjsOrigShowPicker;
  return "restored";
};
return {
  installed: true,
  next: "click the site's upload button with JS, then check window.__capturedFileInput is set"
};
