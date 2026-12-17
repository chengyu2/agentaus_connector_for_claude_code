---
name: safari-web-app-automation
description: On macOS, fill forms, upload files, type into rich editors and read data in a web app the user is already signed into in Safari, through AppleScript `do JavaScript` in a background tab, with tested helper scripts for running page JavaScript, mapping controls, React-safe typing, Radix-safe clicks, file attachment and Google Sheets paste. Use when a site has no API and the task needs clicking, typing, uploading or reading in the user's signed-in Safari tab (expenses, API-key pages, Google Sheets, post drafts, settings).
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Work in a web app through the user's signed-in Safari tab

Without this procedure the work goes wrong in the same few ways: Safari jumps to the front,
a typed value vanishes because React never saw it, a file dialog or a "Leave Page" sheet
freezes every later call, a keystroke lands in another app, or a change is reported as done
without being read back. Every step below exists because one of those happened.

There is no API or token limit on this model. Read back after every change, re-map the page
after every navigation, and start helpers for independent checks whenever that makes the
result more certain.

## When to use

- The site has no API (or no connector), the user is signed in to it in Safari, and the
  task needs reading, clicking, typing or uploading there.
- Examples: complete an expense form, copy a value off a settings page, paste rows into a
  Google Sheet, type a post draft into an editor, attach a PDF.
- Not for: downloading a file behind a login → `browser-download`. Chrome with a debugging
  port → `chrome-cdp-dom`. Posting on LinkedIn or X → `social-post-and-engage`. Auditing a
  whole website → `website-copy-audit`. Receipts into an expense tool →
  `expense-receipt-filing` (it uses this skill for the browser part).

## Rules

- **Never bring Safari to the front.** No `open -a Safari`, no `activate`, no `set frontmost`.
  Open pages with `sjs.sh --open` (a background tab). If a page will not render in the
  background, ask the user before bringing it forward.
- **Never click by screen coordinates or send keystrokes with System Events.** Keystrokes once
  landed in a chat app and sent a message. Act on DOM elements through JavaScript only.
- **Close only the tabs you opened** (`sjs.sh --close <exact-url>`). Never close or navigate
  the user's own tabs.
- **Check the page state before each batch:** the signed-in account, the workspace or mode,
  and that the page is the one you expect.
- **Read back every change** before reporting it as done.
- **Stop before Submit, Post, Publish, Send, Pay or Delete** unless the user said to do it for
  this item. Fill the form, report what is in it, and wait.
- **Secrets shown once** (a new API key, a recovery code) go straight into a file with mode
  0600, never into the transcript or Doc Hub. Redirect the output so it is never printed:
  `(umask 077; bash <skill-dir>/scripts/sjs.sh --raw "<substring>" /tmp/key.js > "<file>")`,
  then report only the path and `tail -c 5 "<file>"`.
- **Passkeys, "confirm it's you", two-factor prompts and sign-in pages need the user.** Stop
  and ask.
- Never change a browser setting yourself (for example "Allow JavaScript from Apple Events").
  Tell the user where it is.

## The scripts

All are in `scripts/` next to this file (`<skill-dir>` below is the base directory shown when
this skill loaded). Page scripts are function bodies run through `sjs.sh`; each reads its
options from `ARGS` and returns JSON. Run any script with no arguments, or read its first
lines, for its usage.

| Script | What it does |
| --- | --- |
| `scripts/sjs.sh` | Runs a page script in the first tab whose URL contains a substring, waits for a returned Promise, prints JSON. Also `--list`, `--open`, `--close`, `--raw`, `--wrap` |
| `scripts/map_controls.js` | Compact numbered map of visible controls: tag, type, role, label, test id, a unique `sel`. Never field values. `find`, `within`, `limit` options |
| `scripts/set_value.js` | Sets an input, textarea or select with the native setter, fires `input` + `change`, reads it back |
| `scripts/click.js` | Clicks by `selector`, or by `text` (+ `role`, `within`, `exact`) with `pointerdown`/`pointerup` first, so Radix and Headless UI menus react |
| `scripts/editor_insert.js` | Puts text into a rich editor by synthetic paste, `execCommand("insertText")` or tiptap's API; returns the editor's text |
| `scripts/make_upload_js.py` | Turns a local file into chunk scripts plus an attach script (`DataTransfer` → `input.files`, or a drop) |
| `scripts/capture_file_input.js` | For sites that create the file input on click: keeps it instead of opening the file chooser |
| `scripts/sheet_paste.js` | Google Sheets: selects a cell through the name box and pastes TSV there |
| `scripts/save_to_doc_hub.py` | Saves long text as Markdown in the Doc Hub pages folder; refuses secrets |

## Steps

### 1. Find the tab

1. Run `bash <skill-dir>/scripts/sjs.sh --list`. Each line is window id, tab index, URL, title.
2. Pick a URL substring that matches only the target tab (for example the path, not just the
   host). `sjs.sh` uses the first match in window order.
3. If the page is not open, run `sjs.sh --open "<url>"`. It opens a background tab at the end
   of the front window, waits for it to load, and prints the final URL. Note that URL: you
   close it in step 8.

- `Safari is not running` (exit 3) → ask the user to open Safari. Do not launch it.
- The final URL is a sign-in page or `404` on a Google document → the user is signed out of
  that account in Safari. Stop and ask them to sign in.

### 2. Check the page state

1. Write a small page script that returns the signed-in account name or avatar label, the
   page heading and any mode indicator (draft or live, test or production, which workspace).
2. Run it: `sjs.sh "<substring>" /tmp/state.js`.
3. If the account or mode is not the one the user meant → stop and ask. Do this again before
   every batch of changes, because the user may switch accounts while you work.

### 3. Map the controls

1. Run `sjs.sh "<substring>" <skill-dir>/scripts/map_controls.js`.
2. To find one control, pass `'{"find": "amount"}'`; to map one region, `'{"within": "form"}'`.
3. Act on controls by the `sel` the map printed. Re-run the map after every navigation, dialog
   or step change; selectors from an earlier screen are stale.

- Never print `document.body.innerHTML` or the whole `innerText` into your context. The map
  is a few thousand characters; a dump can be hundreds of thousands. Long text you need to
  keep goes to Doc Hub (see "Using Doc Hub").

### 4. Fill fields

| Control | Do this |
| --- | --- |
| Text input, textarea, native select (React, Vue, Angular included) | `set_value.js` with `{"selector": "...", "value": "..."}` |
| Combobox, autocomplete, custom date picker | `click.js` on the field to open it, then `click.js` with `{"text": "...", "role": "option"}` |
| Radix / Headless UI menu, "..." overflow menu | `click.js` on the trigger, then `click.js` with `{"text": "...", "role": "menuitem"}` |
| Checkbox, radio, switch | `click.js`, then read `checked` or `aria-checked` back |
| Rich editor (ProseMirror, tiptap, Lexical, Draft.js) | Step 5 |
| File | Step 6 |

- If this: a value was set but the page still shows the old one or "required" → do that: it
  is a custom component; open it with `click.js` and pick the option, instead of setting a
  hidden input.
- If this: `click.js` says `2 elements match` → do that: add `"exact": true`, a `role`, or
  `"within": "<selector of the open popover>"`.
- If this: a mouse click does not reach a field (it sits under an overlay) → do that: focus it
  in JavaScript and use `set_value.js` or `editor_insert.js`.
- Typing a date: prefer the picker's option list; if the field is a plain input, use the
  format the field's placeholder shows.

### 5. Rich editors

1. Run `editor_insert.js` with `{"selector": "<editor>", "text": "...", "mode": "paste"}`
   (`"replace": true` to replace what is there).
2. Compare the returned `text` with what you meant to insert.
3. If the text is missing or partial → retry with `"mode": "insertText"`; on a tiptap editor
   (`element.editor` exists) use `"mode": "tiptap"`.
4. Multi-line text with `insertText` kept only the last line in one editor. Always compare
   line counts; if lines are lost, insert one paragraph per call.

### 6. Upload a file

1. Map the page and find the `input[type=file]` (`map_controls.js` lists file inputs even
   when hidden).
2. Generate the scripts: `python3 <skill-dir>/scripts/make_upload_js.py <file> "<input selector>"`.
   It prints the files to run, in order.
3. Run each printed file with `sjs.sh "<substring>" <file>`, in order, in the same tab.
4. The last one returns `files_on_input`. Then read the page's attachment list and count the
   attachments: the count must have gone up by one.

- If this: the page has no file input until you click "Upload" → do that: run
  `capture_file_input.js`, click the upload button with `click.js` (no file chooser opens),
  then generate with `--target captured` and `-` as the selector.
- If this: only a drop zone → do that: `--target drop` with the drop zone's selector.
- If this: the file is large → the chunk files are at most 3 MB each by design. A single
  in-page transfer of 131 MB hung; 3 MB base64 chunks worked.
- Never let a native file chooser open: it is a modal, and every later call times out.

### 7. Google Sheets

1. Write the rows to an args file: `{"cell": "B2", "rows": [["a", "b"], ["c", "d"]]}` (add
   `"sheet": "<tab name>"` to refuse the wrong tab).
2. Run `sjs.sh "docs.google.com/spreadsheets/d/<ID>" <skill-dir>/scripts/sheet_paste.js @args.json`.
3. Read the `warnings`. A leading apostrophe is dropped by Sheets; `=`, `+`, `@` start a
   formula; leading zeros are lost. Fix the input or tell the user.
4. Wait 2 seconds, then verify by re-reading the sheet in the same tab:
   `return fetch("/spreadsheets/d/<ID>/export?format=csv&gid=<GID>").then(r => r.text())`
   (`<GID>` is after `gid=` in the tab's URL). Compare the cells you wrote.
5. If they differ → do not paste again blindly; report the difference.

### 8. Verify, report, and tidy up

1. Read back every field you changed (one page script returning each `sel` and its value).
2. Report a table: field, value you set, value read back.
3. Stop here unless the user told you to submit. If they did: submit, then reopen the record
   and read it back once more.
4. Close every tab you opened: `sjs.sh --close "<exact url from step 1>"`.
5. Delete temporary files you made (`/tmp/*.js`, generated upload chunks).

## If this → do that (traps)

| You see | It means | Do |
| --- | --- | --- |
| Exit 4 with `-1712` (AppleEvent timed out), then every call times out | A "Leave Page" / "Are you sure" sheet, alert, print or file dialog is open in that tab | Stop retrying. Ask the user to dismiss it. Before navigating away from a form you changed, clear `window.onbeforeunload` only if the user agreed to discard changes |
| A download is stuck, "Allow downloads on ..." | Safari's download prompt, at window > tab group > group in the accessibility tree | Follow `browser-download` step 4 to click `Allow` (once, never `Always Allow`) |
| `Safari returned nothing` (exit 1) | A syntax error in your page script | `sjs.sh --wrap file.js > /tmp/w.js && node --check /tmp/w.js` |
| An error that mentions "Allow JavaScript from Apple Events" | The Develop menu setting is off | Ask the user to turn it on (Safari Settings > Advanced > Show features for web developers, then Develop menu) |
| A blank result from a page that looks fine to the user | Some pages do not render in a background tab | Ask the user before bringing the tab to the front |
| A Google document returns `404` or a sign-in page | That Google account is signed out in Safari | Ask the user to sign in; do not try another account |
| Chrome instead of Safari | Chrome needs View > Developer > Allow JavaScript from Apple Events, or use `chrome-cdp-dom` | Ask the user which they prefer |
| A passkey, "confirm access" or two-factor page | Needs the person | Stop and ask |
| A one-time secret on screen | It will never be shown again | Redirect `sjs.sh --raw` into a 0600 file (see Rules); report only the path |

## Using Doc Hub

Doc Hub (`agentaus_doc_hub`) lets later turns and helpers search long material without
reading it into context.

- **Save** long things you read in the browser as Markdown with
  `python3 <skill-dir>/scripts/save_to_doc_hub.py --topic <site-or-task> --title "<page title>" --url "<url>"`,
  piping in the text (`sjs.sh --raw "<substring>" /tmp/text.js | save_to_doc_hub.py ...`).
  It writes `~/.agentaus-bridge/doc-hub/pages/<topic>/<UTC time>-<title>.md` (mode 0600) and
  refuses text that looks like a key, token or card number.
- Save page text, tables you extracted, and a log of what you changed (field, old value, new
  value). Never save field values that are private, or secrets.
- **Ask** `agentaus_doc_hub` with scope `pages` for anything captured in an earlier turn or
  session ("what fields did the expense form have", "which keys exist on the settings page").
- Ingest takes many minutes. For something you saved this turn, use `Read` or `Grep` on the
  saved file. If the tool says the dataset is not ready, use local tools.
- In helper briefs, tell helpers to ask `agentaus_doc_hub` (scopes `pages` and `reports`)
  first, before opening files one by one.

## Done when

- Every changed field is listed with the value read back from the page, and they match.
- Uploads: the page's own attachment count went up by the number of files.
- Sheets: the CSV re-read shows the cells you wrote.
- Nothing was submitted, posted or deleted without the user's go-ahead.
- Every tab you opened is closed and temporary files are deleted.
